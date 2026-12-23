import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import uuid

from database.import_micro import TOPICS, audit, insert, load, verify

ROOT = Path(__file__).parent


def fixture(root, n=2, year=2026):
    day = f"{year}-12-01"
    school = dict(school_key="cmu", school="Example", as_of=day, coverage={"personnel": n},
                  unified_author_work_rows=n)
    manifest = dict(discipline="microelectronics", as_of=day, school_count=1, schools=[school],
                    sources={"publication_window": f"{year-4}_{year}"},
                    totals=dict(personnel=n, distinct_unified_works=1, unified_author_work_rows=n))
    report = dict(day=day, profiles_only=False, count=n, associations=n, distinct_works=1,
                  schools={"cmu": {"count": n}}, labels={t: t.upper() for t in sorted(TOPICS)})
    for filename, data in [("覆盖与来源.json", manifest), ("覆盖率.json", report)]:
        (root / filename).write_text(json.dumps(data))
    with (root / "faculty.jsonl").open("w") as people, (root / "publications.jsonl").open("w") as works:
        for i in range(n):
            fid = f"example-{i}"
            person = dict(id=fid, school_key="cmu", name=f"Faculty {i}", as_of=day,
                          title={"value": "Professor"}, official_profile="https://example.org/f",
                          microelectronics=dict(tier="both", tags=["eda", "analog"],
                              evidence=[dict(excerpt="Circuit design", terms={"eda": "design"},
                                             source="https://example.org/topic")]),
                          admissions={"verified_notices": [dict(year=year+1, year_basis="entry",
                              status="open", degree="PhD", source="https://example.org/admit")]},
                          verified_counts={"OpenAlex": dict(value=0, date=day, url="https://example.org/c")})
            paper = dict(faculty_id=fid, work_id="shared", title="Analog design", kind="published",
                         year=year, evidence=[{"source": "openalex"}], microelectronics_tags=["analog", "eda"])
            print(json.dumps(person), file=people)
            print(json.dumps(paper), file=works)


class MicroTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fixture(self.root)

    def test_shared_work(self):
        sid, rows = load(self.root)
        self.assertEqual(sid, load(self.root)[0])
        self.assertEqual([("shared",)], rows["publications"])
        self.assertEqual({"faculty": 2, "works": 1, "attributions": 2}, audit(sid, rows)["schools"]["cmu"])
        self.assertEqual(2, len(rows["faculty_publications"]))
        self.assertEqual(0, rows["citation_observations"][0][2])

    def test_reject_invalid(self):
        for file, patch in [("覆盖率.json", {"profiles_only": True}), ("覆盖率.json", {"count": 1}),
                            ("覆盖与来源.json", {"discipline": "cs"}),
                            ("publications.jsonl", {"faculty_id": "other"}),
                            ("publications.jsonl", {"microelectronics_tags": ["bad"]}),
                            ("publications.jsonl", {"faculty_id": "example-1"})]:
            fixture(self.root)
            path = self.root / file
            lines = path.read_text().splitlines()
            lines[0] = json.dumps(dict(json.loads(lines[0]), **patch))
            path.write_text("\n".join(lines))
            with self.assertRaises(ValueError):
                load(self.root)

    @unittest.skipUnless(os.environ.get("MYSQL_TEST_COMMAND"), "disposable MySQL required")
    def test_atomic(self):
        cmd = json.loads(os.environ["MYSQL_TEST_COMMAND"])
        db = "test_micro_" + uuid.uuid4().hex
        subprocess.run(cmd + ["-e", "CREATE DATABASE " + db], check=True)
        self.addCleanup(subprocess.run, cmd + ["-e", "DROP DATABASE " + db], check=True)
        cmd = cmd + ["--database=" + db]
        subprocess.run(cmd, input=(ROOT / "micro_schema.sql").read_bytes(), check=True)
        sid, rows = load(self.root)
        self.assertTrue(insert(cmd, sid, rows))
        self.assertFalse(insert(cmd, sid, rows))
        verify(cmd, sid, rows)
        fixture(self.root, 32)
        sid, rows = load(self.root)
        broken = dict(rows, faculty_topics=[("missing", "analog")])
        with self.assertRaises(subprocess.CalledProcessError):
            insert(cmd, sid, broken)
        self.assertTrue(insert(cmd, sid, rows))
        self.assertEqual(b"2", subprocess.check_output(cmd + ["-NBe", "SELECT COUNT(*) FROM micro_snapshots"]).strip())
        dsn = os.getenv("TEST_MYSQL_DSN", "")
        if dsn.endswith("/jiaoliu"):
            env = dict(os.environ, MICRO_TEST_DSN=dsn.removesuffix("jiaoliu")+db+"?parseTime=true")
            subprocess.run(["go", "test", "-count=1", "-tags=integration", "./internal/discipline",
                            "-run", "TestMicroSnapshot"], cwd=ROOT.parent/"backend", env=env, check=True)
