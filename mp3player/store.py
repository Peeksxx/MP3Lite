from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id        TEXT PRIMARY KEY,
    path      TEXT NOT NULL,
    title     TEXT NOT NULL DEFAULT '',
    artist    TEXT NOT NULL DEFAULT '',
    album     TEXT NOT NULL DEFAULT '',
    duration  REAL NOT NULL DEFAULT 0,
    position  REAL NOT NULL DEFAULT 0,
    finished  INTEGER NOT NULL DEFAULT 0,
    played_at REAL,
    twin_of   TEXT
);

CREATE INDEX IF NOT EXISTS tracks_by_path
    ON tracks (path);

CREATE INDEX IF NOT EXISTS tracks_by_twin
    ON tracks (twin_of) WHERE twin_of IS NOT NULL;

CREATE TABLE IF NOT EXISTS bookmarks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id   TEXT NOT NULL,
    position   REAL NOT NULL,
    label      TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS bookmarks_by_track
    ON bookmarks (track_id, position);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


_TRACK = "SELECT id, path, title, artist, album, duration FROM tracks"
_FILE = "SELECT id, path, title, artist, album, duration, twin_of, played_at FROM tracks"


@dataclass(frozen=True, slots=True)
class Bookmark:
    id: int
    track_id: str
    position: float
    label: str
    created_at: float


class Lookup:
    """What the library already knows about a file. Opened a second time by the scan thread,
    which reads one row at a time instead of holding the whole table."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db

    @classmethod
    def open(cls, path: Path) -> Lookup:
        db = sqlite3.connect(path, isolation_level=None, timeout=5.0)
        db.execute("PRAGMA cache_size=-512")
        return cls(db)

    def has(self, track_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM tracks WHERE id = ?", (track_id,)).fetchone() is not None

    def twins(self, plain: str) -> list[tuple]:
        """Every file with this name and size."""
        return self.db.execute(f"{_FILE} WHERE id = ? OR twin_of = ?", (plain, plain)).fetchall()

    def by_path(self, path: str) -> list[tuple]:
        return self.db.execute(
            f"{_FILE} WHERE path = ? ORDER BY played_at IS NULL, played_at DESC", (path,)
        ).fetchall()

    def close(self) -> None:
        self.db.close()


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, timeout=5.0)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA temp_store=MEMORY")
        self.db.execute("PRAGMA cache_size=-512")
        columns = [row["name"] for row in self.db.execute("PRAGMA table_info(tracks)")]
        if columns and "twin_of" not in columns:
            # Written before 3.3.0. Files with the same name and size shared one row then, and
            # its title may be another one's, so let the next scan read them all once more.
            with self.transaction():
                self.db.execute("ALTER TABLE tracks ADD COLUMN twin_of TEXT")
                self.db.execute("UPDATE tracks SET title = ''")
        self.db.executescript(SCHEMA)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self.db.in_transaction:
            yield
            return
        self.db.execute("BEGIN")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def track_rows(self) -> Iterator[tuple]:
        return iter(self.db.execute(_TRACK))

    def save_track(self, track_id: str, path: str, title: str, artist: str, album: str,
                   duration: float, twin_of: str | None = None, was: str | None = None,
                   copy_of: str | None = None) -> None:
        """Save what a scan found (see library.Row). A copy starts with the place and bookmarks of
        the file it was made from."""
        new = self.get_track(track_id) is None
        if new and was is not None:
            self.db.execute("UPDATE tracks SET id = ? WHERE id = ?", (track_id, was))
            self.db.execute("UPDATE bookmarks SET track_id = ? WHERE track_id = ?", (track_id, was))
            self.db.execute(
                "UPDATE meta SET value = ? WHERE (key = 'last_track' OR key LIKE 'last_track|%')"
                " AND value = ?",
                (track_id, was),
            )
        self.upsert_track(track_id, path, title, artist, album, duration)
        self.db.execute("UPDATE tracks SET twin_of = ? WHERE id = ? AND twin_of IS NOT ?", (twin_of, track_id, twin_of))
        self.db.execute("UPDATE tracks SET path = '' WHERE path = ? AND id != ?", (path, track_id))
        if new and copy_of is not None:
            self.db.execute(
                "UPDATE tracks SET (position, finished, played_at) ="
                " (SELECT position, finished, played_at FROM tracks WHERE id = ?)"
                " WHERE id = ? AND EXISTS (SELECT 1 FROM tracks WHERE id = ?)",
                (copy_of, track_id, copy_of),
            )
            self.db.execute(
                "INSERT INTO bookmarks (track_id, position, label, created_at)"
                " SELECT ?, position, label, created_at FROM bookmarks WHERE track_id = ?",
                (track_id, copy_of),
            )

    def save_scan(self, rows: list[tuple]) -> bool:
        if not rows:
            return True
        try:
            with self.transaction():
                for row in rows:
                    try:
                        self.save_track(*row)
                    except UnicodeError:
                        continue
        except sqlite3.Error:
            return False
        return True

    def forget(self, gone: list[str]) -> None:
        """Drop files that are no longer there. Any that hold a place or bookmarks are kept, but
        marked so that they are not listed."""
        if not gone:
            return
        try:
            with self.transaction():
                self.db.executemany(
                    "DELETE FROM tracks WHERE id = ? AND position <= 0 AND finished = 0 AND NOT EXISTS"
                    " (SELECT 1 FROM bookmarks WHERE track_id = tracks.id)",
                    [(track_id,) for track_id in gone],
                )
                self.db.executemany(
                    "UPDATE tracks SET path = '?' || path WHERE id = ? AND substr(path, 1, 1) != '?'",
                    [(track_id,) for track_id in gone],
                )
        except sqlite3.Error:
            pass

    def upsert_track(
        self,
        track_id: str,
        path: str,
        title: str,
        artist: str,
        album: str,
        duration: float,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO tracks (id, path, title, artist, album, duration)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                path = excluded.path,
                title = CASE WHEN excluded.title != '' THEN excluded.title ELSE tracks.title END,
                artist = CASE WHEN excluded.title != '' THEN excluded.artist ELSE tracks.artist END,
                album = CASE WHEN excluded.title != '' THEN excluded.album ELSE tracks.album END,
                duration = CASE WHEN excluded.duration > 0 THEN excluded.duration ELSE tracks.duration END
            """,
            (track_id, path, title, artist, album, duration),
        )

    def get_track(self, track_id: str) -> sqlite3.Row | None:
        cur = self.db.execute("SELECT * FROM tracks WHERE id = ?", (track_id,))
        return cur.fetchone()

    def set_duration(self, track_id: str, duration: float) -> None:
        if duration > 0:
            self.db.execute(
                "UPDATE tracks SET duration = ? WHERE id = ? AND duration <= 0",
                (duration, track_id),
            )

    def save_position(self, track_id: str, position: float, *, finished: bool = False) -> None:
        self.db.execute(
            """
            UPDATE tracks
               SET position = ?, finished = ?, played_at = ?
             WHERE id = ?
            """,
            (max(0.0, position), int(finished), time.time(), track_id),
        )

    def get_position(self, track_id: str) -> float:
        row = self.db.execute(
            "SELECT position FROM tracks WHERE id = ?", (track_id,)
        ).fetchone()
        return float(row["position"]) if row else 0.0

    def progress_map(self) -> dict[str, tuple[float, float, int]]:
        return {
            r["id"]: (float(r["position"]), float(r["duration"]), int(r["finished"]))
            for r in self.db.execute(
                "SELECT id, position, duration, finished FROM tracks"
                " WHERE position > 0 OR finished"
            )
        }

    def add_bookmark(self, track_id: str, position: float, label: str = "") -> int:
        dupe = self.db.execute(
            "SELECT id FROM bookmarks WHERE track_id = ? AND ABS(position - ?) < 1.0",
            (track_id, position),
        ).fetchone()
        if dupe:
            self.db.execute(
                "UPDATE bookmarks SET position = ?1, label = CASE WHEN ?2 != '' THEN ?2 ELSE label END"
                " WHERE id = ?3",
                (position, label, dupe["id"]),
            )
            return int(dupe["id"])
        cur = self.db.execute(
            "INSERT INTO bookmarks (track_id, position, label, created_at) VALUES (?, ?, ?, ?)",
            (track_id, max(0.0, position), label, time.time()),
        )
        return int(cur.lastrowid)

    def bookmarks(self, track_id: str) -> list[Bookmark]:
        rows = self.db.execute(
            "SELECT * FROM bookmarks WHERE track_id = ? ORDER BY position",
            (track_id,),
        )
        return [
            Bookmark(
                id=int(r["id"]),
                track_id=r["track_id"],
                position=float(r["position"]),
                label=r["label"],
                created_at=float(r["created_at"]),
            )
            for r in rows
        ]

    def bookmark_counts(self) -> dict[str, int]:
        return {
            r["track_id"]: int(r["n"])
            for r in self.db.execute(
                "SELECT track_id, COUNT(*) AS n FROM bookmarks GROUP BY track_id"
            )
        }

    def rename_bookmark(self, bookmark_id: int, label: str) -> None:
        self.db.execute(
            "UPDATE bookmarks SET label = ? WHERE id = ?", (label, bookmark_id)
        )

    def delete_bookmark(self, bookmark_id: int) -> None:
        self.db.execute("DELETE FROM bookmarks WHERE id = ?", (bookmark_id,))

    @staticmethod
    def _last_track_key(root) -> str:
        return "last_track" if root is None else f"last_track|{os.path.normcase(str(root))}"

    def last_track(self, root=None) -> str | None:
        """What was opened last in a folder, or anywhere."""
        return self.get_meta(self._last_track_key(root))

    def set_last_track(self, track_id: str, root=None) -> None:
        self.set_meta("last_track", track_id)
        if root is not None:
            self.set_meta(self._last_track_key(root), track_id)

    def set_meta(self, key: str, value) -> None:
        self.db.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )

    def get_meta(self, key: str, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def close(self) -> None:
        try:
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        self.db.close()
