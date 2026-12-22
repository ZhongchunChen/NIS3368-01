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
