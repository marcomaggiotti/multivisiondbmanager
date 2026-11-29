"""Each store: what it saves, edits and finds again."""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image

from multivision_db import (
    AnalysisRecord,
    AudioState,
    Database,
    InvalidSnapshotError,
    KeypointAdjustment,
    LibraryVideo,
    RecordNotFoundError,
    SnapshotInfo,
    TrackFrame,
)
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
    assert database.videos.thumbnail_path(video.id).read_bytes() == b"\xff\xd8thumb"
    assert video.media_key == "Class.MOV|1234" and video.to_api()["url"] == f"/api/videos/{video.id}/file"
    renamed = database.videos.update(video.id, name="Lesson 1.avi", notes="pliés")
    assert renamed.name == "Lesson 1.MOV" and renamed.notes == "pliés"  # the extension is kept
    assert [item.id for item in database.videos.list()] == [video.id]
    database.videos.delete(video.id)
    assert not (database.videos.folder / video.file).exists()
    with pytest.raises(RecordNotFoundError):
        database.videos.get(video.id)


def test_analysis_and_sound_states(database):
    assert database.analysis_states.get("v1") is None
    database.analysis_states.save(AnalysisRecord("v1", "running", 0.4, 60, settings={"fps": 15.0}))
    record = database.analysis_states.get("v1")
    assert (record.status, record.progress, record.settings) == ("running", 0.4, {"fps": 15.0})
    assert list(database.analysis_states.all()) == ["v1"]
    database.analysis_states.delete("v1")
    assert database.analysis_states.all() == {}
    database.audio_states.save(AudioState("v1", "done", report={"notes": ["cleaned"]}))
    assert database.audio_states.get("v1").report == {"notes": ["cleaned"]}
    database.audio_states.delete("v1")
    assert database.audio_states.get("v1") is None


def test_keypoint_tracks_replace_the_span_analysed_again(database):
    tracks = database.keypoint_tracks
    tracks.save(
        "class.mp4|1", [TrackFrame(t / 10, POINTS, None, {"width": 640, "height": 480}, None) for t in range(10)]
    )
    assert tracks.count("class.mp4|1") == 10
    tracks.save("class.mp4|1", [TrackFrame(0.25, POINTS, None, None, "plié", adjusted=True)])  # one moment, again
    assert [frame.source_time for frame in tracks.frames("class.mp4|1", 0.2, 0.3)] == [0.2, 0.25, 0.3]
    assert tracks.rename("class.mp4|1", "lesson.mp4|1") == 11 and tracks.counts() == {"lesson.mp4|1": 11}
    assert tracks.delete("lesson.mp4|1") == 11


def test_history_sessions_and_adjustments(database):
    history = database.history
    analysis_id = history.save_analysis({"fused": [{"step": "arabesque"}]}, [Image.new("RGB", (3000, 1000))], "Pose")
    assert history.list_analyses()[0]["top"] == "arabesque"
    with Image.open(history.analysis_picture(analysis_id, 0)) as stored:
        assert max(stored.size) == 1600  # stored resized
    session_id = history.save_session({"duration_s": 4, "frames": 60, "counts": {"plié": 2}}, "Class")
    history.rename_session(session_id, "Morning class")
    assert history.list_sessions()[0]["title"] == "Morning class" and history.get_session(session_id)["frames"] == 60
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
    assert database.rows.key_columns("video_keypoints") == ["media_key", "source_time"]
