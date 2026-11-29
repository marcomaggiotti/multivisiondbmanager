"""A library video's analysis, in four tables (each fact stored once):

    analysis    one row per video: how it is analysed (run, fps, picture size, model, settings)
                and where it stands (status, progress, error, started, finished)
    frames      one row per analysed frame: its time, the people seen, the main dancer (box,
                confidence, keypoints) and its motion since the frame before; a frame whose
                keypoints were corrected by hand keeps YOLO's in ``detected_keypoints``
    movements   the steps recognised over the video: start, end, step, score
    comments    the corrections said: time, body part, status, message, value, target

What is computed from these is not stored: the ballet evaluation of a frame (from its
keypoints), the step held at a frame and the counts (from the movements), the number of
frames (counted). The frame's picture is in the media store (``media.py``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from multivision_db.core import SqliteStore

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS analysis ("
    "video_id TEXT PRIMARY KEY, run TEXT NOT NULL, status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0, "
    "error TEXT, fps REAL, width INTEGER, height INTEGER, model TEXT, "
    "detection_confidence REAL, confidence REAL, hold INTEGER, smoothing REAL, started REAL, finished REAL)",
    "CREATE TABLE IF NOT EXISTS frames ("
    "video_id TEXT NOT NULL, frame INTEGER NOT NULL, source_time REAL NOT NULL, people INTEGER NOT NULL DEFAULT 0, "
    "confidence REAL, box_x1 REAL, box_y1 REAL, box_x2 REAL, box_y2 REAL, keypoints TEXT, detected_keypoints TEXT, "
    "motion REAL, PRIMARY KEY (video_id, frame))",
    "CREATE INDEX IF NOT EXISTS frames_by_time ON frames (video_id, source_time)",
    "CREATE TABLE IF NOT EXISTS movements ("
    "video_id TEXT NOT NULL, start_time REAL NOT NULL, end_time REAL NOT NULL, step TEXT NOT NULL, score REAL, "
    "PRIMARY KEY (video_id, start_time))",
    "CREATE TABLE IF NOT EXISTS comments ("
    "video_id TEXT NOT NULL, source_time REAL NOT NULL, part TEXT NOT NULL, status TEXT, message TEXT, "
    "value REAL, target TEXT, PRIMARY KEY (video_id, source_time, part))",
)
TIME_DECIMALS = 3
QUEUED, RUNNING, DONE, FAILED = "queued", "running", "done", "failed"
SETTINGS = ("detection_confidence", "confidence", "hold", "smoothing")  # with fps: how a video is analysed


@dataclass
class Analysis:
    """How a video is (being) analysed, and where it stands."""

    video_id: str
    run: str  # this analysis' id: its pictures' URLs change with it (browsers cache them)
    status: str = QUEUED
    progress: float = 0.0  # 0 to 1
    error: str | None = None
    fps: float | None = None  # frames analysed per second of video
    width: int | None = None  # the analysed pictures (the keypoints are in their pixels)
    height: int | None = None
    model: str | None = None  # the YOLO model
    detection_confidence: float | None = None
    confidence: float | None = None  # the score to recognise a movement
    hold: int | None = None  # frames a movement must be seen to count
    smoothing: float | None = None
    started: float | None = None
    finished: float | None = None

    @property
    def settings(self) -> dict:
        return {"fps": self.fps, **{name: getattr(self, name) for name in SETTINGS}}


COLUMNS = (
    "video_id, run, status, progress, error, fps, width, height, model, detection_confidence, confidence, hold, "
    "smoothing, started, finished"
)


@dataclass
class Frame:
    """One analysed frame of a video."""

    frame: int  # its number in the analysis (0, 1, 2...): its picture is the media store's frame ``frame``
    source_time: float  # seconds in the video
    people: int = 0
    confidence: float | None = None  # of the main dancer's detection
    box: dict | None = None  # x1, y1, x2, y2
    keypoints: list[list[float]] | None = None  # 17 × [x, y, confidence]; None: no dancer
    detected_keypoints: list[list[float]] | None = None  # YOLO's, when ``keypoints`` were corrected by hand
    motion: float | None = None  # mean joint displacement since the frame before (body heights)

    @property
    def corrected(self) -> bool:
        return self.detected_keypoints is not None

    def row(self, video_id: str) -> tuple:
        box = self.box or {}
        return (
            video_id, self.frame, round(self.source_time, TIME_DECIMALS), self.people, self.confidence,
            box.get("x1"), box.get("y1"), box.get("x2"), box.get("y2"),
            json.dumps(self.keypoints) if self.keypoints is not None else None,
            json.dumps(self.detected_keypoints) if self.detected_keypoints is not None else None, self.motion,
        )  # fmt: skip

    @classmethod
    def from_row(cls, row: tuple) -> Frame:
        frame, source_time, people, confidence, x1, y1, x2, y2, keypoints, detected, motion = row
        box = {"x1": x1, "y1": y1, "x2": x2, "y2": y2} if x1 is not None else None
        return cls(frame, source_time, people, confidence, box, json.loads(keypoints) if keypoints else None,
                   json.loads(detected) if detected else None, motion)  # fmt: skip


FRAME_COLUMNS = (
    "frame, source_time, people, confidence, box_x1, box_y1, box_x2, box_y2, keypoints, detected_keypoints, motion"
)


@dataclass(frozen=True)
class Movement:
    start: float
    end: float
    step: str
    score: float | None = None


@dataclass(frozen=True)
class Comment:
    source_time: float
    part: str
    status: str | None = None
    message: str | None = None
    value: float | None = None
    target: str | None = None


@dataclass
class AnalysisResult:
    """What one analysis produced, written at once when it ends."""

    frames: list[Frame] = field(default_factory=list)
    movements: list[Movement] = field(default_factory=list)
    comments: list[Comment] = field(default_factory=list)


class AnalysisStore(SqliteStore):
    SCHEMA = SCHEMA

    # --- the analysis row ---------------------------------------------------------------
    def get(self, video_id: str) -> Analysis | None:
        with self._connect() as connection:
            row = connection.execute(f"SELECT {COLUMNS} FROM analysis WHERE video_id = ?", (video_id,)).fetchone()
        return Analysis(*row) if row else None

    def all(self) -> dict[str, Analysis]:
        with self._connect() as connection:
            rows = connection.execute(f"SELECT {COLUMNS} FROM analysis").fetchall()
        return {row[0]: Analysis(*row) for row in rows}

    def save(self, analysis: Analysis) -> Analysis:
        values = [getattr(analysis, name) for name in COLUMNS.split(", ")]
        with self._connect() as connection:
            connection.execute(f"INSERT OR REPLACE INTO analysis ({COLUMNS}) VALUES ({', '.join('?' * 15)})", values)
        return analysis

    def set_progress(self, video_id: str, progress: float) -> None:
        with self._connect() as connection:
            connection.execute("UPDATE analysis SET progress = ? WHERE video_id = ?", (progress, video_id))

    # --- its result ---------------------------------------------------------------------
    def replace_result(self, video_id: str, result: AnalysisResult) -> None:
        """The frames, movements and comments of a new analysis replace the old ones (one transaction)."""
        with self._connect() as connection:
            for table in ("frames", "movements", "comments"):
                connection.execute(f"DELETE FROM {table} WHERE video_id = ?", (video_id,))  # noqa: S608
            connection.executemany(
                f"INSERT INTO frames (video_id, {FRAME_COLUMNS}) VALUES ({', '.join('?' * 12)})",
                [frame.row(video_id) for frame in result.frames],
            )
            connection.executemany(
                "INSERT OR REPLACE INTO movements VALUES (?, ?, ?, ?, ?)",
                [(video_id, round(m.start, TIME_DECIMALS), round(m.end, TIME_DECIMALS), m.step, m.score)
                 for m in result.movements],
            )  # fmt: skip
            connection.executemany(
                "INSERT OR REPLACE INTO comments VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(video_id, round(c.source_time, TIME_DECIMALS), c.part, c.status, c.message, c.value, c.target)
                 for c in result.comments],
            )  # fmt: skip

    def frames(self, video_id: str, start: float = 0.0, end: float | None = None) -> list[Frame]:
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT {FRAME_COLUMNS} FROM frames WHERE video_id = ? AND source_time >= ? AND source_time <= ? "
                "ORDER BY frame",
                (video_id, start, end if end is not None else 1e12),
            ).fetchall()
        return [Frame.from_row(row) for row in rows]

    def frame_near(self, video_id: str, seconds: float, tolerance: float) -> Frame | None:
        """The frame nearest to ``seconds``, if it is within ``tolerance``."""
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT {FRAME_COLUMNS} FROM frames WHERE video_id = ? AND ABS(source_time - ?) <= ? "
                "ORDER BY ABS(source_time - ?) LIMIT 1",
                (video_id, seconds, tolerance, seconds),
            ).fetchone()
        return Frame.from_row(row) if row else None

    def counts(self) -> dict[str, int]:
        """The number of analysed frames of each video."""
        with self._connect() as connection:
            return dict(connection.execute("SELECT video_id, COUNT(*) FROM frames GROUP BY video_id").fetchall())

    def movements(self, video_id: str) -> list[Movement]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT start_time, end_time, step, score FROM movements WHERE video_id = ? ORDER BY start_time",
                (video_id,),
            ).fetchall()
        return [Movement(*row) for row in rows]

    def comments(self, video_id: str) -> list[Comment]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT source_time, part, status, message, value, target FROM comments WHERE video_id = ? "
                "ORDER BY source_time",
                (video_id,),
            ).fetchall()
        return [Comment(*row) for row in rows]

    # --- corrections by hand -----------------------------------------------------------------
    def correct(self, video_id: str, frame: int, keypoints: list[list[float]]) -> Frame:
        """The frame's keypoints are corrected; YOLO's are kept (once) in ``detected_keypoints``."""
        with self._connect() as connection:
            changed = connection.execute(
                "UPDATE frames SET detected_keypoints = COALESCE(detected_keypoints, keypoints, '[]'), keypoints = ? "
                "WHERE video_id = ? AND frame = ?",
                (json.dumps(keypoints), video_id, frame),
            ).rowcount
        if not changed:
            raise LookupError(f"video {video_id!r} has no frame {frame}")
        return self.frame(video_id, frame)

    def restore(self, video_id: str, frame: int) -> Frame:
        """The correction is undone: YOLO's keypoints again (none when YOLO saw no dancer)."""
        with self._connect() as connection:
            connection.execute(
                "UPDATE frames SET keypoints = NULLIF(detected_keypoints, '[]'), detected_keypoints = NULL "
                "WHERE video_id = ? AND frame = ? AND detected_keypoints IS NOT NULL",
                (video_id, frame),
            )
        return self.frame(video_id, frame)

    def frame(self, video_id: str, frame: int) -> Frame:
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT {FRAME_COLUMNS} FROM frames WHERE video_id = ? AND frame = ?", (video_id, frame)
            ).fetchone()
        if row is None:
            raise LookupError(f"video {video_id!r} has no frame {frame}")
        return Frame.from_row(row)

    def corrected(self, video_id: str) -> list[Frame]:
        """The frames corrected by hand."""
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT {FRAME_COLUMNS} FROM frames WHERE video_id = ? AND detected_keypoints IS NOT NULL "
                "ORDER BY frame",
                (video_id,),
            ).fetchall()
        return [Frame.from_row(row) for row in rows]

    def delete(self, video_id: str) -> None:
        """The video's analysis, frames, movements and comments."""
        with self._connect() as connection:
            for table in ("analysis", "frames", "movements", "comments"):
                connection.execute(f"DELETE FROM {table} WHERE video_id = ?", (video_id,))  # noqa: S608
