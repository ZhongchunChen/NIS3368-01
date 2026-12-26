"""Bound model calls and stop scheduling vector queries once their budget expires."""
from dataclasses import replace
from time import monotonic

from fastapi import HTTPException


def remaining_seconds(deadline):
    if deadline is None:
        return 7
    # Reserve time for response serialization and the return trip to Go.
    left = deadline - monotonic() - 0.2
    if left <= 0:
        raise HTTPException(status_code=504, detail="AI request budget exhausted")
    return left


def bounded_settings(request):
    cfg = request.app.state.settings
    seconds = int(remaining_seconds(request.state.ai_deadline))
    if seconds < 1:
        raise HTTPException(status_code=504, detail="insufficient model budget")
    return replace(cfg, llm_timeout_seconds=min(cfg.llm_timeout_seconds, 7, seconds))
