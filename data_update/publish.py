"""Publish a verified CS archive. Only the final conditional write changes readers."""
import hashlib
import logging
import os
import re
import subprocess

import requests

from database.releases import build, canonical_bytes, encode

LOG = logging.getLogger(__name__)


def sql(statement):
    database = os.getenv("MYSQL_DATABASE", "jiaoliu")
    user = os.getenv("PUBLISH_MYSQL_USER") or os.getenv("MYSQL_USER", "jiaoliu")
    password = os.getenv("PUBLISH_MYSQL_PASSWORD") or os.environ["MYSQL_PASSWORD"]
    command = [
        os.getenv("MYSQL_CLIENT", "mysql"), "--no-defaults", "--batch", "--skip-column-names",
        "--binary-mode", "--max-allowed-packet=256M", "--connect-timeout=10", "--protocol=TCP",
        "--ssl-mode=REQUIRED", "--host=" + os.getenv("MYSQL_HOST", "mysql"),
        "--port=" + os.getenv("MYSQL_PORT", "3306"), "--user=" + user, "--database=" + database,
    ]
    result = subprocess.run(command, input=statement.encode(), stdout=subprocess.PIPE,
                            env={**os.environ, "MYSQL_PWD": password}, check=True)
    return result.stdout.decode().strip()


def index_release(key):
    with requests.Session() as session:
        session.trust_env = False
        result = session.post("http://ai:8000/internal/v2/index-release/" + key,
                              headers={"X-Internal-Token": os.environ["V2_PUBLISH_TOKEN"]},
                              timeout=(5, 3600), allow_redirects=False)
        if result.status_code != 200:
            raise RuntimeError(f"Index not verified (HTTP {result.status_code}), check AI logs")
        return result.json()


def publish(source):
    data = build(source)
    day = data["snapshotDate"]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("invalid snapshot date")
    raw = canonical_bytes(data)
    model = os.environ["EMBEDDING_MODEL"].strip()
    revision = "auto-" + hashlib.sha256(model.encode() + b"\0" + raw).hexdigest()[:40]
    key = hashlib.sha256(raw + revision.encode()).hexdigest()[:32]
    current = sql("""SELECT release_id,ranking_version,COALESCE(snapshot_date,'unknown')
                     FROM active_release JOIN data_releases USING(release_id) WHERE slot=1""")
    previous = ""
    if current:
        previous, version, active_date = current.split("\t")
        if (not re.fullmatch("[a-f0-9]{32}", previous) or version != "cs-v2.0"
                or active_date > day):
            raise ValueError("refusing to replace a newer or multi-discipline release")
    checksum, blob = encode(data)
    LOG.info("CS release %s appointments=%d bytes=%d compressed=%d", key, len(data["entries"]), len(raw), len(blob))
    if not sql(f"SELECT 1 FROM data_releases WHERE release_id='{key}'"):
        sql(f"""INSERT INTO data_releases
             (release_id,snapshot_date,batch_revision,ranking_version,index_collection,projection_checksum,projection)
             VALUES ('{key}','{day}','{revision}','cs-v2.0','jl_{key}','{checksum}',X'{blob.hex()}');""")
    verified = index_release(key)
    if (verified.get("releaseId") != key or verified.get("model") != model
            or verified.get("appointments") != len(data["entries"]) or not verified.get("documents")):
        raise ValueError("unexpected index receipt")
    if previous == key:
        if sql("SELECT release_id FROM active_release WHERE slot=1") != key:
            raise RuntimeError("active release changed during verification")
        return key
    valid = f"""SELECT release_id FROM data_releases WHERE release_id='{key}'
                AND SHA2(projection,256)=projection_checksum"""
    if previous:
        switch = f"UPDATE active_release SET release_id='{key}',activated_at=NOW() WHERE slot=1 AND release_id='{previous}' AND EXISTS ({valid})"
    else:
        switch = f"INSERT INTO active_release(slot,release_id) SELECT 1,release_id FROM ({valid}) AS verified"
    if sql(switch + "; SELECT release_id FROM active_release WHERE slot=1;") != key:
        raise RuntimeError("active release changed during publication")
    LOG.info("Published %s appointments=%d documents=%d embedded=%d", key, len(data["entries"]),
             verified["documents"], verified["embedded"])
    return key
