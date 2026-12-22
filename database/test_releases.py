import unittest
from database.releases import project, encode, activate


class Releases(unittest.TestCase):
    def test_version(self):
        profile = dict(id="a", name="A", school_key="s")
        school = dict(school="S", rank=1, unified_author_work_rows=1)
        work = dict(title="A", kind="preprint", year=2023, evidence=[dict(source="site")], work_id="work:a")
        def entry(items):
            return project(profile, school, items, (2022, 2026))
        old = entry([work])
        new = entry([dict(work, work_id="conf/a", kind="published", year=2025)])
        self.assertEqual(old["annual"], {})
        self.assertEqual(new["annual"], {2025: 1})
        self.assertNotEqual(encode(old), encode(new))
        self.assertEqual(entry([])["advisor"]["papers"], [])
        with self.assertRaises(ValueError):
            entry([work, work])
        with self.assertRaises(ValueError):
            activate("bad")

    def test_archive_formats_and_per_appointment_evidence(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile
        import json
        from database.releases import build

        day = "2026-12-07"
        for multi in [False, True]:
            with self.subTest(multi=multi), TemporaryDirectory() as tmp:
                path = Path(tmp)
                (path / "分校压缩包").mkdir()
                school = dict(school_key="s", school="Example", name_zh="示例", short="EX", package="s.zip",
                              programs=[], rank=1, row=1, rank_source="https://example.test", as_of=day,
                              coverage=dict(personnel=2))
                totals = dict(personnel=2)
                if multi:
                    school.update(unified_author_work_rows=2, distinct_unified_works=1)
                    totals.update(unified_author_work_rows=2, distinct_unified_works=1)
                else:
                    school.update(recent_author_work_rows=2, distinct_recent_dblp_works=1)
                    totals.update(recent_author_work_rows=2, distinct_recent_dblp_works_across_schools=1)
                manifest = dict(as_of=day, school_count=1, schools=[school], totals=totals)
                (path / "覆盖与来源.json").write_text(json.dumps(manifest))
                with ZipFile(path / "分校压缩包/s.zip", "w") as z:
                    z.writestr("coverage.json", json.dumps(school))
                    z.writestr("programs.json", "[]")
                    z.writestr("sources.json", "{}")
                    z.writestr("csrankings_coverage.json", "{}")
                    records, works = [], []
                    for i, fid in enumerate(["a", "b"]):
                        notice = dict(method="dated_first_party_statement", term_label="Fall 2027",
                                      year=2027, degree="PhD", status="looking", source="https://example.test")
                        records.append(json.dumps(dict(id=fid, school_key="s", name="Prof " + fid, as_of=day,
                            title=dict(value="Professor"), role_group="faculty", scope_basis="directory",
                            current_appointment=dict(as_of=day, source=notice["source"]),
                            admissions=dict(verified_notices=[notice]))))
                        work = dict(faculty_id=fid, title="Research", year=2023+2*i, venue="Conference")
                        if multi:
                            work.update(work_id="work:shared", kind=["preprint", "published"][i],
                                        evidence=[dict(source="example")])
                        else:
                            work.update(dblp_key="conf/shared")
                        works.append(json.dumps(work))
                    z.writestr("faculty.jsonl", "\n".join(records))
                    z.writestr(("works" if multi else "publications") + "_2022_2026.jsonl", "\n".join(works))
                a, b = build(path)["entries"]
                self.assertEqual(a["annual"], {} if multi else {2023: 1})
                self.assertEqual(b["annual"], {2025: 1})
                self.assertEqual(b["advisor"]["admissions"][0]["yearBasis"], "entry")
