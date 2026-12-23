"""Emit SQL for a disposable test database only. Never opens a database connection."""
import hashlib
import json
from database.releases import activate, canonical_bytes, encode, project


def fixture():
    entries = []
    for person, school in [("stanford-alice-chen", "stanford"), ("stanford-bob-lee", "stanford"),
                           ("mit-carol-wang", "mit")]:
        profile = dict(id=person, name=person.split("-", 1)[1].replace("-", " ").title(),
                       school_key=school, title=dict(value="Professor"),
                       official_topics=[dict(value="robotics and machine learning")])
        entries.append(project(profile, dict(school=school, rank=1, unified_author_work_rows=1),
                               [], (2022, 2026)))
    data = dict(snapshotDate="2026-12-07", firstYear=2022, lastYear=2026,
                rankingVersion="cs-v2.0", entries=entries)
    key = hashlib.sha256(canonical_bytes(data) + b"smoke").hexdigest()[:32]
    return key, data


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--disposable-test-db", action="store_true", required=True,
                        help="confirm this fixture targets an isolated test database")
    args = parser.parse_args()
    key, data = fixture()
    checksum, blob = encode(data)
    with args.output.open("x") as out:
        json.dump(dict(releaseId=key, batchRevision="smoke", **data), out)
    print(f"""INSERT INTO data_releases
 (release_id,snapshot_date,batch_revision,ranking_version,index_collection,projection_checksum,projection)
 VALUES ('{key}','2026-12-07','smoke','cs-v2.0','jl_{key}','{checksum}',X'{blob.hex()}');""")
    print(activate(key))
