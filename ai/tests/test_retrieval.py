import pytest
from app.routers.retrieval import scoped


def test_scoped():
    class Collection:
        def query(self, where, **kwargs):
            ids = where["appointment"]["$in"]
            return dict(ids=[ids], distances=[[int(i)/100 for i in ids]])
    hits = scoped(Collection(), [str(n) for n in range(150)], [1], 16)
    assert len(hits) == 100 and hits["0"] == 1 and hits["50"] == .5
    class Bad:
        def query(self, **kwargs):
            return dict(ids=[["outside"]], distances=[[0.]])
    with pytest.raises(ValueError):
        scoped(Bad(), ["a"], [1])


def test_recall_and_explanation_contract(monkeypatch):
    import json
    import sys
    from types import SimpleNamespace
    from app.routers import retrieval

    class Collection:
        metadata = {"model": "fake", "expected": 1}

        def count(self):
            return 1

        def query(self, **kwargs):
            return {"ids": [["cs__z"]], "distances": [[.2]]}

    class Model:
        def embed_texts(self, texts):
            assert "private@example.org" not in texts[0]
            return [[0.1]]

        def complete_json(self, system, prompt, validator):
            assert "private@example.org" not in prompt
            return validator(json.dumps({"items": [
                dict(id="cs__a", quote="fake", text="unsupported"),
                dict(id="cs__z", quote="robotics", text="robotics match"),
            ]}))

    cfg = SimpleNamespace(chroma_persist_dir="/unused", llm_embedding_model="fake")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=cfg)))
    monkeypatch.setattr(retrieval, "_client", lambda cfg: Model())
    db = SimpleNamespace(get_collection=lambda name: Collection())
    monkeypatch.setitem(sys.modules, "chromadb", SimpleNamespace(PersistentClient=lambda path: db))
    text = "robotics private@example.org"
    payload = retrieval.Recall(text=text, release="a"*32, ids=["cs__z"])
    assert retrieval.recall(payload, request)["data"]["hits"] == {"cs__z": .8}
    payload = retrieval.Explain(text=text, evidence={"cs__a": "biology private@example.org", "cs__z": "robotics"})
    assert retrieval.explain(payload, request)["data"] == {"cs__z": "robotics match"}
