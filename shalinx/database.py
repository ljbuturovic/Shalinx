"""SQLite history, account partitioning, and durable synchronization state."""

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4

from .provider import Song


def database_path() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "shalinx" / "history.sqlite3"


def utc_timestamp(value: str | None = None) -> str:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00")) if value else datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


class HistoryStore:
    def __init__(self, path: Path | None = None):
        self.path = path or database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._migrate()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        return connection

    def _migrate(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS recognitions (
                    id INTEGER PRIMARY KEY,
                    recognized_at TEXT NOT NULL,
                    title TEXT NOT NULL,
                    artist TEXT NOT NULL,
                    album TEXT,
                    release_date TEXT,
                    song_link TEXT,
                    metadata_json TEXT NOT NULL
                )
            """)
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(recognitions)")}
            for column, definition in (
                ("event_uuid", "TEXT"),
                ("user_id", "TEXT"),
                ("uploaded_at", "TEXT"),
            ):
                if column not in columns:
                    connection.execute(f"ALTER TABLE recognitions ADD COLUMN {column} {definition}")
            for row in list(connection.execute("SELECT id, recognized_at FROM recognitions WHERE event_uuid IS NULL")):
                connection.execute(
                    "UPDATE recognitions SET event_uuid = ?, recognized_at = ? WHERE id = ?",
                    (str(uuid4()), utc_timestamp(row["recognized_at"]), row["id"]),
                )
            connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS recognitions_event_uuid ON recognitions(event_uuid)")
            connection.execute("CREATE INDEX IF NOT EXISTS recognitions_owner_time ON recognitions(user_id, recognized_at DESC)")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS local_tombstones (
                    event_uuid TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    deleted_at TEXT NOT NULL,
                    PRIMARY KEY (event_uuid, user_id)
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS history_claim_prompts (
                    user_id TEXT PRIMARY KEY,
                    answered_at TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS session_restore_blocks (
                    project_hash TEXT PRIMARY KEY,
                    blocked_at TEXT NOT NULL
                )
            """)

    @staticmethod
    def _project_hash(project_url: str) -> str:
        return hashlib.sha256(project_url.encode("utf-8")).hexdigest()

    def block_session_restore(self, project_url: str) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute("""
                INSERT OR REPLACE INTO session_restore_blocks(project_hash, blocked_at)
                VALUES (?, ?)
            """, (self._project_hash(project_url), utc_timestamp()))

    def allow_session_restore(self, project_url: str) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "DELETE FROM session_restore_blocks WHERE project_hash = ?",
                (self._project_hash(project_url),),
            )

    def is_session_restore_blocked(self, project_url: str) -> bool:
        with closing(self._connect()) as connection:
            return connection.execute(
                "SELECT 1 FROM session_restore_blocks WHERE project_hash = ?",
                (self._project_hash(project_url),),
            ).fetchone() is not None

    def add(self, song: Song, user_id: str | None = None) -> str:
        event_uuid = str(uuid4())
        with closing(self._connect()) as connection, connection:
            connection.execute("""
                INSERT INTO recognitions
                    (event_uuid, user_id, recognized_at, title, artist, album,
                     release_date, song_link, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                event_uuid, user_id, utc_timestamp(), song.title, song.artist,
                song.album, song.release_date, song.song_link,
                json.dumps(song.metadata, ensure_ascii=False),
            ))
        return event_uuid

    def recent(self, user_id: str | None = None) -> list[sqlite3.Row]:
        where, parameters = ("user_id IS NULL", ()) if user_id is None else ("user_id = ?", (user_id,))
        with closing(self._connect()) as connection:
            return connection.execute(
                f"SELECT * FROM recognitions WHERE {where} ORDER BY recognized_at DESC, id DESC",
                parameters,
            ).fetchall()

    def unowned_count(self) -> int:
        with closing(self._connect()) as connection:
            return connection.execute("SELECT COUNT(*) FROM recognitions WHERE user_id IS NULL").fetchone()[0]

    def claim_unowned(self, user_id: str) -> int:
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                "UPDATE recognitions SET user_id = ? WHERE user_id IS NULL", (user_id,)
            )
            return cursor.rowcount

    def was_claim_prompted(self, user_id: str) -> bool:
        with closing(self._connect()) as connection:
            return connection.execute(
                "SELECT 1 FROM history_claim_prompts WHERE user_id = ?", (user_id,)
            ).fetchone() is not None

    def mark_claim_prompted(self, user_id: str) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT OR IGNORE INTO history_claim_prompts(user_id, answered_at) VALUES (?, ?)",
                (user_id, utc_timestamp()),
            )

    def pending(self, user_id: str) -> list[sqlite3.Row]:
        with closing(self._connect()) as connection:
            return connection.execute(
                "SELECT * FROM recognitions WHERE user_id = ? AND uploaded_at IS NULL ORDER BY id",
                (user_id,),
            ).fetchall()

    def pending_count(self, user_id: str) -> int:
        with closing(self._connect()) as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM recognitions WHERE user_id = ? AND uploaded_at IS NULL",
                (user_id,),
            ).fetchone()[0]

    def mark_uploaded(self, user_id: str, event_uuid: str) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "UPDATE recognitions SET uploaded_at = ? WHERE user_id = ? AND event_uuid = ?",
                (utc_timestamp(), user_id, event_uuid),
            )

    def merge_remote(self, user_id: str, records: list[dict]) -> int:
        inserted = 0
        with closing(self._connect()) as connection, connection:
            for record in records:
                if str(record.get("user_id")) != user_id:
                    raise ValueError("Cloud response contained another account's history.")
                event_uuid = str(UUID(str(record["id"])))
                if connection.execute(
                    "SELECT 1 FROM local_tombstones WHERE event_uuid = ? AND user_id = ?",
                    (event_uuid, user_id),
                ).fetchone():
                    continue
                existing = connection.execute(
                    "SELECT user_id FROM recognitions WHERE event_uuid = ?", (event_uuid,)
                ).fetchone()
                if existing and existing["user_id"] != user_id:
                    raise ValueError("Recognition UUID belongs to another local account.")
                metadata = record.get("metadata")
                if not isinstance(metadata, dict):
                    metadata = {}
                cursor = connection.execute("""
                    INSERT OR IGNORE INTO recognitions
                        (event_uuid, user_id, recognized_at, title, artist, album,
                         release_date, song_link, metadata_json, uploaded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    event_uuid, user_id, utc_timestamp(record["recognized_at"]),
                    record["title"], record["artist"], record.get("album"),
                    record.get("release_date"), record.get("song_link"),
                    json.dumps(metadata, ensure_ascii=False), utc_timestamp(),
                ))
                inserted += cursor.rowcount
        return inserted

    def delete(self, recognition_id: int, user_id: str | None = None) -> None:
        where, parameters = ("user_id IS NULL", ()) if user_id is None else ("user_id = ?", (user_id,))
        with closing(self._connect()) as connection, connection:
            record = connection.execute(
                f"SELECT event_uuid FROM recognitions WHERE id = ? AND {where}",
                (recognition_id, *parameters),
            ).fetchone()
            if record is None:
                return
            if user_id is not None:
                connection.execute("""
                    INSERT OR IGNORE INTO local_tombstones(event_uuid, user_id, deleted_at)
                    VALUES (?, ?, ?)
                """, (record["event_uuid"], user_id, utc_timestamp()))
            connection.execute(
                f"DELETE FROM recognitions WHERE id = ? AND {where}",
                (recognition_id, *parameters),
            )
