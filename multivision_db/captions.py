"""The caption track of a library video: the captions shown over it (their text, their time,
their tags: the limbs they are about) and the tags allowed, one JSON document per video.

    table ``video_captions`` (video_id, data, updated)
"""

from __future__ import annotations

import json
import time

from multivision_db.core import SqliteStore

SCHEMA = "CREATE TABLE IF NOT EXISTS video_captions (video_id TEXT PRIMARY KEY, data TEXT, updated REAL)"


class CaptionStore(SqliteStore):
    SCHEMA = (SCHEMA,)

    def get(self, video_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute("SELECT data FROM video_captions WHERE video_id = ?", (video_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, video_id: str, track: dict) -> dict:
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO video_captions VALUES (?, ?, ?)", (video_id, json.dumps(track), time.time())
            )
        return track

    def delete(self, video_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM video_captions WHERE video_id = ?", (video_id,))
