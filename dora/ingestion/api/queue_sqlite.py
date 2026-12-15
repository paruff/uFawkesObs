"""SQLite-backed event_queue operations (aiosqlite).

The only backend for the ``dora`` profile — self-contained, zero external
dependencies. Runs as a single shared connection since the worker loop
executes in-process inside dora-api (see main.py's lifespan), so there is
no multi-writer contention to guard against with row locking. Coroutines
still interleave on that connection, so ``_connect`` serializes them.
"""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import aiosqlite

from .idempotency import payload_hash as _payload_hash

_SCHEMA = """
CREATE TABLE IF NOT EXISTS event_queue (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type      TEXT    NOT NULL,
    source          TEXT    NOT NULL,
    payload         TEXT    NOT NULL,
    payload_hash    TEXT,
    status          TEXT    NOT NULL DEFAULT 'pending',
    attempts        INTEGER NOT NULL DEFAULT 0,
    received_at     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    processed_at    TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_event_queue_status_received
    ON event_queue (status, received_at);

CREATE TABLE IF NOT EXISTS raw_events (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    event_queue_id      INTEGER REFERENCES event_queue(id),
    event_type          TEXT    NOT NULL,
    source              TEXT    NOT NULL,
    outcome             TEXT    NOT NULL,
    duration_seconds    INTEGER,
    metadata            TEXT,
    recorded_at         TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ingested_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

# ── Connection ───────────────────────────────────────────────────────────────

_pool: aiosqlite.Connection | None = None
# The API handlers and the worker share one connection; a commit from one
# while the other holds an open statement raises OperationalError (AF-23).
_lock = asyncio.Lock()


def _sqlite_path(dsn: str) -> str:
    """Translate a sqlite:// DSN into a path aiosqlite understands.

    sqlite://:memory:      -> :memory:
    sqlite:///relative.db  -> relative.db
    sqlite:////absolute.db -> /absolute.db
    """
    if dsn in ("sqlite://:memory:", ":memory:"):
        return ":memory:"
    if dsn.startswith("sqlite:////"):
        return dsn[len("sqlite:///") :]
    if dsn.startswith("sqlite:///"):
        return dsn[len("sqlite:///") :]
    if dsn.startswith("sqlite://"):
        return dsn[len("sqlite://") :]
    return dsn


async def get_pool(
    dsn: str | None = None, min_size: int = 2, max_size: int = 10
) -> aiosqlite.Connection:
    """Get or create the shared aiosqlite connection.

    If ``dsn`` is ``None``, uses the ``DATABASE_URL`` environment variable.
    ``min_size``/``max_size`` are accepted for call-site parity with
    connection-pooled backends but unused — SQLite here is single-connection.
    """
    global _pool
    if _pool is None:
        if dsn is None:
            dsn = os.environ["DATABASE_URL"]
        _pool = await aiosqlite.connect(_sqlite_path(dsn))
        await _pool.executescript(_SCHEMA)
        await _pool.commit()
        await _ensure_payload_hash_column(_pool)
        # The worker runs in-process, so a row left 'processing' belongs to a
        # worker that died before recording the event (AF-11); the replay is
        # safe because record_processed_event skips an already-recorded id.
        await _pool.execute(
            "UPDATE event_queue SET status = 'pending' WHERE status = 'processing'"
        )
        await _pool.commit()
    return _pool


async def _ensure_payload_hash_column(conn: aiosqlite.Connection) -> None:
    """Add payload_hash to event_queue if this database predates it, and
    ensure its unique index exists either way.

    ``CREATE TABLE IF NOT EXISTS`` in _SCHEMA only applies to brand-new
    databases — an existing event_queue table (e.g. one already running the
    dora profile before this fix) never gets the column added just by
    changing the schema string. The index can't live in _SCHEMA's
    executescript either: on a legacy database that script would try to
    index a column that doesn't exist yet, failing before this function
    ever runs. So both column and index are created here, unconditionally
    safe to re-run (IF NOT EXISTS / column-presence check) on every
    connect. Existing rows get payload_hash = NULL, which the partial
    unique index excludes, so nothing conflicts.
    """
    cursor = await conn.execute("PRAGMA table_info(event_queue)")
    columns = {row[1] for row in await cursor.fetchall()}
    if "payload_hash" not in columns:
        await conn.execute("ALTER TABLE event_queue ADD COLUMN payload_hash TEXT")
    await conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_event_queue_payload_hash "
        "ON event_queue (payload_hash) WHERE payload_hash IS NOT NULL"
    )
    await conn.commit()


async def close_pool():
    """Close the shared connection."""
    global _pool
    if _pool is not None:
        await _pool.close()
    _pool = None


@asynccontextmanager
async def _connect():
    """Yield the shared connection, committing on a clean exit."""
    async with _lock:
        conn = await get_pool()
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise


# ── Queue operations ────────────────────────────────────────────────────────


async def _enqueue_one(conn: aiosqlite.Connection, payload: dict) -> int:
    """Insert one payload against an already-open connection, deduping on
    payload_hash; returns the row id (the existing one on a duplicate).

    Idempotent: a payload identical to one already enqueued returns the
    existing row's id instead of inserting a duplicate (production-audit
    finding — a client retry must not double-count DORA metrics).
    """
    event_type: str = payload.get("event_type", "unknown")
    source: str = payload.get("repo", "unknown")
    p_hash = _payload_hash(payload)
    cursor = await conn.execute(
        "INSERT INTO event_queue (event_type, source, payload, payload_hash) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(payload_hash) WHERE payload_hash IS NOT NULL DO NOTHING",
        (event_type, source, json.dumps(payload), p_hash),
    )
    if cursor.rowcount == 0:
        row = await (
            await conn.execute(
                "SELECT id FROM event_queue WHERE payload_hash = ?", (p_hash,)
            )
        ).fetchone()
        return row[0]
    return cursor.lastrowid


async def enqueue_event(payload: dict) -> int:
    """Insert an event into the event_queue and return its id."""
    async with _connect() as conn:
        return await _enqueue_one(conn, payload)


async def enqueue_events(payloads: list[dict]) -> list[int]:
    """Insert multiple events in one transaction, each deduped the same way
    enqueue_event dedupes (shared _enqueue_one). All-or-nothing: the single
    _connect() block commits once, so a failure rolls the whole batch back."""
    ids: list[int] = []
    async with _connect() as conn:
        for payload in payloads:
            ids.append(await _enqueue_one(conn, payload))
    return ids


async def get_queue_depth() -> int:
    """Return the number of pending (not yet processed) events."""
    async with _connect() as conn:
        row = await (
            await conn.execute(
                "SELECT COUNT(*) FROM event_queue WHERE status = 'pending'"
            )
        ).fetchone()
        return row[0]


# ── Worker operations ───────────────────────────────────────────────────────


async def dequeue_next() -> dict | None:
    """Claim the next pending event.

    No SKIP LOCKED needed: the worker loop runs in-process inside dora-api
    against this single shared connection, so there is only ever one reader.
    """
    async with _connect() as conn:
        row = await (
            await conn.execute(
                """
                UPDATE event_queue
                SET status = 'processing'
                WHERE id = (
                    SELECT id
                    FROM event_queue
                    WHERE status = 'pending'
                    ORDER BY received_at
                    LIMIT 1
                )
                RETURNING id, payload, event_type, source, attempts
                """
            )
        ).fetchone()
        if row is None:
            return None
        return {
            "id": row[0],
            "payload": json.loads(row[1]),
            "event_type": row[2],
            "source": row[3],
            "attempts": row[4],
        }


async def record_processed_event(
    event_queue_id: int,
    event_type: str,
    source: str,
    outcome: str,
    payload: dict,
    duration_seconds: int | None = None,
):
    """Write the processed raw event and mark the queue row done — in ONE
    transaction.

    These used to be two separate commits (write_raw_event, then mark_done).
    A restart between them reset the row to 'pending' (see get_pool) and the
    event was replayed into a second raw_events row, double-counting the
    deployment in Deployment Frequency, Lead Time and CFR. The INSERT also
    skips an event_queue_id that is already recorded, so even a replay left
    over from a crash before this fix cannot duplicate a row.
    """
    happened_at = _event_time(payload)
    async with _connect() as conn:
        await conn.execute(
            """
            INSERT INTO raw_events
                (event_queue_id, event_type, source, outcome,
                 duration_seconds, metadata, recorded_at)
            SELECT ?, ?, ?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP)
            WHERE NOT EXISTS (
                SELECT 1 FROM raw_events WHERE event_queue_id = ?
            )
            """,
            (
                event_queue_id,
                event_type,
                source,
                outcome,
                duration_seconds,
                json.dumps(payload),
                happened_at,
                event_queue_id,
            ),
        )
        await conn.execute(
            "UPDATE event_queue "
            "SET status = 'done', processed_at = CURRENT_TIMESTAMP "
            "WHERE id = ?",
            (event_queue_id,),
        )


async def mark_failed(event_id: int, max_attempts: int = 3):
    """Increment attempts and mark as 'error' if max_attempts reached.

    If the event still has attempts remaining, it is set back to 'pending'
    so another worker can retry it.
    """
    async with _connect() as conn:
        await conn.execute(
            """
            UPDATE event_queue
            SET attempts = attempts + 1,
                status = CASE
                    WHEN attempts + 1 >= ? THEN 'error'
                    ELSE 'pending'
                END,
                processed_at = CASE
                    WHEN attempts + 1 >= ? THEN CURRENT_TIMESTAMP
                    ELSE processed_at
                END
            WHERE id = ?
            """,
            (max_attempts, max_attempts, event_id),
        )


def _event_time(payload: dict) -> str | None:
    """The event's own timestamp as naive UTC, or None when it has none."""
    for key in ("deployed_at", "occurred_at", "triggered_at"):
        value = payload.get(key)
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError:
                continue
            if parsed.tzinfo is not None:
                parsed = parsed.astimezone(UTC).replace(tzinfo=None)
            return parsed.isoformat(" ")
    return None
