"""What every store shares: record ids, the "not found" error, SQLite connections."""

from __future__ import annotations

import sqlite3
import time
import uuid
from pathlib import Path

MAIN_DATABASE = "manager.sqlite3"  # every table but the pictures'
CONNECT_TIMEOUT_SECONDS = 30  # a writer (the background analysis) may hold the database a moment


class RecordNotFoundError(LookupError):
    """No record with that id (video, analysis, session, snapshot, document...)."""


def new_id() -> str:
    """Sortable by time, unique: ``20261121-234512-c91c``."""
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]


def connect(database_path: Path) -> sqlite3.Connection:
    """A connection to the database (used in ``with``: committed at the end of the block)."""
    return sqlite3.connect(database_path, timeout=CONNECT_TIMEOUT_SECONDS)


class SqliteStore:
    """A store kept in tables of a SQLite database; ``SCHEMA``: its CREATE statements (run once)."""

    SCHEMA: tuple[str, ...] = ()

    def __init__(self, database_path: Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            for statement in self.SCHEMA:
                connection.execute(statement)

    def _connect(self) -> sqlite3.Connection:
        return connect(self.database_path)
