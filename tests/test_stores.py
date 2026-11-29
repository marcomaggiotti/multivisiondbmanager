"""Each store: what it saves, edits and finds again."""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image

from multivision_db import (
    Analysis,
    AnalysisResult,
    AudioState,
    Comment,
    Database,
    Frame,
    InvalidSnapshotError,
    KeypointAdjustment,
    LibraryVideo,
    Movement,
    RecordNotFoundError,
    SnapshotInfo,
)
from multivision_db.media import FRAME
from multivision_db.usage import ModuleCall

POINTS = [[100.0 + i, 200.0 + i, 0.9] for i in range(17)]


@pytest.fixture
def database(tmp_path):
    return Database(tmp_path)


def add_video(database: Database, name: str = "class.mp4", parent: str | None = None) -> LibraryVideo:
    video_id, path = database.videos.reserve(name)
    path.write_bytes(b"\x00" * 1234)
    video = LibraryVideo(video_id, name, path.name, 1234, 10.0, 640, 480, time.time(), "upload", parent, "")
    return database.videos.insert(video, thumbnail=b"\xff\xd8thumb")


def jpeg(width=8, height=6) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(buffer, format="JPEG")
    return buffer.getvalue()


def test_the_video_library(database):
    video = add_video(database, "Class.MOV")
    assert video.file.endswith(".mov") and database.videos.file_path(video.id).read_bytes() == b"\x00" * 1234
    assert database.videos.thumbnail(video.id) == b"\xff\xd8thumb"  # in the media store, not a file
    assert not (database.videos.folder / f"{video.id}.jpg").exists()
    assert video.media_key == "Class.MOV|1234" and video.to_api()["url"] == f"/api/videos/{video.id}/file"
    renamed = database.videos.update(video.id, name="Lesson 1.avi", notes="pliés")
    assert renamed.name == "Lesson 1.MOV" and renamed.notes == "pliés"  # the extension is kept
    assert [item.id for item in database.videos.list()] == [video.id]
    database.media.put_picture(video.id, FRAME, 0, b"\xff\xd8frame")
    database.videos.delete(video.id)
    assert list(database.media.items(video.id)) == []  # its thumbnail and frames' pictures go with it
    assert not (database.videos.folder / video.file).exists()
    with pytest.raises(RecordNotFoundError):
        database.videos.get(video.id)


def test_an_analysis_in_its_tables(database):
    analyses = database.analyses
    assert analyses.get("v1") is None
    analyses.save(Analysis("v1", "run1", "running", fps=15.0, width=640, height=480, hold=4))
    analyses.set_progress("v1", 0.4)
    assert (analyses.get("v1").progress, analyses.get("v1").settings["hold"]) == (0.4, 4)
    frames = [Frame(i, i / 15, 1, 0.9, {"x1": 1, "y1": 2, "x2": 3, "y2": 4}, POINTS, motion=0.01) for i in range(30)]
    frames[3] = Frame(3, 0.2, 0)  # no dancer
    movements = [Movement(0.4, 1.2, "plié", 0.9)]
    comments = [Comment(0.8, "left_leg", "warn", "Knee straight", 160, ">= 170")]
    analyses.replace_result("v1", AnalysisResult(frames, movements, comments))
    assert [f.frame for f in analyses.frames("v1", 0.5, 0.7)] == [8, 9, 10] and analyses.counts() == {"v1": 30}
    assert analyses.frame("v1", 3).keypoints is None
    assert analyses.frame("v1", 1).box == {"x1": 1, "y1": 2, "x2": 3, "y2": 4}
    assert analyses.frame_near("v1", 0.34, 0.04).frame == 5 and analyses.frame_near("v1", 9.0, 0.04) is None
    assert analyses.movements("v1")[0].step == "plié" and analyses.comments("v1")[0].value == 160
    # a correction keeps YOLO's keypoints once; undoing it brings them back
    moved = [[x + 5, y, c] for x, y, c in POINTS]
    analyses.correct("v1", 2, moved)
    corrected = analyses.correct("v1", 2, [[x + 9, y, c] for x, y, c in POINTS])
    assert corrected.corrected and corrected.detected_keypoints == POINTS and corrected.keypoints[0][0] == 109
    assert [f.frame for f in analyses.corrected("v1")] == [2]
    assert analyses.restore("v1", 2).keypoints == POINTS and not analyses.frame("v1", 2).corrected
    assert analyses.correct("v1", 3, POINTS).detected_keypoints == []  # YOLO saw no dancer there
    assert analyses.restore("v1", 3).keypoints is None
    # a new analysis replaces the frames, movements and comments
    analyses.replace_result("v1", AnalysisResult([Frame(0, 0.0)]))
    assert analyses.counts() == {"v1": 1} and analyses.movements("v1") == [] and analyses.comments("v1") == []
    analyses.delete("v1")
    assert analyses.get("v1") is None and analyses.frames("v1") == []
    database.audio_states.save(AudioState("v1", "done", report={"notes": ["cleaned"]}))
    assert database.audio_states.get("v1").report == {"notes": ["cleaned"]}
    database.audio_states.delete("v1")
    assert database.audio_states.get("v1") is None


def test_history_sessions_and_adjustments(database):
    history = database.history
    analysis_id = history.save_analysis({"fused": [{"step": "arabesque"}]}, [Image.new("RGB", (3000, 1000))], "Pose")
    assert history.list_analyses()[0]["top"] == "arabesque" and history.list_analyses()[0]["frames"] == 1
    with Image.open(history.analysis_picture(analysis_id, 0)) as stored:
        assert max(stored.size) == 1600  # stored resized
    events = [{"step": "plié", "start": 0, "end": 1}, {"step": "plié", "start": 2, "end": 3}]
    session_id = history.save_session({"duration_s": 4, "frames": 60, "counts": {"plié": 9}, "events": events}, "Class")
    history.rename_session(session_id, "Morning class")
    session = history.get_session(session_id)
    assert history.list_sessions()[0]["title"] == "Morning class" and session["frames"] == 60
    assert session["counts"] == {"plié": 2} and history.list_sessions()[0]["counts"] == {"plié": 2}  # from the events
    import sqlite3

    with sqlite3.connect(database.path) as connection:
        stored = connection.execute("SELECT data FROM live_sessions").fetchone()[0]
    assert "counts" not in stored and "duration_s" not in stored  # each value once
    adjustment = KeypointAdjustment("class.mp4|1", 1.2345, POINTS, {"x1": 0, "y1": 0, "x2": 1, "y2": 1}, {"width": 320})
    history.save_adjustment(adjustment)
    [saved] = history.list_adjustments("class.mp4|1")
    assert saved.source_time == 1.234 and saved.as_detection()["keypoints"][0] == [100.0, 200.0, 0.9]
    assert history.rename_adjustments("class.mp4|1", "lesson.mp4|1") == 1
    history.delete_adjustment("lesson.mp4|1", 1.234)
    with pytest.raises(RecordNotFoundError):
        history.delete_session("nope")


def test_notes_and_captions(database):
    notes = database.notes
    assert notes.save("v1", 2.0004, "  Shoulders down  ").text == "Shoulders down"
    assert notes.save("v1", 2.0, "") is None and notes.list("v1") == []  # an empty text removes it
    notes.save("v1", 3.0, "Long neck")
    assert notes.delete_video("v1") == 1
    track = {
        "anticipation": 2.0,
        "captions": [{"start": 1, "end": 2, "text": "Right leg moves", "limbs": ["right_leg"]}],
    }
    database.captions.save("v1", track)
    assert database.captions.get("v1") == track
    database.captions.delete("v1")
    assert database.captions.get("v1") is None


def test_snapshots(database):
    snapshot = database.snapshots.add(jpeg(), SnapshotInfo("frame.png", "class.mp4|1", 2.5, "plié", ["knees"]))
    assert (snapshot.width, snapshot.height, snapshot.video_name) == (8, 6, "class.mp4")
    assert database.snapshots.update_notes(snapshot.id, "good turnout").notes == "good turnout"
    assert database.snapshots.image_path(snapshot.id).exists()
    with pytest.raises(InvalidSnapshotError):
        database.snapshots.add(b"not a picture", SnapshotInfo())
    database.snapshots.delete(snapshot.id)
    assert database.snapshots.list() == []


def test_documents_and_usage(database):
    prompts = database.documents("prompt")
    saved = prompts.save({"name": "Explain", "text": "Which step?"})
    assert prompts.get(saved["id"])["text"] == "Which step?" and database.documents("workflow").list() == []
    prompts.save({"name": "Explain again", "text": "?"}, saved["id"])
    assert [item["name"] for item in prompts.list()] == ["Explain again"]
    prompts.delete(saved["id"])
    call = database.usage.add(ModuleCall("yolo", "/v1/detect", "POST", "Analysis", True, 200, 12.0, "1 person"), b"jpg")
    assert database.usage.picture_path(call.id).read_bytes() == b"jpg"
    found, total = database.usage.search(module="yolo")
    assert total == 1 and found[0].summary == "1 person"
    assert database.usage.stats()["modules"]["yolo"]["calls"] == 1 and database.usage.clear() == 1


def test_raw_editing_of_a_row(database):
    from multivision_db import EditError

    video = add_video(database)
    row = database.rows.update("videos", {"id": video.id}, "duration", "12.5")
    assert row["duration"] == 12.5 and database.videos.get(video.id).duration == 12.5
    database.captions.save(video.id, {"captions": []})
    row = database.rows.update("video_captions", {"video_id": video.id}, "data", {"captions": [], "anticipation": 1})
    assert row["data"]["anticipation"] == 1  # stored as JSON, read back decoded
    assert database.rows.update("videos", {"id": video.id}, "parent_id", None)["parent_id"] is None
    with pytest.raises(EditError, match="identifies the row"):
        database.rows.update("videos", {"id": video.id}, "id", "x")
    with pytest.raises(EditError, match="number"):
        database.rows.update("videos", {"id": video.id}, "width", "wide")
    with pytest.raises(EditError, match="cannot be edited"):
        database.rows.update("pictures", {"key": "k"}, "size", 1)
    with pytest.raises(RecordNotFoundError):
        database.rows.update("videos", {"id": "nope"}, "notes", "x")
    assert database.rows.key_columns("frames") == ["video_id", "frame"]
