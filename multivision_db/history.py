"""Picture analyses, live sessions and keypoint adjustments.

    picture_analyses       the Analysis tab's analyses of pictures (pose, angles, CLIP, VLM, fused)
                           and their pictures in <data_dir>/analyses/<id>/<index>.jpg
    live_sessions          camera sessions: title, duration, frames as columns; the rest (dancer,
                           events, comments, per-frame series) as JSON
    keypoint_adjustments   keypoints corrected by hand on media that is not an analysed library
                           video (a picture, a file chosen in the browser): per media
                           (``media_key``: a file's name and size) and time (``source_time``,
                           seconds; 0 for a picture). A library video's corrections are its
                           frames' (``analysis.py``), stored there only.

Each value is stored once: an analysis' best step and picture count, a session's counts are
computed when read (from the result, the files, the events).
"""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image

from multivision_db.core import MAIN_DATABASE, RecordNotFoundError, SqliteStore, new_id

STORED_PICTURE_MAX_SIDE = 1600
SESSION_COLUMNS = ("id", "title", "created", "duration_s", "frames")  # columns of live_sessions, not in its JSON
SESSION_COMPUTED = ("counts",)  # counted from the events when read

HISTORY_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS picture_analyses (id TEXT PRIMARY KEY, created REAL, title TEXT, result TEXT)",
    "CREATE TABLE IF NOT EXISTS live_sessions ("
    "id TEXT PRIMARY KEY, created REAL, title TEXT, duration REAL, frames INTEGER, data TEXT)",
    "CREATE TABLE IF NOT EXISTS keypoint_adjustments ("
    "media_key TEXT, source_time REAL, keypoints TEXT, box TEXT, image TEXT, updated REAL, "
    "PRIMARY KEY (media_key, source_time))",
)


@dataclass(frozen=True)
class KeypointAdjustment:
    media_key: str
    source_time: float
    keypoints: list[list[float]]  # 17 x [x, y, visibility]
    box: dict  # x1, y1, x2, y2
    # Size of the picture the keypoints were placed on ({"width", "height"}), so they can
    # be rescaled when the media is analysed at another resolution.
    image: dict | None = None

    def as_dict(self) -> dict:
        return asdict(self)

    def as_detection(self, image: dict | None = None) -> dict:
        """The adjustment as a YOLO person detection, in the pixels of ``image``."""
        scale_x, scale_y = self._scale_to(image)
        keypoints = [[round(x * scale_x, 1), round(y * scale_y, 1), visibility] for x, y, visibility in self.keypoints]
        box = {
            "x1": round(self.box["x1"] * scale_x, 1),
            "y1": round(self.box["y1"] * scale_y, 1),
            "x2": round(self.box["x2"] * scale_x, 1),
            "y2": round(self.box["y2"] * scale_y, 1),
        }
        return {"label": "person", "class_id": 0, "confidence": 1.0, "box": box, "keypoints": keypoints}

    def _scale_to(self, image: dict | None) -> tuple[float, float]:
        if not (self.image and image and self.image.get("width") and self.image.get("height")):
            return 1.0, 1.0
        return image["width"] / self.image["width"], image["height"] / self.image["height"]


class HistoryStore(SqliteStore):
    SCHEMA = HISTORY_SCHEMA

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        super().__init__(self.data_dir / MAIN_DATABASE)

    def _analysis_dir(self, analysis_id: str) -> Path:
        return self.data_dir / "analyses" / Path(analysis_id).name  # no path traversal

    # --- picture analyses -------------------------------------------------------------
    def save_analysis(self, result: dict, pictures: list[Image.Image], title: str | None = None) -> str:
        analysis_id = new_id()
        folder = self._analysis_dir(analysis_id)
        folder.mkdir(parents=True)
        for index, picture in enumerate(pictures):
            stored = picture.copy()
            stored.thumbnail((STORED_PICTURE_MAX_SIDE, STORED_PICTURE_MAX_SIDE))
            stored.save(folder / f"{index}.jpg", quality=90)
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO picture_analyses VALUES (?, ?, ?, ?)",
                (analysis_id, time.time(), title or "", json.dumps(result)),
            )
        return analysis_id

    def list_analyses(self, limit: int = 50) -> list[dict]:
        """Newest first; ``top``: the best step (from the result), ``frames``: its pictures."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, created, title, json_extract(result, '$.fused[0].step') FROM picture_analyses "
                "ORDER BY created DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {"id": analysis_id, "created": created, "title": title, "top": top,
             "frames": len(list(self._analysis_dir(analysis_id).glob("*.jpg")))}
            for analysis_id, created, title, top in rows
        ]  # fmt: skip

    def get_analysis(self, analysis_id: str) -> dict:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT result, created, title FROM picture_analyses WHERE id = ?", (analysis_id,)
            ).fetchone()
        if row is None:
            raise RecordNotFoundError(f"analysis {analysis_id!r} not found")
        result, created, title = row
        return {"id": analysis_id, "created": created, "title": title, **json.loads(result)}

    def analysis_picture(self, analysis_id: str, index: int) -> Path:
        path = self._analysis_dir(analysis_id) / f"{int(index)}.jpg"
        if not path.exists():
            raise RecordNotFoundError(f"picture {index} of analysis {analysis_id!r} not found")
        return path

    def delete_analysis(self, analysis_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM picture_analyses WHERE id = ?", (analysis_id,))
        shutil.rmtree(self._analysis_dir(analysis_id), ignore_errors=True)

    # --- live sessions --------------------------------------------------------------
    def save_session(self, session: dict, title: str | None = None) -> str:
        """Title, duration and frame count go to their columns; the counts are not kept (they are
        counted from the events); the rest is the JSON."""
        session_id = session.get("id") or new_id()
        data = {key: value for key, value in session.items() if key not in (*SESSION_COLUMNS, *SESSION_COMPUTED)}
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO live_sessions VALUES (?, ?, ?, ?, ?, ?)",
                (session_id, time.time(), title or session.get("title") or "", session.get("duration_s") or 0,
                 session.get("frames") or 0, json.dumps(data)),
            )  # fmt: skip
        return session_id

    def list_sessions(self, limit: int = 50) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, created, title, duration, frames, data FROM live_sessions ORDER BY created DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {"id": session_id, "created": created, "title": title, "duration_s": duration, "frames": frames,
             "counts": counted(json.loads(data).get("events", []))}
            for session_id, created, title, duration, frames, data in rows
        ]  # fmt: skip

    def get_session(self, session_id: str) -> dict:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT data, title, created, duration, frames FROM live_sessions WHERE id = ?", (session_id,)
            ).fetchone()
        if row is None:
            raise RecordNotFoundError(f"session {session_id!r} not found")
        data, title, created, duration, frames = row
        session = json.loads(data)
        return {**session, "id": session_id, "title": title, "created": created, "duration_s": duration,
                "frames": frames, "counts": counted(session.get("events", []))}  # fmt: skip

    def rename_session(self, session_id: str, title: str) -> None:
        with self._connect() as connection:
            updated = connection.execute("UPDATE live_sessions SET title = ? WHERE id = ?", (title, session_id))
        if not updated.rowcount:
            raise RecordNotFoundError(f"session {session_id!r} not found")

    def delete_session(self, session_id: str) -> None:
        with self._connect() as connection:
            deleted = connection.execute("DELETE FROM live_sessions WHERE id = ?", (session_id,))
        if not deleted.rowcount:
            raise RecordNotFoundError(f"session {session_id!r} not found")

    # --- keypoint adjustments -------------------------------------------------------
    def list_adjustments(self, media_key: str) -> list[KeypointAdjustment]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT source_time, keypoints, box, image FROM keypoint_adjustments "
                "WHERE media_key = ? ORDER BY source_time",
                (media_key,),
            ).fetchall()
        return [
            KeypointAdjustment(media_key, source_time, json.loads(keypoints), json.loads(box), json.loads(image))
            for source_time, keypoints, box, image in rows
        ]

    def save_adjustment(self, adjustment: KeypointAdjustment) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO keypoint_adjustments VALUES (?, ?, ?, ?, ?, ?)",
                (
                    adjustment.media_key,
                    round(adjustment.source_time, 3),
                    json.dumps(adjustment.keypoints),
                    json.dumps(adjustment.box),
                    json.dumps(adjustment.image),
                    time.time(),
                ),
            )

    def rename_adjustments(self, old_key: str, new_key: str) -> int:
        """The video was renamed (its media key changed): its adjustments follow it."""
        with self._connect() as connection:
            return connection.execute(
                "UPDATE OR REPLACE keypoint_adjustments SET media_key = ? WHERE media_key = ?", (new_key, old_key)
            ).rowcount

    def delete_adjustment(self, media_key: str, source_time: float) -> None:
        with self._connect() as connection:
            deleted = connection.execute(
                "DELETE FROM keypoint_adjustments WHERE media_key = ? AND source_time = ?",
                (media_key, round(source_time, 3)),
            )
        if not deleted.rowcount:
            raise RecordNotFoundError(f"no adjustment at {source_time} s for {media_key!r}")


def counted(events: list[dict]) -> dict[str, int]:
    """How many times each step was performed (from the events)."""
    counts: dict[str, int] = {}
    for event in events:
        counts[event["step"]] = counts.get(event["step"], 0) + 1
    return counts
