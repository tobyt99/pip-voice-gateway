"""Retention and deletion controls (spec 12, ADR-004: 90 days)."""

import sqlite3
from datetime import UTC, datetime, timedelta

DEFAULT_RETENTION_DAYS = 90

_TIMESTAMPED = {
    "events": "occurred_at",
    "errors": "occurred_at",
    "system_samples": "occurred_at",
    "turns": "started_at",
    "sessions": "started_at",
}


def _cutoff(days: int, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return (now - timedelta(days=days)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def prune(conn: sqlite3.Connection, days: int = DEFAULT_RETENTION_DAYS, now: datetime | None = None) -> dict[str, int]:
    """Delete records older than `days`. Configurations are kept: they hold no personal data."""
    cutoff = _cutoff(days, now)
    deleted = {}
    conn.execute("BEGIN")
    for table, column in _TIMESTAMPED.items():
        deleted[table] = conn.execute(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,)).rowcount
    conn.execute("COMMIT")
    return deleted


def delete_session(conn: sqlite3.Connection, session_id: str) -> None:
    conn.execute("BEGIN")
    for table in ("events", "errors", "system_samples", "turns", "sessions"):
        column = "id" if table == "sessions" else "session_id"
        conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (session_id,))
    conn.execute("COMMIT")


def reset(conn: sqlite3.Connection) -> None:
    conn.execute("BEGIN")
    for table in ("events", "errors", "system_samples", "turns", "sessions", "configurations"):
        conn.execute(f"DELETE FROM {table}")
    conn.execute("COMMIT")
