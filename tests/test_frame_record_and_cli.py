"""A frame's record across the tables, and the command line that manages the data."""

from __future__ import annotations

import json
import sqlite3

from multivision_db import Database, Section, TrackFrame
from multivision_db.cli import main
from multivision_db.pictures import JSON, analysis_key, audio_key, frame_key
from tests.test_stores import POINTS, add_video


def analysed(database: Database):
    video = add_video(database)
    frames = [{"index": i, "source_time": round(i / 15, 3), "dancer": {"keypoints": POINTS}} for i in range(30)]
    database.pictures.put(
        analysis_key(video.id), json.dumps({"run": "r1", "fps": 15.0, "frames": frames}).encode(), JSON
    )
    database.pictures.put(frame_key(video.id, "r1", 5), b"\xff\xd8five")
    database.keypoint_tracks.save(video.media_key, [TrackFrame(0.333, POINTS, None, None, "plié", session_id="s1")])
    database.history.save_session({"id": "s1", "frames": 30})
    database.notes.save(video.id, 0.333, "Shoulders down")
    database.captions.save(video.id, {"anticipation": 2, "captions": [
        {"start": 1.0, "end": 2.0, "text": "Lift", "limbs": ["right_leg"]},  # shown from -1 s: now
        {"start": 5.0, "end": 6.0, "text": "Later", "limbs": ["left_leg"]},
    ]})  # fmt: skip
    return video


def test_the_frame_record(tmp_path):
    database = Database(tmp_path)
    video = analysed(database)
    computed = lambda analysis, position, time: [Section("computed", "limb movement", "speeds", "", [{"p": position}])]  # noqa: E731
    record = database.frame_records.frame_record(video.id, 0.34, computed)
    assert (record["seconds"], record["index"], record["run"]) == (0.333, 5, "r1")
    sections = {}
    for section in record["sections"]:
        sections.setdefault(section["table"], section)
    assert sections["videos"]["rows"][0]["name"] == "class.mp4" and sections["videos"]["database"] == "manager.sqlite3"
    assert sorted(row["key"] for row in sections["pictures"]["rows"]) == [
        analysis_key(video.id),
        frame_key(video.id, "r1", 5),
    ]
    assert all("data" not in row for row in sections["pictures"]["rows"])  # the bytes: their size only
    assert sections["video_keypoints"]["rows"][0]["keypoints"] == POINTS  # JSON decoded
    assert sections["video_notes"]["rows"][0]["text"] == "Shoulders down"
    assert [c["text"] for c in sections["video_captions"]["rows"][0]["data"]["captions"]] == ["Lift"]
    assert sections["limb movement"]["rows"] == [{"p": 5}] and sections["live_sessions"]["rows"][0]["frames"] == 30


def test_info_tables_and_frame_record_commands(tmp_path, capsys):
    video = analysed(Database(tmp_path))
    assert main(["--data-dir", str(tmp_path), "info"]) == 0
    out = capsys.readouterr().out
    assert "videos" in out and "pictures: database pictures.sqlite3" in out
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
    database.pictures.put(audio_key(gone.id, "original"), b"flac")
    database.videos.delete(gone.id)
    assert main(["--data-dir", str(data), "check"]) == 1  # the deleted video's note and sound are still there
    out = capsys.readouterr().out
    assert "integrity ok" in out and "video_notes: 1 row(s) of deleted videos" in out
    assert main(["--data-dir", str(data), "check", "--fix"]) == 0
    assert database.notes.list(gone.id) == [] and database.pictures.get(audio_key(gone.id, "original")) is None
    assert database.notes.list(video.id)  # the others are kept
    assert main(["--data-dir", str(data), "backup", str(tmp_path / "copy"), "--with-files"]) == 0
    with sqlite3.connect(tmp_path / "copy" / "manager.sqlite3") as copy:
        assert copy.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 1
    assert (tmp_path / "copy" / "pictures.sqlite3").exists() and (tmp_path / "copy" / "videos" / video.file).exists()
