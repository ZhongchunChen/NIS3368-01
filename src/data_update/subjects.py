"""Collector adapters and the optional scheduled subset. Manual jobs stay explicit."""

from collections.abc import Mapping

PREFIXES = {"cs": "CS", "math": "MATH", "microelectronics": "MICRO", "bio": "BIO"}
SUBJECTS = tuple(PREFIXES)


def scheduled(env: Mapping[str, str]) -> tuple[str, ...]:
    configured = env.get("FACULTY_SCHEDULE_SUBJECTS", "").strip()
    if not configured:
        return SUBJECTS
    requested = tuple(dict.fromkeys(s.strip().lower() for s in configured.split(",") if s.strip()))
    if not requested or set(requested).difference(SUBJECTS):
        raise ValueError("invalid FACULTY_SCHEDULE_SUBJECTS")
    return requested
