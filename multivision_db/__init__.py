"""MultiVision DB manager: saving, editing and managing the data of the MultiVision AI Manager.

Every table lives here, each behind a store class (the application never writes SQL), and
each fact is stored once (what can be computed from it is computed when read):

    Database(data_dir)          opens them all on one data folder (upgrading an older one)
    .videos                     the video library (``videos``; thumbnails in the media store)
    .analyses                   each video's analysis: ``analysis``, ``frames``, ``movements``, ``comments``
    .media                      the blobs: ``pictures`` (thumbnails, frames' pictures), ``sounds``;
                                SQLite now, Azure Blob Storage later
    .history                    picture analyses, live sessions, keypoint adjustments (other media)
    .notes / .captions          notes on moments, caption tracks
    .audio_states               the sound of each video (``video_audio``)
    .snapshots                  frames kept from the studio
    .usage                      the history of module calls
    .documents(kind)            prompts, workflows, pipelines, agent systems, flows
    .frame_records              everything stored about one frame, table by table
    .rows                       raw editing: one column of one row, as given (keys refused)

``multivision-db`` (``cli.py``) manages the data from a terminal.
"""

from __future__ import annotations

from pathlib import Path

from multivision_db.analysis import Analysis, AnalysisResult, AnalysisStore, Comment, Frame, Movement
from multivision_db.audio import AudioState, AudioStates
from multivision_db.captions import CaptionStore
from multivision_db.core import MAIN_DATABASE, RecordNotFoundError, new_id
from multivision_db.documents import DocumentStore
from multivision_db.editing import EditError, RowEditor
from multivision_db.frame_record import FrameRecords, Section
from multivision_db.history import HistoryStore, KeypointAdjustment
from multivision_db.library import LibraryVideo, VideoStore
from multivision_db.media import DATABASE_FILE, DatabaseMediaStore, MediaStore, create_media_store
from multivision_db.notes import VideoNote, VideoNotes
from multivision_db.snapshots import InvalidSnapshotError, Snapshot, SnapshotInfo, SnapshotLibrary
from multivision_db.upgrade import upgrade
from multivision_db.usage import ModuleCall, UsageHistory

__version__ = "0.2.0"

__all__ = [
    "DATABASE_FILE", "MAIN_DATABASE", "Analysis", "AnalysisResult", "AnalysisStore", "AudioState", "AudioStates",
    "CaptionStore", "Comment", "Database", "DatabaseMediaStore", "DocumentStore", "EditError", "Frame", "FrameRecords",
    "HistoryStore", "InvalidSnapshotError", "KeypointAdjustment", "LibraryVideo", "MediaStore", "ModuleCall",
    "Movement", "RecordNotFoundError", "RowEditor", "Section", "Snapshot", "SnapshotInfo", "SnapshotLibrary",
    "UsageHistory", "VideoNote", "VideoNotes", "VideoStore", "create_media_store", "new_id",
]  # fmt: skip


class Database:
    """Every store, on one data folder: ``<data_dir>/manager.sqlite3`` (the tables), the video,
    snapshot and history files beside it, and the media store (by default
    ``<data_dir>/media.sqlite3``). An older data folder is upgraded when it is opened
    (``upgraded`` says what was done)."""

    def __init__(self, data_dir: Path, media: MediaStore | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.media = media or DatabaseMediaStore(self.data_dir / DATABASE_FILE)
        self.history = HistoryStore(self.data_dir)
        self.path = self.history.database_path
        self.videos = VideoStore(self.data_dir, self.path, self.media)
        self.analyses = AnalysisStore(self.path)
        self.notes = VideoNotes(self.path)
        self.captions = CaptionStore(self.path)
        self.audio_states = AudioStates(self.path)
        self.snapshots = SnapshotLibrary(self.data_dir, self.path)
        self.usage = UsageHistory(self.data_dir, self.path)
        self.frame_records = FrameRecords(self.path, self.videos, self.analyses, self.media)
        self.rows = RowEditor(self.path)
        self.upgraded = upgrade(self.data_dir, self.path, self.media)

    def documents(self, kind: str) -> DocumentStore:
        """The saved documents of one kind: prompt, workflow, pipeline, agent_system, flow."""
        return DocumentStore(self.path, kind)
