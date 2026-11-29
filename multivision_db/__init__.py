"""MultiVision DB manager: saving, editing and managing the data of the MultiVision AI Manager.

Every table lives here, each behind a store class (the application never writes SQL):

    Database(data_dir)          opens them all on one data folder
    .videos                     the video library (``videos``)
    .analysis_states            each video's background analysis (``video_analyses``)
    .keypoint_tracks            keypoints at each analysed moment (``video_keypoints``)
    .history                    picture analyses, live sessions, keypoint adjustments
    .notes / .captions          notes on moments, caption tracks
    .audio_states               the sound of each video (``video_audio``)
    .snapshots                  frames kept from the studio
    .usage                      the history of module calls
    .documents(kind)            prompts, workflows, pipelines, agent systems, flows
    .pictures                   the blob store: SQLite now, Azure Blob Storage later
    .frame_records              everything stored about one frame, table by table
    .rows                       raw editing: one column of one row, as given (keys refused)

``multivision-db`` (``cli.py``) manages the data from a terminal: what it holds, its
tables, a frame's record, moving the pictures to Azure, backups, checks and clean-ups.
"""

from __future__ import annotations

from pathlib import Path

from multivision_db.captions import CaptionStore
from multivision_db.core import MAIN_DATABASE, RecordNotFoundError, new_id
from multivision_db.documents import DocumentStore
from multivision_db.editing import EditError, RowEditor
from multivision_db.frame_record import FrameRecords, Section
from multivision_db.history import HistoryStore, KeypointAdjustment
from multivision_db.keypoints import KeypointTrackStore, TrackFrame
from multivision_db.library import LibraryVideo, VideoStore
from multivision_db.notes import VideoNote, VideoNotes
from multivision_db.pictures import DATABASE_FILE, DatabasePictureStore, PictureStore, create_picture_store
from multivision_db.snapshots import InvalidSnapshotError, Snapshot, SnapshotInfo, SnapshotLibrary
from multivision_db.states import AnalysisRecord, AnalysisStates, AudioState, AudioStates
from multivision_db.usage import ModuleCall, UsageHistory

__version__ = "0.1.0"

__all__ = [
    "MAIN_DATABASE", "DATABASE_FILE", "AnalysisRecord", "AnalysisStates", "AudioState", "AudioStates", "CaptionStore",
    "Database", "DatabasePictureStore", "DocumentStore",
    "EditError", "RowEditor", "FrameRecords", "HistoryStore", "InvalidSnapshotError",
    "KeypointAdjustment", "KeypointTrackStore", "LibraryVideo", "ModuleCall", "PictureStore", "RecordNotFoundError",
    "Section", "Snapshot", "SnapshotInfo", "SnapshotLibrary", "TrackFrame", "UsageHistory", "VideoNote", "VideoNotes",
    "VideoStore", "create_picture_store", "new_id",
]  # fmt: skip


class Database:
    """Every store, on one data folder: ``<data_dir>/manager.sqlite3`` (the tables), the
    video, snapshot and history files beside it, and the picture store (by default
    ``<data_dir>/pictures.sqlite3``)."""

    def __init__(self, data_dir: Path, pictures: PictureStore | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.history = HistoryStore(self.data_dir)
        self.path = self.history.database_path
        self.videos = VideoStore(self.data_dir, self.path)
        self.analysis_states = AnalysisStates(self.path)
        self.keypoint_tracks = KeypointTrackStore(self.path)
        self.notes = VideoNotes(self.path)
        self.captions = CaptionStore(self.path)
        self.audio_states = AudioStates(self.path)
        self.snapshots = SnapshotLibrary(self.data_dir, self.path)
        self.usage = UsageHistory(self.data_dir, self.path)
        self.pictures = pictures or DatabasePictureStore(self.data_dir / DATABASE_FILE)
        self.frame_records = FrameRecords(self.path, self.videos, self.pictures)
        self.rows = RowEditor(self.path)

    def documents(self, kind: str) -> DocumentStore:
        """The saved documents of one kind: prompt, workflow, pipeline, agent_system, flow."""
        return DocumentStore(self.path, kind)
