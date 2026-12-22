"""Offline pilot snapshot and optional disposable MySQL release round trip."""
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from data_update.math_pilot import database as pilot
from data_update.math_pilot.pipeline import snapshot_id
from database import releases
from database.init_mysql import import_to_mysql
from database.math_release import PILOT_METHOD, project_math
from database.mock.v2_fixture import fixture

ROOT = Path(__file__).parent


def sample():
    now = "2026-12-22T08:00:00+00:00"
    url = "https://example.test/math"
    person = "a"*64
    work = "b"*64
    programs = [dict(program_key=track, school_key="mit", school_name="MIT", ror_id="test",
                     program_name=track, degree=degree, track=track, delivery="campus", admissions_url=url, facts=[])
                for track, degree in [("pure", "PhD/ScD"), ("applied", "MS")]]
    data = dict(as_of=now[:10], year_from=2019, year_to=2025, method_version=PILOT_METHOD, captured_at=now,
                quality=dict(valid_program_rosters=True, schools={"mit": dict(work_pages=[])}),
                programs=programs, people=[dict(person_key=person, name="Example Author")],
                appointments=[dict(person_key=person, program_key=p["program_key"], school_key="mit",
                                   title="Professor", roster_role="core", advisor_eligibility="unknown",
                                   current_recruitment="unknown", profile_url=url, source_url=url, observed_at=now,
                                   research_interests=[dict(label="Geometry")]) for p in programs],
                works=[dict(work_key=work, doi="10.1234/test", openalex_id="W123", publication_year=2019,
                            title="Geometry", journal="Sample", author_count=2, observed_at=now)],
                authorships=[dict(work_key=work, byline_position=i, name=name, openalex_author_id=f"A{i}",
                                  affiliations=["I1", "I2"], pilot_matches={"mit": person} if i == 1 else {})
                             for i, name in enumerate(["Example Author", "Other"], 1)],
                work_topics=[dict(work_key=work, taxonomy="MSC2020", topic_code="53", topic_name="Geometry",
                                  primary_topic=True, source_url=url)], rankings=[], source_checks=[])
    data["snapshot_id"] = snapshot_id(data)
    return data


class MathRelease(unittest.TestCase):
    def test_credit(self):
        info, (a, b) = project_math(sample())
        self.assertEqual(info["firstYear"], 2019)
        self.assertEqual(a["personId"], b["personId"])
        self.assertNotEqual(a["appointmentId"], b["appointmentId"])
        self.assertEqual(a["math"]["annualCredit"], {2019: .25})
        self.assertEqual(a["math"]["scope"], "openalex_sample")
        self.assertEqual(a["fields"], ["MSC2020 53"])
        self.assertEqual(a["advisor"]["admissions"], [])

    def test_invalid(self):
        data = sample()
        data["authorships"][1]["byline_position"] = 1
        with self.assertRaisesRegex(ValueError, "checksum"):
            project_math(data)
        data["snapshot_id"] = snapshot_id(data)
        with self.assertRaisesRegex(ValueError, "position"):
            project_math(data)

    @unittest.skipUnless(os.environ.get("MYSQL_TEST_COMMAND"), "requires disposable MySQL")
    def test_activate(self):
        cmd = json.loads(os.environ["MYSQL_TEST_COMMAND"])
        db = "math_test_" + uuid4().hex
        self.addCleanup(subprocess.run, cmd, input=f"DROP DATABASE IF EXISTS {db}", text=True, check=True)
        import_to_mysql(cmd, db)
        cmd = cmd + ["--database="+db, "--batch", "--skip-column-names"]

        def sql(statement):
            return subprocess.check_output(cmd, input=statement, text=True).strip()

        sql((ROOT/"math_schema.sql").read_text())
        migrate = (ROOT/"migrations/002_math_releases.sql").read_text()
        sql(migrate)
        sql((ROOT/"migrations/002_rollback.sql").read_text())
        sql(migrate)
        with patch.object(pilot, "connection", return_value=(cmd, os.environ.copy())):
            pilot.publish(None, sample())
            pilot.publish(None, sample())
        self.assertEqual(sql("SELECT COUNT(*) FROM math_appointments"), "2")
        sql("INSERT INTO faculty_snapshots VALUES ('2026-12-07',2022,2026,'{}')")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"snapshot.json"
            path.write_text(json.dumps(sample()))
            keys = []
            for rev in ("cs", "math", "both"):
                out = Path(folder)/(rev+".json")
                args = ["releases", "--revision", rev, "--output", str(out)]
                if rev != "math":
                    args += ["--source", folder]
                if rev != "cs":
                    args += ["--math-snapshot", str(path)]
                with patch("sys.argv", args), patch.object(releases, "build", return_value=fixture()[1]), \
                        redirect_stdout(io.StringIO()) as buf, redirect_stderr(io.StringIO()):
                    releases.main()
                sql(buf.getvalue())
                payload = json.loads(out.read_text())
                keys.append(payload["releaseId"])
                self.assertEqual(sql(releases.activate(keys[-1])), keys[-1])
            self.assertEqual(len(payload["entries"]), 5)
            dsn = os.environ.get("TEST_MYSQL_DSN", "")
            if dsn.endswith("/jiaoliu"):
                env = dict(os.environ, MATH_TEST_DSN=dsn.removesuffix("jiaoliu")+db)
                subprocess.run(["go", "test", "-count=1", "-tags=integration", "./internal/discipline",
                                "-run", "TestMixedReleaseStore"], cwd=ROOT.parent/"backend", env=env, check=True)
            self.assertEqual(sql(releases.activate(keys[0])), keys[0])
