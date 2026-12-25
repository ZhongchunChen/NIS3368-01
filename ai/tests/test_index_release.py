import hashlib
import json
import sys

import pytest
from worker import index_release


@pytest.mark.parametrize("mutation", ["model", "count", "space", "member", "owner", "text"])
def test_rejects_inconsistent_collection(mutation):
    class Collection:
        metadata = {"model": "offline", "hnsw:space": "cosine", "expected": 1}

        def count(self):
            return 0 if mutation == "count" else 1

        def get(self, ids, include):
            return {
                "ids": ["b" if mutation == "member" else "a"],
                "metadatas": [{
                    "appointment": "b" if mutation == "owner" else "a",
                    "text_sha256": index_release.text_hash("new" if mutation == "text" else "old"),
                }],
            }

    col = Collection()
    if mutation == "model":
        col.metadata["model"] = "old-model"
    if mutation == "space":
        col.metadata["hnsw:space"] = "l2"
    with pytest.raises(ValueError):
        index_release.verify_collection(col, [("a", "old")], "offline")


def test_dry_run_does_not_call_provider_or_print_evidence(tmp_path, monkeypatch, capsys):
    path = tmp_path / "fixture.json"
    entries = [dict(appointmentId="cs__" + name, disciplineId="cs", research=text, advisor={"papers": []})
               for name, text in [("a", "test-topic"), ("b", "")]]
    raw = json.dumps(dict(entries=entries), sort_keys=True, separators=(",", ":")).encode()
    key = hashlib.sha256(raw + b"r1").hexdigest()[:32]
    path.write_text(json.dumps(dict(releaseId=key, batchRevision="r1", entries=entries)))
    monkeypatch.setattr(sys, "argv", ["index_release", str(path), "--dry-run"])
    monkeypatch.setattr(index_release, "OpenAICompatibleLLMClient", lambda cfg: pytest.fail("unexpected AI call"))
    index_release.main()
    report = capsys.readouterr().out
    assert "test-topic" not in report and "cs__" not in report
    assert json.loads(report)["documents"] == 1
    assert json.loads(report)["byDiscipline"] == {"cs": 2}
