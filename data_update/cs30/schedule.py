"""User-level macOS calendar scheduling using the machine's local timezone."""

from __future__ import annotations

import os
import platform
import plistlib
import re
import subprocess
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from .engine import CODE
from .net import atomic

WEEK = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}


def calendar(days, time):
    if not isinstance(time, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time):
        raise ValueError("Use 24-hour HH:MM, for example 23:59")
    if isinstance(days, str):
        days = [v.strip().lower() for v in days.split(",")]
    if (
        not isinstance(days, list)
        or not days
        or any(d not in [*WEEK, "daily"] for d in days)
        or ("daily" in days and len(days) != 1)
    ):
        raise ValueError("Use daily or a combination of mon,tue,wed,thu,fri,sat,sun")
    hh, mm = map(int, time.split(":"))
    base = {"Hour": hh, "Minute": mm}
    return (
        [base]
        if days == ["daily"] or set(days) == set(WEEK)
        else [dict(base, Weekday=WEEK[d]) for d in dict.fromkeys(days)]
    )


def same_zone(zone):
    ZoneInfo(zone)
    # launchd interprets StartCalendarInterval in the operating system's calendar.
    path = Path("/etc/localtime")
    if path.exists():
        for base in (Path("/usr/share/zoneinfo"), Path("/var/db/timezone/zoneinfo")):
            p = base / zone
            if p.is_file() and p.read_bytes() == path.read_bytes():
                return True
    return False


def identity(config):
    label = "local.cs30.faculty-watch." + sha256(str(config.resolve()).encode()).hexdigest()[:12]
    return label, Path.home() / "Library" / "LaunchAgents" / (label + ".plist")


def plan(settings, config, days=None, time=None):
    label, path = identity(config)
    sch = settings["schedule"]
    intervals = calendar(days if days is not None else sch["days"], time if time is not None else sch["time"])
    log = settings["history_dir"] / "logs"
    return path, dict(
        Label=label,
        ProgramArguments=[
            str(CODE / ".venv" / "bin" / "python"),
            "-u",
            str(CODE / "refresh_faculty.py"),
            "--config",
            str(config.resolve()),
            "run",
        ],
        WorkingDirectory=str(CODE),
        StartCalendarInterval=intervals,
        StandardOutPath=str(log / "scheduled.log"),
        StandardErrorPath=str(log / "scheduled-error.log"),
        EnvironmentVariables={"PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"},
    )


def invoke(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True)


def manage(action, settings, config, days=None, time=None):
    path, data = plan(settings, config, days, time)
    label = data["Label"]
    scope = f"gui/{os.getuid()}"
    target = scope + "/" + label
    if action == "preview":
        return {
            "plist": str(path),
            "timezone": settings["timezone"],
            "StartCalendarInterval": data["StartCalendarInterval"],
            "command": data["ProgramArguments"],
        }
    if platform.system() != "Darwin":
        raise ValueError("This command installs a launchd job on macOS. Use your system scheduler to invoke the run command on other platforms.")
    known = invoke("print", target).returncode == 0
    if action == "status":
        saved = plistlib.loads(path.read_bytes()) if path.exists() else {}
        return {
            "installed": path.exists(),
            "loaded": known,
            "installed_calendar": saved.get("StartCalendarInterval"),
            "settings_calendar": data["StartCalendarInterval"],
            "timezone": settings["timezone"],
            "system_timezone_matches": same_zone(settings["timezone"]),
            "plist": str(path),
        }
    if action == "remove":
        if known:
            result = invoke("bootout", target)
            if result.returncode:
                raise RuntimeError(result.stderr.strip())
        path.unlink(missing_ok=True)
        return {"installed": False, "loaded": False, "plist": str(path)}
    if not same_zone(settings["timezone"]):
        raise ValueError(
            f"The system timezone differs from {settings['timezone']}. launchd uses the system clock."
        )
    encoded = plistlib.dumps(data)
    previous = path.read_bytes() if path.exists() else None
    if known and previous == encoded:
        return {
            "installed": True,
            "loaded": True,
            "calendar": data["StartCalendarInterval"],
            "timezone": settings["timezone"],
        }
    Path(data["StandardOutPath"]).parent.mkdir(parents=True, exist_ok=True)
    if known:
        res = invoke("bootout", target)
        if res.returncode:
            raise RuntimeError(res.stderr.strip())
    try:
        atomic(path, encoded)
        result = invoke("bootstrap", scope, str(path))
        if result.returncode or invoke("print", target).returncode:
            raise RuntimeError("launchctl bootstrap: " + result.stderr.strip())
    except Exception:
        if previous is None:
            path.unlink(missing_ok=True)
        else:
            atomic(path, previous)
            if known:
                invoke("bootstrap", scope, str(path))
        raise
    return {
        "installed": True,
        "loaded": True,
        "calendar": data["StartCalendarInterval"],
        "timezone": settings["timezone"],
        "plist": str(path),
    }
