"""Regression checks for MySQL snapshot date resolution."""

from datetime import date

from app.services.faculty_repo import MySQLFacultyRepository


class _Cursor:
    def __init__(self):
        self.query = None
        self.params = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params=None):
        self.query = query
        self.params = params

    def fetchone(self):
        return {"d": date(2026, 12, 7)}


class _Connection:
    def __init__(self):
        self.cur = _Cursor()

    def cursor(self):
        return self.cur

    def close(self):
        pass


def test_resolve_snapshot_date_uses_native_date_for_latest_and_explicit_snapshot():
    repo = MySQLFacultyRepository(None)
    for requested in (None, "2026-12-07"):
        conn = _Connection()
        repo._connect = lambda conn=conn: conn

        assert repo.resolve_snapshot_date(requested) == "2026-12-07"
        assert "SELECT snapshot_date AS d" in conn.cur.query
        assert "DATE_FORMAT" not in conn.cur.query
        assert conn.cur.params == ((requested,) if requested else None)
