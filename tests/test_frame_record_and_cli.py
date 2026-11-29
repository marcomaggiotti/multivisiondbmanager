"""A frame's record across the tables, and the command line that manages the data."""

from __future__ import annotations

import json
import sqlite3

from multivision_db import Analysis, AnalysisResult, Comment, Database, Frame, Movement, Section
from multivision_db.cli import main
from multivision_db.media import FRAME
from tests.test_stores import POINTS, add_video


def analysed(database: Database):
    video = add_video(database)
    database.analyses.save(Analysis(video.id, "r1", "done", 1.0, fps=15.0, width=640, height=480))
    frames = [Frame(i, round(i / 15, 3), 1, 0.9, {"x1": 0, "y1": 0, "x2": 9, "y2": 9}, POINTS) for i in range(30)]
    database.analyses.replace_result(video.id, AnalysisResult(
        frames,
        [Movement(0.2, 1.0, "plié", 0.95)],
        [Comment(0.333, "left_leg", "warn", "Knee straight", 160, "≥ 170°")],
    ))  # fmt: skip
    database.media.put_picture(video.id, FRAME, 5, b"\xff\xd8five")
    database.notes.save(video.id, 0.333, "Shoulders down")
    database.captions.save(video.id, {"anticipation": 2, "captions": [
        {"start": 1.0, "end": 2.0, "text": "Lift", "limbs": ["right_leg"]},  # shown from -1 s: now
        {"start": 5.0, "end": 6.0, "text": "Later", "limbs": ["left_leg"]},
    ]})  # fmt: skip
    return video


def test_the_frame_record(tmp_path):
    database = Database(tmp_path)
    video = analysed(database)

    def computed(frame, frames):
        return [Section("computed", "evaluation", "the pose read from the keypoints", "", [{"frame": frame.frame}])]

    record = database.frame_records.frame_record(video.id, 0.34, computed)
    assert (record["seconds"], record["index"], record["run"]) == (0.333, 5, "r1")
    assert record["picture_url"] == f"/api/videos/{video.id}/analysis/frames/r1/5.jpg"
    sections = {}
    for section in record["sections"]:
        sections.setdefault(section["table"], section)
    assert sections["videos"]["rows"][0]["name"] == "class.mp4" and sections["videos"]["database"] == "manager.sqlite3"
    assert sections["analysis"]["rows"][0]["fps"] == 15.0
    [frame] = sections["frames"]["rows"]
    assert frame["keypoints"] == POINTS and frame["box_x2"] == 9 and sections["frames"]["key"] == ["video_id", "frame"]
    pictures = sections["pictures"]
    assert pictures["database"] == "media.sqlite3" and {(r["kind"], r["frame"]) for r in pictures["rows"]} == {
        ("thumbnail", 0), ("frame", 5)}  # fmt: skip
    assert all("data" not in row and row["data_bytes"] > 0 for row in pictures["rows"])  # bytes: size only
    assert sections["movements"]["rows"][0]["step"] == "plié"  # the step being performed at 0.333 s
    assert sections["comments"]["rows"][0]["message"] == "Knee straight"
    assert sections["evaluation"]["rows"] == [{"frame": 5}]
    assert sections["video_notes"]["rows"][0]["text"] == "Shoulders down"
    assert [c["text"] for c in sections["video_captions"]["rows"][0]["data"]["captions"]] == ["Lift"]


def test_info_tables_and_frame_record_commands(tmp_path, capsys):
    video = analysed(Database(tmp_path))
    assert main(["--data-dir", str(tmp_path), "info"]) == 0
    out = capsys.readouterr().out
    assert "frames                       30 rows" in out and "media.sqlite3" in out
    assert main(["--data-dir", str(tmp_path), "tables"]) == 0
    assert "manager.sqlite3 · video_notes (1 rows): text notes on moments of a video" in capsys.readouterr().out
    assert main(["--data-dir", str(tmp_path), "frame-record", video.id, "0.33", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["index"] == 5
    assert main(["--data-dir", str(tmp_path), "frame-record", "nope", "1"]) == 1


def test_backup_and_check(tmp_path, capsys):
    data = tmp_path / "data"
    database = Database(data)
    video = analysed(database)
    gone = add_video(database, "deleted.mp4")
    database.notes.save(gone.id, 1.0, "left behind")
    database.media.put_sound(gone.id, "original", b"flac")
    database.videos.delete(gone.id)
    assert main(["--data-dir", str(data), "check"]) == 1  # the deleted video's note and sound are still there
    out = capsys.readouterr().out
    assert "integrity ok" in out and "video_notes: 1 video(s) deleted" in out
    assert main(["--data-dir", str(data), "check", "--fix"]) == 0
    assert database.notes.list(gone.id) == [] and database.media.sound(gone.id, "original") is None
    assert database.notes.list(video.id)  # the others are kept
    assert main(["--data-dir", str(data), "backup", str(tmp_path / "copy"), "--with-files"]) == 0
    with sqlite3.connect(tmp_path / "copy" / "manager.sqlite3") as copy:
        assert copy.execute("SELECT COUNT(*) FROM frames").fetchone()[0] == 30
    assert (tmp_path / "copy" / "media.sqlite3").exists() and (tmp_path / "copy" / "videos" / video.file).exists()
