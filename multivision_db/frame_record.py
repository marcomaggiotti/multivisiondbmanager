"""Everything the databases hold about one analysed frame of a library video, table by table.

A frame is found by its video's id and its number (or its time in the video):

    manager.sqlite3   videos, analysis, frames, movements (the step spanning it), comments (said
                      at it), video_notes, video_captions, snapshots, video_audio
    media.sqlite3     pictures (the video's thumbnail and the frame's picture), sounds

``frame_record`` returns one section per table: the database file, the table, what it holds
for the frame, the query (with its values), the rows as stored and the columns identifying a
row. Blobs are shown by their size. The application adds the sections it computes (the ballet
evaluation of the frame, the limbs' movement): ``computed``.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from multivision_db.analysis import AnalysisStore, Frame
from multivision_db.library import LibraryVideo, VideoStore
from multivision_db.media import FRAME, THUMBNAIL, DatabaseMediaStore, MediaStore

DEFAULT_ANTICIPATION = 2.0  # seconds a caption is shown before its movement, when the track does not say


@dataclass
class Section:
    """The rows of one table for the frame."""

    database: str  # the database file (or "computed", "Azure Blob")
    table: str
    holds: str  # what this table holds for the frame
    query: str  # how the rows were selected, values included
    rows: list[dict] = field(default_factory=list)
    key: list[str] = field(default_factory=list)  # the columns identifying a row (empty: not a table row)


def _primary_key(database: Path, table: str) -> list[str]:
    if not database.exists():
        return []
    with sqlite3.connect(database) as connection:
        return [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")') if row[5]]


def _decoded(value):
    """JSON text columns as their data; anything else as stored."""
    if isinstance(value, str) and value[:1] in "[{":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _primary_key(database: Path, table: str) -> list[str]:
    if not database.exists():
        return []
    with sqlite3.connect(database) as connection:
        return [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")') if row[5]]


def _shown(value) -> str:
    return repr(value) if isinstance(value, str) else str(value)


def _select(database: Path, table: str, columns: str, where: str, params: tuple) -> list[dict]:
    """``SELECT columns FROM table WHERE where``: the rows as dicts, JSON columns decoded.
    ``table``, ``columns`` and ``where`` are this module's own constants (never user input)."""
    if not database.exists():
        return []
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
            return []
        rows = connection.execute(f"SELECT {columns} FROM {table} WHERE {where}", params).fetchall()  # noqa: S608
    return [{key: _decoded(row[key]) for key in row.keys()} for row in rows]


# sections the application computes for the frame: (the frame, the video's frames) -> sections
Computed = Callable[[Frame | None, list[Frame]], list[Section]]


class FrameRecords:
    def __init__(self, database_path: Path, videos: VideoStore, analyses: AnalysisStore, media: MediaStore) -> None:
        self.database_path = Path(database_path)
        self.videos = videos
        self.analyses = analyses
        self.media = media

    def _section(self, table: str, holds: str, columns: str, where: str, params: tuple, database=None) -> Section:
        database = database or self.database_path
        query = f"SELECT {columns} FROM {table} WHERE {where}"
        for value in params:
            query = query.replace("?", _shown(value), 1)
        rows = _select(database, table, columns, where, params)
        return Section(database.name, table, holds, query, rows, _primary_key(database, table))

    def frame_record(self, video_id: str, seconds: float, computed: Computed | None = None) -> dict:
        """The analysed frame nearest to ``seconds``; ``computed`` adds the application's sections."""
        video = self.videos.get(video_id)  # not found: RecordNotFoundError
        analysis = self.analyses.get(video.id)
        frames = self.analyses.frames(video.id)
        frame = min(frames, key=lambda item: abs(item.source_time - seconds), default=None)
        fps = (analysis.fps if analysis else None) or 15.0
        near = round(0.5 / fps, 4)  # half a frame: notes, comments and snapshots taken at this frame
        time = frame.source_time if frame else seconds
        sections = [
            self._section("videos", "the library video: its file, size, duration, where it comes from",
                          "*", "id = ?", (video.id,)),
            self._section("analysis", "how the video is analysed (run, fps, picture size, model, settings), where it "
                          "stands", "*", "video_id = ?", (video.id,)),
            self._section("frames", "this frame: time, people seen, the dancer's box and keypoints (YOLO's kept in "
                          "detected_keypoints when corrected by hand), motion",
                          "*", "video_id = ? AND frame = ?", (video.id, frame.frame if frame else -1)),
            self._pictures(video, frame),
            self._section("movements", "the step being performed at this frame", "*",
                          "video_id = ? AND start_time <= ? AND end_time >= ?", (video.id, time, time)),
            self._section("comments", "the corrections said at this frame", "*",
                          "video_id = ? AND ABS(source_time - ?) < ?", (video.id, time, near)),
            *(computed(frame, frames) if computed else []),
            self._section("video_notes", "the notes written at this frame",
                          "*", "video_id = ? AND ABS(source_time - ?) < ?", (video.id, time, near)),
            self._captions_section(video, time),
            self._section("snapshots", "snapshots taken of this frame",
                          "*", "media_key = ? AND ABS(source_time - ?) < ?", (video.media_key, time, near)),
            self._section("video_audio", "the video's sound: extracted, cleaned (one row per video)",
                          "*", "video_id = ?", (video.id,)),
            self._sounds(video),
            self._section("videos", "related library videos: the one it was made from, the ones made from it",
                          "id, name, source, parent_id, created", "id = ? OR parent_id = ?",
                          (video.parent_id or "", video.id)),
        ]  # fmt: skip
        media_database = self.media.path if isinstance(self.media, DatabaseMediaStore) else None
        return {
            "video": video.to_api(),
            "seconds": time,
            "index": frame.frame if frame else None,
            "run": analysis.run if analysis else None,
            "picture_url": (
                f"/api/videos/{video.id}/analysis/frames/{analysis.run}/{frame.frame}.jpg"
                if frame and analysis
                else None
            ),
            "databases": {
                "main": str(self.database_path),
                "media": str(media_database) if media_database else self.media.name,
            },
            "sections": [asdict(section) for section in sections],
        }

    def _pictures(self, video: LibraryVideo, frame: Frame | None) -> Section:
        """The video's thumbnail and this frame's picture (their sizes, not their bytes)."""
        holds = "the video's thumbnail and this frame's picture (JPEG)"
        number = frame.frame if frame else -1
        if isinstance(self.media, DatabaseMediaStore):
            return self._section(
                "pictures", holds, "video_id, kind, frame, created, length(data) AS data_bytes",
                "video_id = ? AND ((kind = ? AND frame = 0) OR (kind = ? AND frame = ?))",
                (video.id, THUMBNAIL, FRAME, number), database=self.media.path,
            )  # fmt: skip
        rows = [asdict(item) for item in self.media.items(video.id) if item.table == "pictures"
                and (item.name == THUMBNAIL or item.frame == number)]  # fmt: skip
        return Section(self.media.name, "pictures", holds, f"blobs of {video.id}", rows)

    def _sounds(self, video: LibraryVideo) -> Section:
        holds = "the video's sound: original and cleaned (FLAC)"
        if isinstance(self.media, DatabaseMediaStore):
            return self._section("sounds", holds, "video_id, version, created, length(data) AS data_bytes",
                                 "video_id = ?", (video.id,), database=self.media.path)  # fmt: skip
        rows = [asdict(item) for item in self.media.items(video.id) if item.table == "sounds"]
        return Section(self.media.name, "sounds", holds, f"blobs of {video.id}", rows)

    def _captions_section(self, video: LibraryVideo, time: float) -> Section:
        """The caption track (one row per video), its captions limited to the ones shown at the frame."""
        section = self._section("video_captions", "the caption track: the captions shown at this frame, their tags",
                                "*", "video_id = ?", (video.id,))  # fmt: skip
        for row in section.rows:
            track = row.get("data")
            if isinstance(track, dict):
                anticipation = track.get("anticipation", DEFAULT_ANTICIPATION)
                captions = track.get("captions") or []
                track["captions_in_track"] = len(captions)
                track["captions"] = [c for c in captions if c["start"] - anticipation <= time <= c["end"]]
                section.holds += " (data.captions: only the ones shown now)"
        return section
