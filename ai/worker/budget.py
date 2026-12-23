"""Daily document limit shared by snapshot synchronization jobs."""
import os
from pathlib import Path
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo


def reserve(cfg, count):
    """Persist before submitting, including ambiguous network failures and retries."""
    if not count:
        return
    limit = int(os.getenv("V2_EMBED_DAILY_DOCUMENTS", "0"))
    day = datetime.now(ZoneInfo(cfg.timezone)).date().isoformat()
    db = sqlite3.connect(Path(cfg.chroma_persist_dir) / "publication_budget.sqlite")
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS usage(day TEXT PRIMARY KEY, docs INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO usage VALUES (?,0)", (day,))
            if not db.execute("UPDATE usage SET docs=docs+? WHERE day=? AND docs+?<=?",
                              (count, day, count, limit)).rowcount:
                raise OverflowError("daily embedding allowance exceeded")
    finally:
        db.close()
