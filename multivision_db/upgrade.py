"""Bringing a data folder to the current layout, once (``PRAGMA user_version`` remembers it).

Version 2 stores each fact once:

    the analysis documents (``analyses/<video>.json`` in the old key → bytes ``pictures`` table of
    pictures.sqlite3) become rows of ``analysis``, ``frames``, ``movements`` and ``comments``; the
    per-frame evaluation, step held, counts, times, sizes and latencies they repeated are dropped
    (computed when read); their pictures and the sounds move to the media store (``media.sqlite3``)
    ``video_analyses`` (the analysis state) merges into ``analysis``
    ``video_keypoints`` (a copy of the frames' keypoints) is dropped
    the live sessions copied from analyses (``analysis-<video>``) are dropped; the camera
    sessions keep only what is not computed (no counts, no per-frame angles / parts / pose)
    the library videos' keypoint adjustments (already applied to their frames) are dropped
    ``analyses`` (picture analyses) becomes ``picture_analyses`` without its computed columns
    the thumbnails (``videos/<id>.jpg`` files) move to the media store
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path

from multivision_db.analysis import DONE, QUEUED, Analysis, AnalysisResult, AnalysisStore, Comment, Frame, Movement
from multivision_db.core import connect
from multivision_db.media import FRAME, THUMBNAIL, MediaStore

VERSION = 2
OLD_PICTURE_DATABASE = "pictures.sqlite3"
DERIVED_SERIES_FIELDS = ("angles", "parts", "pose", "held")  # a camera session frame's: computed (keypoints, events)
DERIVED_SESSION_FIELDS = ("id", "title", "duration_s", "frames", "counts")  # columns, or counted from the events


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def upgrade(data_dir: Path, database_path: Path, media: MediaStore) -> list[str]:
    """Upgrade the data folder if it is older than this version; returns what was done."""
    data_dir, done = Path(data_dir), []
    with connect(database_path) as connection:
        if connection.execute("PRAGMA user_version").fetchone()[0] >= VERSION:
            return done
        tables = _tables(connection)
    analyses = AnalysisStore(database_path)
    old_pictures = data_dir / OLD_PICTURE_DATABASE
    if old_pictures.exists():
        done += _move_analysis_documents(old_pictures, database_path, analyses, media, tables)
    with connect(database_path) as connection:
        if "video_analyses" in tables:  # states without a document (queued, failed): kept as analysis rows
            for video_id, status, progress, error, settings in connection.execute(
                "SELECT video_id, status, progress, error, settings FROM video_analyses"
            ).fetchall():
                if analyses.get(video_id) is None:
                    values = json.loads(settings or "{}")
                    status = status if status in (DONE, "failed") else QUEUED
                    analyses.save(
                        Analysis(
                            video_id,
                            uuid.uuid4().hex[:16],
                            status,
                            progress or 0,
                            error,
                            values.get("fps"),
                            **{k: values.get(k) for k in ("detection_confidence", "confidence", "hold", "smoothing")},
                        )
                    )
            connection.execute("DROP TABLE video_analyses")
            done.append("video_analyses merged into analysis")
        if "video_keypoints" in tables:
            connection.execute("DROP TABLE video_keypoints")
            done.append("video_keypoints dropped (the keypoints are the frames')")
        if "analyses" in tables:  # the picture analyses, without their computed columns
            connection.execute(
                "INSERT OR IGNORE INTO picture_analyses (id, created, title, result) "
                "SELECT id, created, title, result FROM analyses"
            )
            connection.execute("DROP TABLE analyses")
            done.append("analyses renamed picture_analyses (best step and picture count computed when read)")
        if "live_sessions" in tables:
            dropped = connection.execute("DELETE FROM live_sessions WHERE id LIKE 'analysis-%'").rowcount
            if dropped:
                done.append(f"{dropped} live sessions that copied analyses dropped")
            for session_id, data in connection.execute("SELECT id, data FROM live_sessions").fetchall():
                session = {k: v for k, v in json.loads(data).items() if k not in DERIVED_SESSION_FIELDS}
                for point in session.get("series", []):
                    for field in DERIVED_SERIES_FIELDS:
                        point.pop(field, None)
                connection.execute("UPDATE live_sessions SET data = ? WHERE id = ?", (json.dumps(session), session_id))
        if "videos" in tables and "keypoint_adjustments" in tables:
            library = [f"{name}|{size}" for name, size in connection.execute("SELECT name, size FROM videos")]
            dropped = connection.executemany(
                "DELETE FROM keypoint_adjustments WHERE media_key = ?", [(key,) for key in library]
            ).rowcount
            if dropped > 0:
                done.append(f"{dropped} keypoint adjustments of library videos dropped (they are in frames)")
        if "videos" in tables:  # the thumbnails, from files to the media store
            moved = 0
            for (video_id,) in connection.execute("SELECT id FROM videos").fetchall():
                file = data_dir / "videos" / f"{Path(video_id).name}.jpg"
                if file.exists():
                    media.put_picture(video_id, THUMBNAIL, 0, file.read_bytes())
                    file.unlink()
                    moved += 1
            if moved:
                done.append(f"{moved} thumbnails moved to the media store")
        connection.execute(f"PRAGMA user_version = {VERSION}")
    return done


def _move_analysis_documents(
    old_pictures: Path, database_path: Path, analyses: AnalysisStore, media: MediaStore, tables: set[str]
) -> list[str]:
    with sqlite3.connect(old_pictures) as old:
        columns = [row[1] for row in old.execute("PRAGMA table_info(pictures)")]
        if "key" not in columns:
            return []
        states = {}
        if "video_analyses" in tables:
            with connect(database_path) as connection:
                states = {row[0]: row[1:] for row in connection.execute(
                    "SELECT video_id, status, progress, error, updated FROM video_analyses")}  # fmt: skip
        documents = old.execute("SELECT key, data FROM pictures WHERE key LIKE 'analyses/%.json'").fetchall()
        for key, data in documents:
            document = json.loads(data)
            video_id = document.get("video_id") or key.split("/", 1)[1].removesuffix(".json")
            run = document.get("run") or uuid.uuid4().hex[:16]
            settings, size = document.get("settings") or {}, document.get("size") or {}
            frames = document.get("frames") or []
            status, progress, error, _ = states.get(video_id, (DONE, 1.0, None, None))
            analyses.save(Analysis(
                video_id, run, status, progress if progress is not None else 1.0, error, document.get("fps"),
                size.get("width"), size.get("height"), next((f.get("model") for f in frames if f.get("model")), None),
                settings.get("detection_confidence"), settings.get("confidence"), settings.get("hold"),
                settings.get("smoothing"), None, document.get("analysed"),
            ))  # fmt: skip
            analyses.replace_result(video_id, AnalysisResult(
                [_frame(frame) for frame in frames],
                [Movement(e["start"], e["end"], e["step"], e.get("best_score")) for e in document.get("events", [])],
                [_comment(comment) for comment in document.get("comments", [])],
            ))  # fmt: skip
            for picture_key, picture in old.execute(
                "SELECT key, data FROM pictures WHERE key LIKE ?", (f"frames/{video_id}/{run}/%.jpg",)
            ):
                media.put_picture(video_id, FRAME, int(picture_key.rsplit("/", 1)[1].split(".")[0]), picture)
        sounds = old.execute("SELECT key, data FROM pictures WHERE key LIKE 'audio/%'").fetchall()
        for key, data in sounds:
            _, video_id, file = key.split("/")
            media.put_sound(video_id, file.split(".")[0], data)
    for suffix in ("", "-wal", "-shm"):
        Path(f"{old_pictures}{suffix}").unlink(missing_ok=True)
    return [f"{len(documents)} analysis documents split into analysis, frames, movements and comments; their pictures "
            f"and {len(sounds)} sounds moved to the media store; {old_pictures.name} removed"]  # fmt: skip


def _frame(frame: dict) -> Frame:
    dancer = frame.get("dancer") or {}
    detected = None
    if frame.get("adjusted"):
        detected = ((frame.get("before_adjustment") or {}).get("dancer") or {}).get("keypoints") or []
    return Frame(
        frame["index"], frame.get("source_time") or 0.0, frame.get("people") or 0, dancer.get("confidence"),
        dancer.get("box"), dancer.get("keypoints"), detected, frame.get("motion"),
    )  # fmt: skip


def _comment(comment: dict) -> Comment:
    return Comment(comment["t"], comment.get("part") or "", comment.get("status"), comment.get("message"),
                   comment.get("value"), comment.get("target"))  # fmt: skip
