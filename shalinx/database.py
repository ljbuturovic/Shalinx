"""Local recognition history in the user's XDG data directory."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3

from .provider import Song


def database_path() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "shalinx" / "history.sqlite3"


class HistoryStore:
    def __init__(self, path: Path | None = None):
        self.path = path or database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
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

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def add(self, song: Song) -> None:
        with self._connect() as connection:
            connection.execute("""
                INSERT INTO recognitions
                    (recognized_at, title, artist, album, release_date, song_link, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                datetime.now(timezone.utc).isoformat(timespec="seconds"), song.title,
                song.artist, song.album, song.release_date, song.song_link,
                json.dumps(song.metadata, ensure_ascii=False),
            ))

    def recent(self) -> list[sqlite3.Row]:
        with self._connect() as connection:
            return connection.execute(
                "SELECT * FROM recognitions ORDER BY recognized_at DESC, id DESC"
            ).fetchall()

    def delete(self, recognition_id: int) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM recognitions WHERE id = ?", (recognition_id,))
