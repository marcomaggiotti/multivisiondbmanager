"""An older data folder (analysis documents, copies of the keypoints, thumbnails as files)
brought to the current layout, where each fact is stored once."""

from __future__ import annotations

import json
import sqlite3

from multivision_db import Database
from multivision_db.media import FRAME, THUMBNAIL
from tests.test_stores import POINTS

VIDEO = "20261126-224216-dbb8"
CORRECTED = [[x + 3, y, c] for x, y, c in POINTS]


def old_data_folder(data):
    (data / "videos").mkdir(parents=True)
    (data / "videos" / f"{VIDEO}.mp4").write_bytes(b"video")
    (data / "videos" / f"{VIDEO}.jpg").write_bytes(b"\xff\xd8thumbnail")
    with sqlite3.connect(data / "manager.sqlite3") as db:
        db.execute("CREATE TABLE videos (id TEXT PRIMARY KEY, name TEXT, file TEXT, size INTEGER, duration REAL, "
                   "width INTEGER, height INTEGER, created REAL, source TEXT, parent_id TEXT, notes TEXT)")  # fmt: skip
        db.execute("INSERT INTO videos VALUES (?, 'FirstLesson.mp4', ?, 99, 2.0, 360, 640, 1, 'upload', NULL, '')",
                   (VIDEO, f"{VIDEO}.mp4"))  # fmt: skip
        db.execute("CREATE TABLE video_analyses (video_id TEXT PRIMARY KEY, status TEXT, progress REAL, frames INTEGER, "
                   "error TEXT, settings TEXT, updated REAL)")  # fmt: skip
        db.execute("INSERT INTO video_analyses VALUES (?, 'done', 1, 3, NULL, '{}', 5)", (VIDEO,))
        db.execute("INSERT INTO video_analyses VALUES ('queued-one', 'running', 0.5, 0, NULL, '{\"fps\": 10}', 5)")
        db.execute("CREATE TABLE video_keypoints (media_key TEXT, source_time REAL, keypoints TEXT, box TEXT, image TEXT, "
                   "movement TEXT, adjusted INTEGER, session_id TEXT, saved REAL, PRIMARY KEY (media_key, source_time))")  # fmt: skip
        db.execute("INSERT INTO video_keypoints VALUES ('FirstLesson.mp4|99', 0, ?, '{}', '{}', NULL, 0, NULL, 1)",
                   (json.dumps(POINTS),))  # fmt: skip
        db.execute(
            "CREATE TABLE analyses (id TEXT PRIMARY KEY, created REAL, title TEXT, frames INTEGER, top TEXT, result TEXT)"
        )
        db.execute("INSERT INTO analyses VALUES ('p1', 1, 'Pose', 1, 'plié', '{\"fused\": [{\"step\": \"plié\"}]}')")
        db.execute(
            "CREATE TABLE live_sessions (id TEXT PRIMARY KEY, created REAL, title TEXT, duration REAL, frames INTEGER, data TEXT)"
        )
        db.execute(f"INSERT INTO live_sessions VALUES ('analysis-{VIDEO}', 1, 'copy', 2, 3, '{{}}')")
        camera = {"id": "cam", "title": "Class", "duration_s": 5, "frames": 2, "counts": {"plié": 1},
                  "events": [{"step": "plié", "start": 0, "end": 1}],
                  "series": [{"t": 0, "keypoints": POINTS, "angles": {"left_knee": 180}, "parts": {}, "pose": "plié"}]}  # fmt: skip
        db.execute("INSERT INTO live_sessions VALUES ('cam', 1, 'Class', 5, 2, ?)", (json.dumps(camera),))
        db.execute("CREATE TABLE keypoint_adjustments (media_key TEXT, source_time REAL, keypoints TEXT, box TEXT, "
                   "image TEXT, updated REAL, PRIMARY KEY (media_key, source_time))")  # fmt: skip
        db.execute("INSERT INTO keypoint_adjustments VALUES ('FirstLesson.mp4|99', 0.067, ?, '{}', NULL, 1)",
                   (json.dumps(CORRECTED),))  # fmt: skip
        db.execute(
            "INSERT INTO keypoint_adjustments VALUES ('photo.jpg|5', 0, ?, '{}', NULL, 1)", (json.dumps(POINTS),)
        )
    frames = [
        {"index": i, "frame": i + 1, "t": i / 15, "source_time": round(i / 15, 3), "people": 1, "model": "yolo11n-pose",
         "dancer": {"box": {"x1": 1, "y1": 2, "x2": 3, "y2": 4}, "confidence": 0.9, "keypoints": POINTS},
         "evaluation": {"angles": {}}, "current": {"step": None}, "counts": {}, "image": {"width": 360, "height": 640},
         "latency_ms": {"yolo": 6}, "motion": 0.01, "adjusted": False}
        for i in range(3)
    ]  # fmt: skip
    frames[1].update(adjusted=True, dancer={**frames[1]["dancer"], "keypoints": CORRECTED},
                     before_adjustment={"dancer": {"keypoints": POINTS}})  # fmt: skip
    document = {"video_id": VIDEO, "run": "r1", "fps": 15.0, "size": {"width": 360, "height": 640}, "analysed": 7,
                "settings": {"fps": 15.0, "confidence": 0.35, "hold": 4, "smoothing": 0.5, "detection_confidence": 0.3},
                "frames": frames, "events": [{"step": "plié", "start": 0.0, "end": 0.133, "best_score": 0.9}],
                "comments": [{"t": 0.067, "pose": "plié", "part": "left_leg", "status": "warn", "message": "Straighten",
                              "value": 160, "target": "≥ 170°"}], "counts": {"plié": 1}}  # fmt: skip
    with sqlite3.connect(data / "pictures.sqlite3") as old:
        old.execute(
            "CREATE TABLE pictures (key TEXT PRIMARY KEY, content_type TEXT, size INTEGER, created REAL, data BLOB)"
        )
        old.execute("INSERT INTO pictures VALUES (?, 'application/json', 0, 1, ?)",
                    (f"analyses/{VIDEO}.json", json.dumps(document).encode()))  # fmt: skip
        for i in range(3):
            old.execute(
                "INSERT INTO pictures VALUES (?, 'image/jpeg', 0, 1, ?)", (f"frames/{VIDEO}/r1/{i}.jpg", bytes([i]))
            )
        old.execute("INSERT INTO pictures VALUES (?, 'audio/flac', 0, 1, ?)", (f"audio/{VIDEO}/original.flac", b"fLaC"))


def test_an_older_data_folder_is_brought_to_the_current_layout(tmp_path):
    data = tmp_path / "data"
    old_data_folder(data)
    database = Database(data)
    assert database.upgraded and not (data / "pictures.sqlite3").exists()
    analysis = database.analyses.get(VIDEO)
    assert (analysis.run, analysis.status, analysis.fps, analysis.width, analysis.model) == ("r1", "done", 15.0, 360,
                                                                                              "yolo11n-pose")  # fmt: skip
    assert analysis.hold == 4 and analysis.finished == 7
    frames = database.analyses.frames(VIDEO)
    assert [f.frame for f in frames] == [0, 1, 2] and frames[0].keypoints == POINTS and frames[0].motion == 0.01
    assert frames[1].keypoints == CORRECTED and frames[1].detected_keypoints == POINTS  # the correction, once
    assert (
        database.analyses.movements(VIDEO)[0].score == 0.9 and database.analyses.comments(VIDEO)[0].part == "left_leg"
    )
    assert database.media.picture(VIDEO, FRAME, 2) == bytes([2]) and database.media.sound(VIDEO, "original") == b"fLaC"
    assert database.media.picture(VIDEO, THUMBNAIL, 0) == b"\xff\xd8thumbnail"
    assert not (data / "videos" / f"{VIDEO}.jpg").exists() and (data / "videos" / f"{VIDEO}.mp4").exists()
    assert database.analyses.get("queued-one").status == "queued" and database.analyses.get("queued-one").fps == 10
    with sqlite3.connect(database.path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert not tables & {"video_analyses", "video_keypoints", "analyses"}
        assert [row[0] for row in db.execute("SELECT id FROM live_sessions")] == ["cam"]  # the analysis copy is gone
        assert [row[0] for row in db.execute("SELECT media_key FROM keypoint_adjustments")] == ["photo.jpg|5"]
        stored = json.loads(db.execute("SELECT data FROM live_sessions").fetchone()[0])
    assert "counts" not in stored and "angles" not in stored["series"][0] and stored["series"][0]["keypoints"] == POINTS
    assert database.history.get_session("cam")["counts"] == {"plié": 1}
    assert database.history.list_analyses()[0]["top"] == "plié"
    assert Database(data).upgraded == []  # once
