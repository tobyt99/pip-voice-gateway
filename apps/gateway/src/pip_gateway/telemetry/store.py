"""Telemetry collector: never blocks the audio pipeline (spec 10, 14).

`emit()` is synchronous and only enqueues. A background task writes batches
to SQLite in a worker thread. When the queue fills, low-priority samples are
refused first, then anything else; drops are counted and recorded.
"""

import asyncio
import hashlib
import json
import logging
import sqlite3
import time
from datetime import UTC, datetime

from pip_gateway.ids import new_id
from pip_gateway.telemetry import events as ev
from pip_gateway.telemetry import metrics, schema

log = logging.getLogger(__name__)

LOW_PRIORITY_FILL = 0.8


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def configuration_id(snapshot: dict) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


class Telemetry:
    def __init__(self, db_path: str, *, max_queue: int = 10_000, batch_size: int = 200) -> None:
        self.db_path = db_path
        self.max_queue = max_queue
        self.batch_size = batch_size
        self.dropped = 0
        self._unreported_drops = 0
        self._queue: asyncio.Queue[ev.Event | None] = asyncio.Queue(maxsize=max_queue)
        self._conn: sqlite3.Connection | None = None
        self._writer: asyncio.Task | None = None
        self._degraded = False
        # Events per open turn, so the turns row can be derived without a query.
        self._open_turns: dict[str, list[ev.Event]] = {}

    async def start(self) -> None:
        try:
            self._conn = await asyncio.to_thread(self._open)
        except Exception:
            # Spec 14: keep the voice session going with degraded telemetry.
            log.exception("telemetry database unavailable; continuing without it")
            self._degraded = True
        self._writer = asyncio.create_task(self._run(), name="telemetry-writer")

    def _open(self) -> sqlite3.Connection:
        conn = schema.connect(self.db_path)
        schema.migrate(conn)
        return conn

    async def stop(self) -> None:
        if self._writer is None:
            return
        await self._queue.put(None)
        await self._writer
        self._writer = None
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    @property
    def degraded(self) -> bool:
        return self._degraded

    def register_configuration(self, snapshot: dict) -> str:
        config_id = configuration_id(snapshot)
        self.emit(ev.CONFIGURATION_REGISTERED, configuration_id=config_id, snapshot=snapshot)
        return config_id

    def emit(
        self,
        event_type: str,
        *,
        session_id: str | None = None,
        turn_id: str | None = None,
        request_id: str | None = None,
        configuration_id: str | None = None,
        at_ns: int | None = None,
        **attributes,
    ) -> None:
        redacted = sorted(k for k in attributes if k in ev.CONTENT_KEYS)
        for key in redacted:
            del attributes[key]
        if redacted:
            attributes["redacted_keys"] = redacted
        event = ev.Event(
            event_id=new_id(),
            event_type=event_type,
            occurred_at=utc_now(),
            monotonic_ns=at_ns if at_ns is not None else time.monotonic_ns(),
            session_id=session_id,
            turn_id=turn_id,
            request_id=request_id,
            configuration_id=configuration_id,
            attributes=attributes,
        )
        if event_type in ev.LOW_PRIORITY and self._queue.qsize() >= self.max_queue * LOW_PRIORITY_FILL:
            self._drop()
            return
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self._drop()

    def _drop(self) -> None:
        self.dropped += 1
        self._unreported_drops += 1

    async def _run(self) -> None:
        stopping = False
        while not stopping:
            item = await self._queue.get()
            batch: list[ev.Event] = []
            if item is None:
                stopping = True
            else:
                batch.append(item)
            while len(batch) < self.batch_size and not self._queue.empty():
                nxt = self._queue.get_nowait()
                if nxt is None:
                    stopping = True
                    break
                batch.append(nxt)
            if self._unreported_drops:
                batch.append(ev.Event(new_id(), ev.TELEMETRY_DROPPED, utc_now(), time.monotonic_ns(),
                                      attributes={"count": self._unreported_drops}))
                self._unreported_drops = 0
            if batch and self._conn is not None:
                try:
                    await asyncio.to_thread(self._write_batch, batch)
                except Exception:
                    log.exception("telemetry write failed; %d events lost", len(batch))
                    self.dropped += len(batch)

    # Runs in a worker thread.
    def _write_batch(self, batch: list[ev.Event]) -> None:
        conn = self._conn
        assert conn is not None
        closed_turns: list[ev.Event] = []
        conn.execute("BEGIN")
        try:
            for e in batch:
                self._write_event(conn, e)
                if e.turn_id:
                    self._open_turns.setdefault(e.turn_id, []).append(e)
                if e.event_type == ev.TURN_CLOSED and e.turn_id:
                    closed_turns.append(e)
            for closing in closed_turns:
                self._write_turn(conn, closing, self._open_turns.pop(closing.turn_id, []))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def _write_event(self, conn: sqlite3.Connection, e: ev.Event) -> None:
        attrs = json.dumps(e.attributes, default=str)
        if e.event_type == ev.CONFIGURATION_REGISTERED:
            snapshot = e.attributes.get("snapshot", {})
            conn.execute(
                "INSERT OR IGNORE INTO configurations (id, created_at, snapshot) VALUES (?, ?, ?)",
                (e.configuration_id, e.occurred_at, json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)),
            )
            return
        if e.event_type == ev.SYSTEM_SAMPLED:
            conn.execute(
                "INSERT INTO system_samples (id, occurred_at, session_id, attributes) VALUES (?, ?, ?, ?)",
                (e.event_id, e.occurred_at, e.session_id, attrs),
            )
            return
        conn.execute(
            "INSERT INTO events (id, event_type, occurred_at, monotonic_ns, session_id, turn_id, request_id,"
            " configuration_id, attributes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (e.event_id, e.event_type, e.occurred_at, e.monotonic_ns, e.session_id, e.turn_id, e.request_id,
             e.configuration_id, attrs),
        )
        if e.event_type == ev.SESSION_STARTED and e.session_id:
            conn.execute(
                "INSERT OR IGNORE INTO sessions (id, started_at, configuration_id, attributes) VALUES (?, ?, ?, ?)",
                (e.session_id, e.occurred_at, e.configuration_id, attrs),
            )
        elif e.event_type == ev.SESSION_ENDED and e.session_id:
            conn.execute(
                "UPDATE sessions SET ended_at = ?, outcome = ? WHERE id = ?",
                (e.occurred_at, e.attributes.get("outcome", "ended"), e.session_id),
            )
        elif e.event_type == ev.ERROR_OCCURRED:
            conn.execute(
                "INSERT INTO errors (id, occurred_at, session_id, turn_id, component, error_type, detail, retryable)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (e.event_id, e.occurred_at, e.session_id, e.turn_id, e.attributes.get("component", "unknown"),
                 e.attributes.get("error_type", "unknown"), e.attributes.get("detail"),
                 _bool_or_none(e.attributes.get("retryable"))),
            )

    def _write_turn(self, conn: sqlite3.Connection, closing: ev.Event, turn_events: list[ev.Event]) -> None:
        m = metrics.derive(turn_events)
        started = min(turn_events, key=lambda e: e.monotonic_ns) if turn_events else closing
        request_id = next((e.request_id for e in turn_events if e.request_id), None)
        v = m.values
        # A turn must never be lost because its session row is missing.
        conn.execute(
            "INSERT OR IGNORE INTO sessions (id, started_at, configuration_id) VALUES (?, ?, ?)",
            (closing.session_id, started.occurred_at, closing.configuration_id),
        )
        conn.execute(
            "INSERT OR REPLACE INTO turns (id, session_id, configuration_id, request_id, started_at, closed_at,"
            " outcome, nod_turn_id, nod_message_id, streamed, delta_count, tool_steps, speech_us, endpointing_us,"
            " stt_us, stt_rtf, nod_submit_us, nod_queue_us, nod_ttft_us, nod_total_us, tts_ttfa_us, e2e_us,"
            " interruption_us, metric_status, measurement)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (closing.turn_id, closing.session_id, closing.configuration_id, request_id, started.occurred_at,
             closing.occurred_at, m.outcome, m.nod_turn_id, m.nod_message_id, _bool_or_none(m.streamed),
             m.delta_count, m.tool_steps, v["speech_us"], v["endpointing_us"], v["stt_us"], v["stt_rtf"],
             v["nod_submit_us"], v["nod_queue_us"], v["nod_ttft_us"], v["nod_total_us"], v["tts_ttfa_us"],
             v["e2e_us"], v["interruption_us"], json.dumps(m.status), json.dumps(metrics.METHODS)),
        )


def _bool_or_none(value) -> int | None:
    return None if value is None else int(bool(value))
