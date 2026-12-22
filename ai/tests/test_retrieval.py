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
