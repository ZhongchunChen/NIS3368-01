#!/usr/bin/env python3
"""Refresh, verify or schedule CS data, or collect an independent EE/ECE cohort."""

import argparse
import json
import sys
from pathlib import Path

from cs30.compatibility import verify_reference
from cs30.engine import CODE
from cs30.runner import isolated, run, settings
from cs30.schedule import manage
from cs30.seed import import_bundle
from cs30.verify import verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", type=Path, default=CODE / "settings.json", help="Path to the JSON configuration file"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    micro = sub.add_parser("microelectronics", help="Collect EE/ECE faculty into a new, separate directory")
    micro.add_argument("--output", type=Path, required=True, help="A new directory for this collection")
    micro.add_argument("--sources", type=Path, default=CODE / "microelectronics_sources.json")
    micro.add_argument("--compare-cs", type=Path, help="Extracted CS release for read-only overlap checks")
    micro.add_argument("--profiles-only", action="store_true", help="Skip bibliographies and citations")
    refresh = sub.add_parser("run", help="Verify sources and publish a new release now")
    refresh.add_argument(
        "--fresh",
        action="store_true",
        help="Start with an empty database and cache in a new isolated directory",
    )
    check = sub.add_parser("verify", help="Verify a published release")
    check.add_argument("--version", type=Path, help="Release directory. Defaults to latest.")
    check.add_argument(
        "--baseline", type=Path, help="Compare filenames and required fields with this extracted release"
    )
    init = sub.add_parser("init", help="Import the verified baseline from a portable bundle")
    init.add_argument("--from-bundle", required=True, type=Path)
    timer = sub.add_parser("schedule", help="Manage the current user’s macOS crawler schedule")
    timer.add_argument("action", choices=["preview", "install", "status", "remove"])
    timer.add_argument("--days", help="For example daily, sat or tue,fri")
    timer.add_argument("--time", help="24-hour HH:MM")
    args = parser.parse_args()
    config = args.config.expanduser().resolve()
    s = settings(config)
    if args.cmd == "microelectronics":
        from cs30.discipline import run as collect_microelectronics

        result = collect_microelectronics(s, args.output, args.sources, args.compare_cs, args.profiles_only)
    elif args.cmd == "run":
        result = run(isolated(s) if args.fresh else s)
    elif args.cmd == "verify":
        version = args.version or s["history_dir"] / "latest"
        result = verify(version)
        if args.baseline:
            result["format_compatibility"] = verify_reference(version, args.baseline)
    elif args.cmd == "init":
        result = import_bundle(args.from_bundle)
    else:
        result = manage(args.action, s, config, args.days, args.time)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except (OSError, RuntimeError, ValueError, KeyError) as err:
        sys.exit("Faculty refresh: " + str(err))
