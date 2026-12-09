"""Room storage for TI4 Draft: Neon PostgreSQL when DATABASE_URL is set, SQLite otherwise.

No credentials are logged or committed. PostgreSQL transactions use row locks
to serialize concurrent actions on the same room, matching SQLite BEGIN IMMEDIATE.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from fastapi import HTTPException

DB_PATH = Path(os.environ.get("TI4_DB_PATH", "/data/ti4.sqlite"))
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

if DATABASE_URL and not DATABASE_URL.startswith(("postgresql://", "postgres://")):
    raise ValueError("DATABASE_URL musi zawierać connection string PostgreSQL")

_HISTORY_SCHEMA = """
    CREATE TABLE IF NOT EXISTS room_history (
        library_hash TEXT NOT NULL,
        room_id TEXT NOT NULL REFERENCES rooms(id),
        label TEXT NOT NULL,
        saved_at DOUBLE PRECISION NOT NULL,
        PRIMARY KEY (library_hash, room_id)
    )
"""


class DuplicateRoomError(Exception):
    """Generated room ID already exists."""


def init_db() -> None:
    if DATABASE_URL:
        import psycopg

        with psycopg.connect(DATABASE_URL, connect_timeout=15) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS rooms (
                    id TEXT PRIMARY KEY,
                    created DOUBLE PRECISION NOT NULL,
                    admin_hash TEXT NOT NULL,
                    state TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1
                )
            """)
            db.execute(_HISTORY_SCHEMA)
    else:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(DB_PATH, timeout=15) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("""
                CREATE TABLE IF NOT EXISTS rooms (
                    id TEXT PRIMARY KEY,
                    created REAL NOT NULL,
                    admin_hash TEXT NOT NULL,
                    state TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1
                )
            """)
            db.execute(_HISTORY_SCHEMA)


def insert_room(room_id: str, created: float, admin_hash: str, state_json: str,
                library_hash: str | None = None, label: str = "") -> None:
    if DATABASE_URL:
        import psycopg

        try:
            with psycopg.connect(DATABASE_URL, connect_timeout=15) as db:
                db.execute(
                    "INSERT INTO rooms (id, created, admin_hash, state, version) VALUES (%s,%s,%s,%s,1)",
                    (room_id, created, admin_hash, state_json),
                )
                if library_hash:
                    db.execute(
                        "INSERT INTO room_history (library_hash, room_id, label, saved_at) VALUES (%s,%s,%s,%s)",
                        (library_hash, room_id, label, created),
                    )
        except psycopg.errors.UniqueViolation as exc:
            raise DuplicateRoomError from exc
    else:
        try:
            with sqlite3.connect(DB_PATH, timeout=15) as db:
                db.execute(
                    "INSERT INTO rooms (id, created, admin_hash, state, version) VALUES (?,?,?,?,1)",
                    (room_id, created, admin_hash, state_json),
                )
                if library_hash:
                    db.execute(
                        "INSERT INTO room_history (library_hash, room_id, label, saved_at) VALUES (?,?,?,?)",
                        (library_hash, room_id, label, created),
                    )
        except sqlite3.IntegrityError as exc:
            raise DuplicateRoomError from exc


def read_room(room_id: str) -> tuple[str, int, str] | None:
    if DATABASE_URL:
        import psycopg

        with psycopg.connect(DATABASE_URL, connect_timeout=15) as db:
            return db.execute(
                "SELECT state, version, admin_hash FROM rooms WHERE id = %s", (room_id,)
            ).fetchone()
    else:
        with sqlite3.connect(DB_PATH, timeout=15) as db:
            return db.execute(
                "SELECT state, version, admin_hash FROM rooms WHERE id = ?", (room_id,)
            ).fetchone()



def save_room(library_hash: str, room_id: str, label: str, saved_at: float) -> None:
    """Save a private bookmark, not a copy of the room or its authentication secrets."""
    query = """
        INSERT INTO room_history (library_hash, room_id, label, saved_at)
        VALUES ({p},{p},{p},{p})
        ON CONFLICT (library_hash, room_id) DO UPDATE SET
            label = CASE WHEN excluded.label = '' THEN room_history.label ELSE excluded.label END,
            saved_at = excluded.saved_at
    """
    args = (library_hash, room_id, label, saved_at)
    if DATABASE_URL:
        import psycopg
        with psycopg.connect(DATABASE_URL, connect_timeout=15) as db:
            db.execute(query.format(p="%s"), args)
    else:
        with sqlite3.connect(DB_PATH, timeout=15) as db:
            db.execute(query.format(p="?"), args)


def list_saved_rooms(library_hash: str) -> list[tuple[str, float, str, str, float]]:
    """Only rooms bookmarked by the holder of this browser-library token."""
    query = """
        SELECT r.id, r.created, r.state, h.label, h.saved_at
        FROM room_history h JOIN rooms r ON r.id = h.room_id
        WHERE h.library_hash = {p}
        ORDER BY h.saved_at DESC, r.id
    """
    if DATABASE_URL:
        import psycopg
        with psycopg.connect(DATABASE_URL, connect_timeout=15) as db:
            return db.execute(query.format(p="%s"), (library_hash,)).fetchall()
    with sqlite3.connect(DB_PATH, timeout=15) as db:
        return db.execute(query.format(p="?"), (library_hash,)).fetchall()


@contextmanager
def tx(room_id: str) -> Iterator[tuple[dict[str, Any], str]]:
    if DATABASE_URL:
        import psycopg

        # SELECT FOR UPDATE blocks a second writer until this room's transaction
        # finishes, preventing two players from claiming the same seat.
        with psycopg.connect(DATABASE_URL, connect_timeout=15) as db:
            row = db.execute(
                "SELECT state, version, admin_hash FROM rooms WHERE id = %s FOR UPDATE",
                (room_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(404, "Nie ma takiego pokoju")
            state = json.loads(row[0])
            yield state, row[2]
            db.execute(
                "UPDATE rooms SET state = %s, version = version + 1 WHERE id = %s",
                (json.dumps(state, ensure_ascii=False), room_id),
            )
    else:
        with sqlite3.connect(DB_PATH, timeout=15, isolation_level=None) as db:
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT state, version, admin_hash FROM rooms WHERE id = ?", (room_id,)
                ).fetchone()
                if row is None:
                    raise HTTPException(404, "Nie ma takiego pokoju")
                state = json.loads(row[0])
                yield state, row[2]
                db.execute(
                    "UPDATE rooms SET state = ?, version = version + 1 WHERE id = ?",
                    (json.dumps(state, ensure_ascii=False), room_id),
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
