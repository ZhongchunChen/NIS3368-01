from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryFile

from database.init_mysql import sql_row, sql_value, write_inserts

from .pipeline import check


SCHEMA = Path(__file__).resolve().parents[2] / 'database' / 'math_schema.sql'
TABLES = {
    'programs': ('program_key', 'school_key', 'school_name', 'ror_id', 'program_name', 'degree', 'track', 'delivery', 'admissions_url', 'facts'),
    'people': ('person_key', 'name'),
    'appointments': ('program_key', 'person_key', 'title', 'roster_role', 'advisor_eligibility', 'current_recruitment',
                     'profile_url', 'source_url', 'observed_at', 'research_interests'),
    'works': ('work_key', 'doi', 'openalex_id', 'publication_year', 'title', 'journal', 'author_count', 'observed_at'),
    'authorships': ('work_key', 'byline_position', 'openalex_author_id', 'name', 'affiliations', 'pilot_matches'),
    'work_topics': ('work_key', 'taxonomy', 'topic_code', 'topic_name', 'primary_topic', 'source_url'),
    'rankings': ('school_key', 'taxonomy', 'topic_code', 'topic_name', 'fractional_score', 'paper_count', 'matched_faculty', 'input_scope'),
    'source_checks': ('source_key', 'source_url', 'source_kind', 'state', 'http_status', 'observed_at', 'detail'),
}


def serialize(value, column=None):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    if isinstance(value, bool):
        return int(value)
    if value and column in {'observed_at', 'captured_at'}:
        return datetime.fromisoformat(value).astimezone(timezone.utc).replace(tzinfo=None).isoformat(sep=' ')
    return value


def connection(args):
    if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]{0,63}', args.database):
        raise ValueError('Invalid MySQL database name')
    command = [args.mysql_client, '--no-defaults', '--default-character-set=utf8mb4', '--binary-mode',
               '--connect-timeout=10', '--database=' + args.database]
    for key in ('host', 'port', 'user'):
        value = getattr(args, key)
        if value:
            command.append(f'--{key}={value}')
    if args.password:
        command.append('--password')
    environment = os.environ.copy()
    if not args.password and environment.get('MYSQL_PASSWORD'):
        environment['MYSQL_PWD'] = environment['MYSQL_PASSWORD']
    return command, environment


def initialize(args):
    command, environment = connection(args)
    with SCHEMA.open('rb') as sql:
        subprocess.run(command, stdin=sql, env=environment, check=True)


def publish(args, payload):
    publish_snapshot(*connection(args), payload)


def publish_snapshot(command, environment, payload):
    check(payload)
    if not payload['works']:
        raise ValueError('The snapshot contains no matched journal publications and cannot replace the current dataset')
    sid = payload['snapshot_id']
    key_sql = sql_value(sid)
    values = sql_row((sid, payload['as_of'], serialize(payload['captured_at'], 'captured_at'), payload['year_from'],
                      payload['year_to'], payload['method_version'], serialize(payload['quality'])))
    with TemporaryFile(mode='w+b') as sql:
        sql.write(f"""SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION';
SET SESSION time_zone = '+00:00';
START TRANSACTION;
INSERT INTO math_snapshots (snapshot_id, observed_on, captured_at, publication_year_from, publication_year_to, method_version, quality)
VALUES {values} ON DUPLICATE KEY UPDATE snapshot_id = math_snapshots.snapshot_id;
""".encode('ascii'))
        for name, columns in TABLES.items():
            rows = ((sid, *(serialize(record[column], column) for column in columns)) for record in payload[name])
            write_inserts(sql, 'math_' + name, ('snapshot_id', *columns), rows, keys=('snapshot_id',))
        sql.write(f"""
INSERT INTO math_current_snapshot (dataset, snapshot_id) VALUES ('math', {key_sql}) AS incoming
ON DUPLICATE KEY UPDATE snapshot_id = IF(
  (SELECT captured_at FROM math_snapshots WHERE snapshot_id = incoming.snapshot_id) >=
  (SELECT captured_at FROM math_snapshots WHERE snapshot_id = math_current_snapshot.snapshot_id),
  incoming.snapshot_id, math_current_snapshot.snapshot_id);
COMMIT;
""".encode('ascii'))
        sql.seek(0)
        subprocess.run(command, stdin=sql, env=environment, check=True)
