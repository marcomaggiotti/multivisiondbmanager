"""Where each library video's background work stands: its analysis and its sound.

    table ``video_analyses``   the analysis: queued, running, done or failed; progress; settings
    table ``video_audio``      the sound: extracting, cleaning, done or failed; the cleaning's report

One row per video. What the settings mean, and the work itself, belong to the application.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field

from multivision_db.core import SqliteStore

ANALYSES_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS video_analyses ("
    "video_id TEXT PRIMARY KEY, status TEXT, progress REAL, frames INTEGER, error TEXT, "
    "settings TEXT, updated REAL)"
)
AUDIO_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS video_audio ("
    "video_id TEXT PRIMARY KEY, status TEXT, stage TEXT, request TEXT, report TEXT, error TEXT, updated REAL)"
)


@dataclass
class AnalysisRecord:
    video_id: str
    status: str  # queued, running, done, failed
    progress: float = 0.0  # 0 to 1
    frames: int = 0
    error: str | None = None
    settings: dict = field(default_factory=dict)  # how it is (or was) analysed
    updated: float = field(default_factory=time.time)


class AnalysisStates(SqliteStore):
    SCHEMA = (ANALYSES_SCHEMA,)

    def get(self, video_id: str) -> AnalysisRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT video_id, status, progress, frames, error, settings, updated FROM video_analyses "
                "WHERE video_id = ?",
                (video_id,),
            ).fetchone()
        if row is None:
            return None
        return AnalysisRecord(row[0], row[1], row[2], row[3], row[4], json.loads(row[5] or "{}"), row[6])

    def all(self) -> dict[str, AnalysisRecord]:
        with self._connect() as connection:
            ids = [row[0] for row in connection.execute("SELECT video_id FROM video_analyses")]
        return {video_id: record for video_id in ids if (record := self.get(video_id))}

    def save(self, record: AnalysisRecord) -> AnalysisRecord:
        record.updated = time.time()
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO video_analyses VALUES (?, ?, ?, ?, ?, ?, ?)",
                (record.video_id, record.status, record.progress, record.frames, record.error,
                 json.dumps(record.settings), record.updated),
            )  # fmt: skip
        return record

    def delete(self, video_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM video_analyses WHERE video_id = ?", (video_id,))


@dataclass
class AudioState:
    video_id: str
    status: str  # extracting, cleaning, done, failed
    stage: str | None = None  # the cleaning module's stage (analyzing, deciding, cleaning, measuring)
    request: dict = field(default_factory=dict)  # mode, goal, agent, plan
    report: dict = field(default_factory=dict)  # the module's analysis, decision, notes and result
    error: str | None = None
    updated: float = field(default_factory=time.time)

    def to_api(self) -> dict:
        return asdict(self)


class AudioStates(SqliteStore):
    SCHEMA = (AUDIO_SCHEMA,)

    def get(self, video_id: str) -> AudioState | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT video_id, status, stage, request, report, error, updated FROM video_audio WHERE video_id = ?",
                (video_id,),
            ).fetchone()
        if row is None:
            return None
        request, report = json.loads(row[3] or "{}"), json.loads(row[4] or "{}")
        return AudioState(row[0], row[1], row[2], request, report, row[5], row[6])

    def save(self, state: AudioState) -> AudioState:
        state.updated = time.time()
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO video_audio VALUES (?, ?, ?, ?, ?, ?, ?)",
                (state.video_id, state.status, state.stage, json.dumps(state.request), json.dumps(state.report),
                 state.error, state.updated),
            )  # fmt: skip
        return state

    def delete(self, video_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM video_audio WHERE video_id = ?", (video_id,))
