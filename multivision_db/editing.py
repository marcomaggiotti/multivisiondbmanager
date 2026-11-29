"""Editing any stored value directly: one column of one row of a table (raw editing).

The stores keep the app's rules (renaming a video moves its keypoints, a correction updates
the analysis...); this does not: it writes the value as given. So it refuses what would break
the links between tables (the primary key columns) and checks the value fits the column
(numbers for INTEGER / REAL columns; lists and objects stored as JSON text).
"""

from __future__ import annotations

import json

from multivision_db.core import MAIN_DATABASE, RecordNotFoundError, SqliteStore
from multivision_db.frame_record import _decoded
from multivision_db.tables import TABLES

EDITABLE_TABLES = {name for name, (database, _) in TABLES.items() if database == MAIN_DATABASE}


class EditError(ValueError):
    """The edit is refused: unknown table or column, a key column, a value of the wrong kind."""


class RowEditor(SqliteStore):
    def columns(self, table: str) -> list[tuple[str, str, bool]]:
        """(name, declared type, part of the primary key) of each column."""
        if table not in EDITABLE_TABLES:
            raise EditError(f"the table {table!r} cannot be edited here")
        with self._connect() as connection:
            rows = connection.execute(f'PRAGMA table_info("{table}")').fetchall()
        return [(name, (kind or "").upper(), bool(primary)) for _, name, kind, _, _, primary in rows]

    def key_columns(self, table: str) -> list[str]:
        return [name for name, _, primary in self.columns(table) if primary]

    def update(self, table: str, key: dict, column: str, value) -> dict:
        """Set ``column`` of the row whose primary key is ``key``; returns the row as stored."""
        columns = {name: (kind, primary) for name, kind, primary in self.columns(table)}
        if column not in columns:
            raise EditError(f"{table} has no column {column!r}")
        if columns[column][1]:
            raise EditError(f"{table}.{column} identifies the row (it links the tables): it cannot be edited")
        keys = [name for name, (_, primary) in columns.items() if primary]
        if sorted(key) != sorted(keys):
            raise EditError(f"the row is identified by {', '.join(keys)}")
        stored = _coerced(columns[column][0], value, f"{table}.{column}")
        where = " AND ".join(f'"{name}" = ?' for name in keys)
        with self._connect() as connection:
            changed = connection.execute(
                f'UPDATE "{table}" SET "{column}" = ? WHERE {where}', [stored, *(key[name] for name in keys)]
            ).rowcount
            if not changed:
                raise RecordNotFoundError(f"no row of {table} with {key}")
            cursor = connection.execute(f'SELECT * FROM "{table}" WHERE {where}', [key[name] for name in keys])
            names, row = [description[0] for description in cursor.description], cursor.fetchone()
        return {name: _decoded(item) for name, item in zip(names, row, strict=True)}


def _coerced(kind: str, value, where: str):
    if value is None:
        return None
    if "INT" in kind:
        try:
            return int(value)
        except (TypeError, ValueError) as error:
            raise EditError(f"{where} takes a whole number") from error
    if "REAL" in kind:
        try:
            return float(value)
        except (TypeError, ValueError) as error:
            raise EditError(f"{where} takes a number") from error
    if isinstance(value, dict | list):
        return json.dumps(value)
    return str(value)
