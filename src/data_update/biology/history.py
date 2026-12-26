"""Reconstruct retained school exports from one immutable published snapshot."""
import json
import subprocess

from database.init_mysql import sql_value
from database.import_bio import check


def restore(command, env, keys, dest):
    def query(sql):
        result = subprocess.check_output([*command, "-NBre", sql], env=env)
        return [json.loads(line) for line in result.splitlines()]

    latest = query("SELECT JSON_ARRAY(snapshot_id, manifest) FROM bio_snapshots "
                   "ORDER BY observed_on DESC, batch_no DESC LIMIT 1")
    check(latest, "No previous biology snapshot")
    sid, manifest = latest[0]
    dates = {k: batch["observed_on"] for batch in manifest["batches"] for k in batch["schools"]}
    roots = []
    counts = {}
    for key in sorted(keys):
        check(key in dates, f"No published biology data for {key}")
        where = f"snapshot_id={sql_value(sid)} AND school_key={sql_value(key)}"
        people = query(f"SELECT dossier FROM bio_faculty WHERE {where} ORDER BY faculty_id")
        check(people, f"Empty historical biology roster for {key}")
        papers = query("SELECT attribution FROM bio_faculty_publications "
                       f"WHERE snapshot_id={sql_value(sid)} AND faculty_id IN "
                       f"(SELECT faculty_id FROM bio_faculty WHERE {where}) ORDER BY faculty_id, work_id")
        programs = query("SELECT JSON_OBJECT('url', program_url, 'rotation_policy', rotation_policy) "
                         f"FROM bio_schools WHERE {where}")
        check(len(programs) == 1, f"Missing historical biology school {key}")
        root = dest / key
        folder = root / key
        folder.mkdir(parents=True)
        meta = dict(schema="biology-v3", discipline="bio", stage="retained",
                    observed_on=dates[key], schools=[key])
        (root / "manifest.json").write_text(json.dumps(meta), encoding="utf8")
        (folder / "programs.json").write_text(json.dumps(programs), encoding="utf8")
        for name, rows in (("faculty", people), ("publications", papers)):
            (folder / (name + ".jsonl")).write_text(
                "".join(json.dumps(row) + "\n" for row in rows), encoding="utf8")
        roots.append(root)
        counts[key] = len(people)
    return roots, counts
