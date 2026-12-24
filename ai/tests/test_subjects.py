from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.config import load_settings
from app.routers.retrieval import Recall, recall


def test_visibility_is_distinct_from_upload_permission():
    cfg = load_settings({"V2_DISCIPLINES": " Math,cs,math ",
                         "CS_VECTOR_SYNC_ENABLED": "false",
                         "BIO_VECTOR_SYNC_ENABLED": "true",
                         "MATH_VECTOR_SYNC_ENABLED": "TRUE"})
    assert cfg.disciplines == ("math", "cs")
    assert cfg.vector_disciplines == ("math",)
    for invalid in ({"V2_DISCIPLINES": ", ,"}, {"V2_DISCIPLINES": "cs,unknown"},
                    {"MATH_VECTOR_SYNC_ENABLED": "treu"}):
        with pytest.raises(ValueError):
            load_settings(invalid)


@pytest.mark.parametrize("ids", [["bio__a"], ["cs__a", "cs__a"], ["cs__a", "math__a"]])
def test_invalid_scopes_rejected_before_opening_vector_store(ids, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "chromadb", SimpleNamespace())
    cfg = load_settings({"V2_DISCIPLINES": "cs,math"})
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=cfg)))
    payload = Recall(text="control", release="1" * 32,
                     snapshots=dict.fromkeys(("cs", "math", "bio"), "v1"), ids=ids)
    with pytest.raises(HTTPException) as caught:
        recall(payload, request)
    assert caught.value.status_code == 400
