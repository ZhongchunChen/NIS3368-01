"""In-process vector synchronization coordinator shared with TwoStageMatchService."""

from __future__ import annotations

from datetime import datetime
import threading
import os
from zoneinfo import ZoneInfo

from app.services.faculty_repo import FacultyReadRepository
from app.services.llm_client import LLMClient
from app.services.vector_store import VectorStore
from worker.sync_vectors import SyncSummary, sync_snapshot_vectors


class VectorSyncService:
    """Runs serialized, idempotent vector syncs against the live VectorStore instance.

    Sharing the same in-process ChromaVectorStore prevents SQLite lock contention and
    ensures newly embedded faculty vectors are immediately visible to /internal/v1/match.
    """

    def __init__(
        self,
        *,
        repo: FacultyReadRepository,
        llm_client: LLMClient,
        vector_store: VectorStore,
        batch_size: int = 64,
        timezone: str = "Asia/Shanghai",
        settings=None,
    ) -> None:
        self._settings = settings
        self._repo = repo
        self._llm = llm_client
        self._store = vector_store
        self._batch_size = batch_size
        self._tz = ZoneInfo(timezone)
        self._lock = threading.Lock()
        self._last_summary: SyncSummary | None = None
        self._last_synced_at: str | None = None
        self._last_error: str | None = None

    def sync_once(self, snapshot_date: str | None = None) -> SyncSummary:
        with self._lock:
            try:
                subjects = {x.strip().lower() for x in os.getenv("V2_DISCIPLINES", "cs").split(",")}
                options = dict(repo=self._repo, llm_client=self._llm, vector_store=self._store,
                               batch_size=self._batch_size, settings=self._settings)
                summaries = []
                for subject in (["cs"] if snapshot_date else sorted(subjects)):
                    if subject == "microelectronics" and os.getenv("MICRO_VECTOR_SYNC_ENABLED", "false").lower() != "true":
                        continue
                    if subject == "bio" and os.getenv("BIO_VECTOR_SYNC_ENABLED", "false").lower() != "true":
                        continue
                    if subject not in ("cs", "math", "microelectronics", "bio"):
                        raise ValueError("unsupported vector sync discipline")
                    try:
                        summaries.append(sync_snapshot_vectors(snapshot_date, math=subject == "math",
                                                               micro=subject == "microelectronics",
                                                               bio=subject == "bio", **options))
                    except LookupError:
                        if len(subjects) == 1 or snapshot_date:
                            raise
                if not summaries:
                    if subjects <= {"microelectronics", "bio"} and not snapshot_date:
                        summaries.append(SyncSummary("disabled", 0, 0, 0))
                    else:
                        raise LookupError("no available snapshot")
                summary = summaries[0]
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                raise
            self._last_summary = summary
            self._last_synced_at = datetime.now(self._tz).isoformat(timespec="seconds")
            self._last_error = None
            return summary

    def status(self) -> dict:
        summary = self._last_summary
        return {
            "last_synced_at": self._last_synced_at,
            "last_snapshot_date": summary.snapshot_date if summary else None,
            "last_total_faculty": summary.total_faculty if summary else 0,
            "last_upserted": summary.upserted if summary else 0,
            "last_skipped": summary.skipped_unchanged if summary else 0,
            "last_deleted": summary.deleted if summary else 0,
            "last_error": self._last_error,
        }
