"""SQLite database management with WAL, foreign keys, and migration on open."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Optional, Sequence

from handoff import appdirs
from handoff.migrations import apply_migrations


class Database:
    """Manager for SQLite database connections."""

    def __init__(self, path: Optional[str | Path] = None):
        if path is None:
            if appdirs.is_ephemeral():
                self._path = ":memory:"
                self._is_memory = True
            else:
                db_dir = appdirs.ensure_dir(appdirs.data_dir(), mode=0o700)
                self._path = str(db_dir / "handoff.db")
                self._is_memory = False
        elif str(path) == ":memory:":
            self._path = ":memory:"
            self._is_memory = True
        else:
            self._path = str(path)
            self._is_memory = False
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(
            self._path,
            detect_types=sqlite3.PARSE_DECLTYPES,
            timeout=10.0,
        )
        self._conn.row_factory = sqlite3.Row
        self._configure()
        apply_migrations(self._conn)

    @classmethod
    def new_in_memory(cls) -> "Database":
        return cls(":memory:")

    @classmethod
    def get_default(cls) -> "Database":
        return cls()

    def _configure(self) -> None:
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._conn.execute("PRAGMA busy_timeout = 5000;")
        if not self._is_memory:
            try:
                self._conn.execute("PRAGMA journal_mode = WAL;")
            except sqlite3.OperationalError:
                pass

    @property
    def connection(self) -> sqlite3.Connection:
        return self._conn

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> sqlite3.Cursor:
        return self._conn.execute(sql, params or ())

    def executemany(self, sql: str, seq_of_parameters: Sequence[Sequence[Any]]) -> sqlite3.Cursor:
        return self._conn.executemany(sql, seq_of_parameters)

    def executescript(self, script: str) -> sqlite3.Cursor:
        return self._conn.executescript(script)

    def fetchone(self, sql: str, params: Sequence[Any] | None = None) -> Optional[sqlite3.Row]:
        return self._conn.execute(sql, params or ()).fetchone()

    def fetchall(self, sql: str, params: Sequence[Any] | None = None) -> list[sqlite3.Row]:
        return self._conn.execute(sql, params or ()).fetchall()

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def backup(self, dest: str | Path) -> Path:
        """Create a point-in-time backup of the database."""
        dest_path = Path(dest)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_conn = sqlite3.connect(str(dest_path))
        try:
            self._conn.backup(dest_conn)
        finally:
            dest_conn.close()
        return dest_path

    def restore(self, src: str | Path) -> None:
        """Restore database state from a backup file."""
        src_path = Path(src)
        if not src_path.is_file():
            raise FileNotFoundError(f"Backup file not found: {src_path}")
        src_conn = sqlite3.connect(str(src_path))
        try:
            src_conn.backup(self._conn)
        finally:
            src_conn.close()
        apply_migrations(self._conn)

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
