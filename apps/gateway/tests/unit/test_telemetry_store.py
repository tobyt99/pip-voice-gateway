import asyncio
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from pip_gateway.telemetry import events as ev
from pip_gateway.telemetry import retention, schema
from pip_gateway.telemetry.store import Telemetry, configuration_id


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "telemetry.sqlite")


def query(db_path, sql, *args):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


async def test_a_turn_is_written_with_derived_metrics(db_path):
    t = Telemetry(db_path)
    await t.start()
    cfg = t.register_configuration({"stt_model": "base"})
    t.emit(ev.SESSION_STARTED, session_id="s1", configuration_id=cfg)
    t.emit(ev.STT_STARTED, session_id="s1", turn_id="t1", at_ns=1_000_000_000)
    t.emit(ev.STT_COMPLETED, session_id="s1", turn_id="t1", at_ns=1_500_000_000, audio_us=2_000_000)
    t.emit(ev.TURN_CLOSED, session_id="s1", turn_id="t1", configuration_id=cfg, outcome="completed")
    t.emit(ev.SESSION_ENDED, session_id="s1", outcome="ended")
    await t.stop()

    (turn,) = query(db_path, "SELECT * FROM turns")
    assert turn["stt_us"] == 500_000 and turn["stt_rtf"] == 0.25
    assert turn["outcome"] == "completed" and turn["configuration_id"] == cfg
    assert json.loads(turn["metric_status"])["nod_total_us"] == "absent"
    (session,) = query(db_path, "SELECT * FROM sessions")
    assert session["outcome"] == "ended" and session["ended_at"]
    assert query(db_path, "SELECT id FROM configurations")[0]["id"] == cfg


async def test_content_is_never_stored(db_path):
    t = Telemetry(db_path)
    await t.start()
    t.emit(ev.STT_COMPLETED, session_id="s1", turn_id="t1", text="call my bank", char_count=12)
    await t.stop()
    (row,) = query(db_path, "SELECT attributes FROM events")
    attrs = json.loads(row["attributes"])
    assert "text" not in attrs and attrs["char_count"] == 12 and attrs["redacted_keys"] == ["text"]
    assert b"call my bank" not in open(db_path, "rb").read()


async def test_a_full_queue_drops_instead_of_blocking(db_path):
    t = Telemetry(db_path, max_queue=10)
    # Not started: nothing drains the queue.
    for _ in range(9):
        t.emit(ev.SYSTEM_SAMPLED)
    assert t.dropped == 1  # low priority refused at 80% full
    for _ in range(5):
        t.emit(ev.STT_STARTED)
    assert t.dropped == 4
    await t.start()
    await t.stop()
    assert query(db_path, "SELECT attributes FROM events WHERE event_type = ?", ev.TELEMETRY_DROPPED)


async def test_unavailable_database_degrades_without_raising(tmp_path):
    t = Telemetry(str(tmp_path / "missing-dir" / "x.sqlite"))
    await t.start()
    t.emit(ev.STT_STARTED, session_id="s1")
    await asyncio.wait_for(t.stop(), timeout=2)
    assert t.degraded


def test_configuration_id_is_stable_regardless_of_key_order():
    assert configuration_id({"a": 1, "b": [1, 2]}) == configuration_id({"b": [1, 2], "a": 1})
    assert configuration_id({"a": 1}) != configuration_id({"a": 2})


def test_migrations_are_idempotent(db_path):
    conn = schema.connect(db_path)
    assert schema.migrate(conn) == len(schema.MIGRATIONS)
    assert schema.migrate(conn) == len(schema.MIGRATIONS)
    conn.close()


async def test_retention_prunes_old_rows_and_supports_reset(db_path):
    t = Telemetry(db_path)
    await t.start()
    t.emit(ev.SESSION_STARTED, session_id="s1")
    t.emit(ev.TURN_CLOSED, session_id="s1", turn_id="t1", outcome="completed")
    await t.stop()

    conn = schema.connect(db_path)
    assert retention.prune(conn, days=90)["events"] == 0
    future = datetime.now(UTC) + timedelta(days=91)
    deleted = retention.prune(conn, days=90, now=future)
    assert deleted["events"] == 2 and deleted["sessions"] == 1
    assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    retention.reset(conn)
    conn.close()


async def test_delete_session_removes_only_that_session(db_path):
    t = Telemetry(db_path)
    await t.start()
    for sid in ("s1", "s2"):
        t.emit(ev.SESSION_STARTED, session_id=sid)
        t.emit(ev.TURN_CLOSED, session_id=sid, turn_id=f"t-{sid}", outcome="completed")
    await t.stop()
    conn = schema.connect(db_path)
    retention.delete_session(conn, "s1")
    conn.close()
    assert [r["id"] for r in query(db_path, "SELECT id FROM sessions")] == ["s2"]
    assert [r["id"] for r in query(db_path, "SELECT id FROM turns")] == ["t-s2"]
