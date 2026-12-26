from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from zipfile import BadZipFile

from .database import initialize, publish
from .pipeline import check, collect, quality_markdown
from .sources import Fetcher

FAILURES = (OSError, ValueError, KeyError, BadZipFile, subprocess.CalledProcessError)


def collect_and_write(args):
    cache_dir = args.cache_dir or args.output / 'http_cache'
    source = Fetcher(cache_dir, args.cache_only, args.cache_hours)
    snapshot = collect(source, args.publication_pages, args.profile_limit)
    target = args.output / 'snapshots' / snapshot['snapshot_id']
    target.mkdir(parents=True, exist_ok=True)
    (target / 'snapshot.json').write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding='utf-8')
    (target / 'quality.md').write_text(quality_markdown(snapshot), encoding='utf-8')
    with (target / 'rankings.csv').open('w', newline='', encoding='utf-8-sig') as report:
        columns = ('taxonomy', 'topic_code', 'topic_name', 'school_key', 'fractional_score', 'paper_count', 'matched_faculty', 'input_scope')
        writer = csv.DictWriter(report, fieldnames=columns)
        writer.writeheader()
        writer.writerows(sorted(snapshot['rankings'], key=lambda r: (r['taxonomy'], r['topic_code'], -float(r['fractional_score']), r['school_key'])))
    print(json.dumps(snapshot['quality']['totals'], ensure_ascii=False), flush=True)
    print(f'Local snapshot and quality report are in {target}', flush=True)
    check(snapshot)
    return snapshot


def scheduled_updates(args):
    args.output.mkdir(parents=True, exist_ok=True)
    state_file = args.output / 'schedule.json'
    if state_file.exists():
        state = json.loads(state_file.read_text(encoding='utf-8'))
    else:
        state = {}

    def save_state():
        scratch = state_file.with_suffix(f'.{os.getpid()}.tmp')
        scratch.write_text(json.dumps(state), encoding='utf-8')
        scratch.replace(state_file)

    while True:
        pending = state.get('pending')
        seconds = args.interval_hours * 3600 - (time.time() - state.get('last_success', 0))
        if not pending and seconds > 0:
            time.sleep(min(seconds, 60))
            continue
        try:
            if pending:
                path = args.output / 'snapshots' / pending / 'snapshot.json'
                snapshot = json.loads(path.read_text(encoding='utf-8'))
            else:
                snapshot = collect_and_write(args)
                state['pending'] = snapshot['snapshot_id']
                save_state()
            publish(args, snapshot)
            state = {'last_success': time.time()}
            save_state()
        except FAILURES as exc:
            print(f'Mathematics update will retry in {args.retry_seconds} seconds: {exc}', file=sys.stderr, flush=True)
            time.sleep(args.retry_seconds)


def main():
    parser = argparse.ArgumentParser(description='Collect, validate and load the mathematics pilot into Jiaoliu MySQL.')
    parser.add_argument('action', choices=('collect', 'verify', 'init-schema', 'sync', 'run', 'schedule'))
    parser.add_argument('--output', type=Path, default=Path('math_data'))
    parser.add_argument('--cache-dir', type=Path)
    parser.add_argument('--cache-only', action='store_true')
    parser.add_argument('--cache-hours', type=float, default=24)
    parser.add_argument('--profile-limit', type=int, default=30, help='Extra official profile requests per department')
    parser.add_argument('--publication-pages', type=int, default=4, help='OpenAlex pages per school and year, 100 works per page')
    parser.add_argument('--interval-hours', type=float, default=168)
    parser.add_argument('--retry-seconds', type=int, default=300)
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--database', default=os.environ.get('MYSQL_DATABASE', 'jiaoliu'))
    parser.add_argument('--host', default=os.environ.get('MYSQL_HOST', '127.0.0.1'))
    parser.add_argument('--port', default=os.environ.get('MYSQL_PORT', '3306'))
    parser.add_argument('--user', default=os.environ.get('MYSQL_USER', 'root'))
    parser.add_argument('--mysql-client', default=os.environ.get('MYSQL_CLIENT', 'mysql'))
    parser.add_argument('--password', action='store_true')
    args = parser.parse_args()
    if args.action in {'verify', 'sync'} and not args.snapshot:
        parser.error('--snapshot is required for verify and sync')
    if args.profile_limit < 0 or not 1 <= args.publication_pages <= 100 or args.cache_hours < 0:
        parser.error('Use a nonnegative profile limit and cache age, and between 1 and 100 publication pages')
    if args.interval_hours <= 0 or args.retry_seconds <= 0:
        parser.error('Schedule interval and retry delay must be positive')
    try:
        if args.action == 'init-schema':
            initialize(args)
        elif args.action == 'schedule':
            scheduled_updates(args)
        elif args.action in {'verify', 'sync'}:
            snapshot = json.loads(args.snapshot.read_text(encoding='utf-8'))
            check(snapshot)
            if args.action == 'sync':
                publish(args, snapshot)
        else:
            snapshot = collect_and_write(args)
            if args.action == 'run':
                publish(args, snapshot)
    except FAILURES as exc:
        print(f'Mathematics update failed: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
