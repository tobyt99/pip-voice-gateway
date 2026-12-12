"""SQLite schema and versioned migrations (ADR-004).

Units: durations are integer microseconds (`*_us`), wall-clock times are UTC
ISO 8601 strings, `monotonic_ns` is `time.monotonic_ns()` on the gateway.
No transcript, reply text or audio is ever stored (ADR-004, spec 12).
"""

import sqlite3

MIGRATIONS: list[str] = [
    # 1: Phase 1 tables.
    """
    CREATE TABLE configurations (
        id TEXT PRIMARY KEY,               -- 'sha256:<hex>' of the canonical snapshot
        created_at TEXT NOT NULL,
        snapshot TEXT NOT NULL             -- canonical JSON
    );

    CREATE TABLE sessions (
        id TEXT PRIMARY KEY,
        started_at TEXT NOT NULL,
        ended_at TEXT,
        configuration_id TEXT,             -- configurations.id; not enforced so a turn is never lost
        outcome TEXT,
        attributes TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX sessions_started_at ON sessions(started_at);

    CREATE TABLE events (
        id TEXT PRIMARY KEY,
        event_type TEXT NOT NULL,
        occurred_at TEXT NOT NULL,
        monotonic_ns INTEGER NOT NULL,
        session_id TEXT,
        turn_id TEXT,
        request_id TEXT,
        configuration_id TEXT,
        attributes TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX events_occurred_at ON events(occurred_at);
    CREATE INDEX events_session ON events(session_id);
    CREATE INDEX events_turn ON events(turn_id);
    CREATE INDEX events_type ON events(event_type);

    CREATE TABLE turns (
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        configuration_id TEXT,
        request_id TEXT,
        started_at TEXT NOT NULL,
        closed_at TEXT NOT NULL,
        outcome TEXT NOT NULL,             -- completed | blocked | failed | empty | abandoned | deferred
                                           -- | follow_up | interrupted | superseded
        nod_turn_id TEXT,
        nod_message_id TEXT,
        streamed INTEGER,
        delta_count INTEGER,
        tool_steps INTEGER,
        speech_us INTEGER,
        endpointing_us INTEGER,
        stt_us INTEGER,
        stt_rtf REAL,
        nod_submit_us INTEGER,
        nod_queue_us INTEGER,
        nod_ttft_us INTEGER,
        nod_total_us INTEGER,
        tts_ttfa_us INTEGER,
        e2e_us INTEGER,
        metric_status TEXT NOT NULL DEFAULT '{}',   -- metric -> measured | absent | not_streamed
        measurement TEXT NOT NULL DEFAULT '{}'      -- metric -> method
    );
    CREATE INDEX turns_session ON turns(session_id);
    CREATE INDEX turns_started_at ON turns(started_at);
    CREATE INDEX turns_configuration ON turns(configuration_id);

    CREATE TABLE errors (
        id TEXT PRIMARY KEY,
        occurred_at TEXT NOT NULL,
        session_id TEXT,
        turn_id TEXT,
        component TEXT NOT NULL,
        error_type TEXT NOT NULL,
        detail TEXT,
        retryable INTEGER
    );
    CREATE INDEX errors_occurred_at ON errors(occurred_at);
    CREATE INDEX errors_type ON errors(error_type);

    CREATE TABLE system_samples (
        id TEXT PRIMARY KEY,
        occurred_at TEXT NOT NULL,
        session_id TEXT,
        attributes TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX system_samples_occurred_at ON system_samples(occurred_at);
    """,
    # 2: Phase 2, interruption timing.
    """
    ALTER TABLE turns ADD COLUMN interruption_us INTEGER;
    """,
]


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.row_factory = sqlite3.Row
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return row[0] or 0


def migrate(conn: sqlite3.Connection) -> int:
    current = schema_version(conn)
    for version, sql in enumerate(MIGRATIONS, start=1):
        if version <= current:
            continue
        conn.execute("BEGIN")
        try:
            _run_script(conn, sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
                (version,),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return schema_version(conn)


def _run_script(conn: sqlite3.Connection, sql: str) -> None:
    # executescript() commits implicitly, which would break the migration
    # transaction, so run statements one by one.
    for statement in _statements(sql):
        conn.execute(statement)


def _statements(sql: str) -> list[str]:
    lines = [line.split("--", 1)[0] for line in sql.splitlines()]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]
