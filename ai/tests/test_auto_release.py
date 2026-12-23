import os
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.config import load_settings
from app.main import create_app
from worker import auto_release


def configured(tmp_path, monkeypatch):
    monkeypatch.setenv("V2_PUBLISH_TOKEN", "p" * 32)
    monkeypatch.setenv("V2_EMBED_DAILY_DOCUMENTS", "3")
    return load_settings({"APP_ENV": "test", "CHROMA_PERSIST_DIR": str(tmp_path),
                          "INTERNAL_API_TOKEN": "i" * 32, "EMBEDDING_MODEL": "test",
                          "EMBEDDING_API_BASE_URL": "https://example.test", "EMBEDDING_API_KEY": "test"})


def test_scoped_publisher_credentials(tmp_path, monkeypatch):
    cfg = configured(tmp_path, monkeypatch)
    url = "/internal/v2/index-release/" + "a" * 32
    monkeypatch.setattr(auto_release, "index", lambda *_: {"verified": True})
    with TestClient(create_app(cfg)) as client:
        headers = {"X-Internal-Token": "p" * 32}
        assert client.post(url).status_code == 401
        assert client.post(url, headers={"X-Internal-Token": "i" * 32}).status_code == 403
        assert client.post("/internal/v2/recall", headers=headers).status_code == 403
        assert client.post(url, headers=headers).json() == {"verified": True}
        monkeypatch.delenv("V2_PUBLISH_TOKEN")
        assert client.post(url, headers=headers).status_code == 403


def test_reuse_retry_and_daily_limit(tmp_path, monkeypatch):
    cfg = configured(tmp_path, monkeypatch)
    docs = [dict(appointmentId="cs__" + k, research=k, advisor={"papers": []}) for k in "ab"]
    previous = None
    calls = []

    def embed(_, texts):
        calls.extend(texts)
        return [[1., 0.] for _ in texts]

    monkeypatch.setattr(auto_release, "load_projection", lambda *_: ({"entries": docs}, previous))
    monkeypatch.setattr(auto_release.OpenAICompatibleLLMClient, "embed_texts", embed)
    assert auto_release.index(cfg, "a"*32)["embedded"] == 2
    assert auto_release.index(cfg, "a"*32)["embedded"] == 0
    previous = "a"*32
    docs[1]["research"] = "updated"
    assert auto_release.index(cfg, "b"*32)["embedded"] == 1
    docs[1]["research"] = "over budget"
    with pytest.raises(OverflowError):
        auto_release.index(cfg, "c"*32)
    assert calls == ["a", "b", "updated"]


@pytest.mark.skipif(not os.getenv("JL_RELEASE_TEST_PORT"), reason="requires disposable loopback MySQL with seed.sql")
def test_mysql_publish_and_failed_switch(tmp_path, monkeypatch, request):
    from dataclasses import replace
    from uuid import uuid4
    import subprocess
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from database.mock.v2_fixture import fixture
    from data_update import publish

    from database.init_mysql import import_to_mysql
    port = os.environ["JL_RELEASE_TEST_PORT"]
    name = "jl_publish_test_" + uuid4().hex
    command = ["mysql", "--no-defaults", "--host=127.0.0.1", "--user=root", "--port=" + port]
    import_to_mysql(command, name)
    request.addfinalizer(lambda: subprocess.run(command + ["-e", f"DROP DATABASE `{name}`"], check=True))
    seed = (Path(__file__).resolve().parents[2] / "database/mock/seed.sql").read_text()
    subprocess.run(command, input=seed.replace("`jiaoliu`", f"`{name}`"), text=True, check=True)
    cfg = replace(configured(tmp_path, monkeypatch), mysql_port=int(port), mysql_user="root",
                  mysql_password=os.getenv("MYSQL_PWD", ""), mysql_host="127.0.0.1", mysql_database=name)
    for k, v in dict(MYSQL_DATABASE=name, MYSQL_HOST="127.0.0.1", MYSQL_PORT=port, MYSQL_USER="root",
                     MYSQL_PASSWORD=cfg.mysql_password, EMBEDDING_MODEL="test", PUBLISH_MYSQL_USER="",
                     PUBLISH_MYSQL_PASSWORD="", MYSQL_CLIENT="mysql").items():
        monkeypatch.setenv(k, v)
    data = fixture()[1]
    monkeypatch.setattr(publish, "build", lambda _: data)
    monkeypatch.setattr(auto_release.OpenAICompatibleLLMClient, "embed_texts",
                        lambda _, texts: [[1., 0.] for _ in texts])
    with TestClient(create_app(cfg)) as client:
        def post(_, url, **kwargs):
            return client.post(url, headers=kwargs["headers"])
        monkeypatch.setattr(publish.requests.Session, "post", post)
        key = publish.publish(None)
        assert publish.publish(None) == key
        data["entries"][0]["research"] = "changed"
        with pytest.raises(RuntimeError, match="429"):
            publish.publish(None)
        assert publish.sql("SELECT release_id FROM active_release WHERE slot=1") == key
        monkeypatch.setenv("V2_EMBED_DAILY_DOCUMENTS", "4")
        assert publish.publish(None) != key


def test_unknown_prior_collection_can_be_replaced(tmp_path, monkeypatch):
    cfg = configured(tmp_path, monkeypatch)
    docs = [dict(appointmentId="cs__z", research="new", advisor={"papers": []})]
    monkeypatch.setattr(auto_release, "load_projection", lambda *_: ({"entries": docs}, "d"*32))
    monkeypatch.setattr(auto_release.OpenAICompatibleLLMClient, "embed_texts", lambda *_: [[1., 0.]])
    assert auto_release.index(cfg, "e"*32)["embedded"] == 1
