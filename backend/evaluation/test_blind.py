import json
import unittest
from pathlib import Path

from backend.evaluation.blind import compare, prepare, read, unique


class BlindTests(unittest.TestCase):
    def setUp(self):
        self.source = read(Path(__file__).with_name("example.json"))
        self.case = self.source["cases"][0]

    def labels(self, n=1):
        form, key = prepare(self.source, n)
        for row in form["rows"]:
            _, ident, method = key[row["token"]]
            row["grade"] = 1 if method else (3 if ident == "a" else 0)
        return form

    def test_blinding_and_repeat(self):
        first, second = self.labels(), self.labels(2)
        text = json.dumps(first)
        for field in ("v1", "v2", "ranking", "discipline", "eligible", "q01"):
            self.assertNotIn(field, text)
        self.assertFalse({r["token"] for r in first["rows"]} & {r["token"] for r in second["rows"]})
        second["rows"][0]["grade"] = int(not second["rows"][0]["grade"])
        report = compare(self.source, first, second)
        self.assertEqual(report["repeat"]["labels"], 3)
        self.assertEqual(report["repeat"]["disagreements"], 1)
        self.assertLess(report["repeat"]["cohenKappa"], 1)
        rows = report["groups"]["研究方向"]
        self.assertEqual(rows["v1"]["hit@5"], 0)
        self.assertEqual(rows["v1"]["recall@10"], .5)
        self.assertIsNone(rows["v1"]["reasonAccuracy"])
        self.assertEqual(rows["v2"]["ndcg@10"], 1)
        self.assertEqual(rows["v2"]["reasonAccuracy"], 1)
        self.assertEqual(rows["v2"]["disciplineCoverage"], {"cs": 1})

    def test_invalid_input(self):
        for change in (lambda c: c.update(releaseId="other"),
                       lambda c: c["rankings"].update(v1=["c"]),
                       lambda c: c["rankings"].update(full=["a"]),
                       lambda c: c["rankings"].update(v1=["a", "a"]),
                       lambda c: c["reasons"]["v2"]["a"].update(quote="wrong")):
            source = json.loads(json.dumps(self.source))
            change(source["cases"][0])
            with self.assertRaises(ValueError):
                prepare(source, 1)
        with self.assertRaises(ValueError):
            unique([("a", 0), ("a", 1)])

    def test_incomplete_or_edited(self):
        for change in (lambda rows: rows.pop(), lambda rows: rows.append(rows[0]),
                       lambda rows: rows[0].update(grade=True), lambda rows: rows[0].update(profile="edited")):
            form = self.labels()
            change(form["rows"])
            with self.assertRaises(ValueError):
                compare(self.source, form)

    def test_empty(self):
        self.case.update(candidates={}, reasons={}, rankings=dict(v1=[], v2=[], full=[]))
        metrics = compare(self.source, self.labels())["groups"]["研究方向"]["v2"]
        self.assertIsNone(metrics["ndcg@10"])
        self.assertIsNone(metrics["recall@10"])
        self.assertEqual(metrics["hit@5"], 0)
