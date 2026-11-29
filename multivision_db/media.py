"""The media store: the pictures and the sounds of the library videos, as blobs.

    pictures    video_id, kind, frame, the JPEG:  kind "thumbnail" (frame 0) or "frame" (the
                analysed picture of frame ``frame``, the one its keypoints are placed on)
    sounds      video_id, version, the FLAC:  version "original" (extracted) or "cleaned"

Two stores implement the same interface, so the application does not know which one is used:

    DatabaseMediaStore      a SQLite database (``<data>/media.sqlite3``): the default
    AzureBlobMediaStore     an Azure Blob Storage container, for the cloud

``MANAGER_MEDIA_STORE`` chooses one (``database`` or ``azure``). Moving to Azure is a copy of
every item, then a switch of that setting:

    multivision-db media migrate --to azure      # copies database -> Azure
    MANAGER_MEDIA_STORE=azure                    # then use Azure

The Azure store needs ``pip install multivision-db[azure]`` and
``MANAGER_AZURE_STORAGE_CONNECTION_STRING`` (the storage account's Access keys).
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

JPEG, FLAC = "image/jpeg", "audio/flac"
THUMBNAIL, FRAME = "thumbnail", "frame"
DATABASE_FILE = "media.sqlite3"
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS pictures ("
    "video_id TEXT NOT NULL, kind TEXT NOT NULL, frame INTEGER NOT NULL, created REAL NOT NULL, data BLOB NOT NULL, "
    "PRIMARY KEY (video_id, kind, frame))",
    "CREATE TABLE IF NOT EXISTS sounds ("
    "video_id TEXT NOT NULL, version TEXT NOT NULL, created REAL NOT NULL, data BLOB NOT NULL, "
    "PRIMARY KEY (video_id, version))",
)
MIGRATION_REPORT_EVERY = 500


class MediaStoreError(RuntimeError):
    """The store is not configured or cannot be reached."""


@dataclass(frozen=True)
class MediaItem:
    """One stored item, without its bytes: ``table`` is "pictures" or "sounds"; ``name`` is the
    picture's kind or the sound's version; ``frame`` is 0 for thumbnails and sounds."""

    table: str
    video_id: str
    name: str
    frame: int
    size: int


class MediaStore(Protocol):
    name: str

    def put_picture(self, video_id: str, kind: str, frame: int, data: bytes) -> None: ...
    def picture(self, video_id: str, kind: str, frame: int) -> bytes | None: ...
    def delete_pictures(self, video_id: str, kind: str | None = None) -> int: ...
    def put_sound(self, video_id: str, version: str, data: bytes) -> None: ...
    def sound(self, video_id: str, version: str) -> bytes | None: ...
    def delete_sounds(self, video_id: str) -> int: ...
    def items(self, video_id: str | None = None) -> Iterator[MediaItem]: ...


def _name(video_id: str) -> str:
    return Path(video_id).name  # no path traversal in blob names


# --- SQLite ---------------------------------------------------------------------------
class DatabaseMediaStore:
    """The blobs in two SQLite tables (WAL: the app reads while the analysis writes)."""

    name = "database"

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            for statement in SCHEMA:
                connection.execute(statement)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=30)

    def put_picture(self, video_id: str, kind: str, frame: int, data: bytes) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO pictures VALUES (?, ?, ?, ?, ?)",
                (video_id, kind, int(frame), time.time(), data),
            )

    def picture(self, video_id: str, kind: str, frame: int) -> bytes | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT data FROM pictures WHERE video_id = ? AND kind = ? AND frame = ?", (video_id, kind, int(frame))
            ).fetchone()
        return row[0] if row else None

    def delete_pictures(self, video_id: str, kind: str | None = None) -> int:
        with self._connect() as connection:
            if kind is None:
                return connection.execute("DELETE FROM pictures WHERE video_id = ?", (video_id,)).rowcount
            return connection.execute("DELETE FROM pictures WHERE video_id = ? AND kind = ?", (video_id, kind)).rowcount

    def put_sound(self, video_id: str, version: str, data: bytes) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO sounds VALUES (?, ?, ?, ?)", (video_id, version, time.time(), data)
            )

    def sound(self, video_id: str, version: str) -> bytes | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT data FROM sounds WHERE video_id = ? AND version = ?", (video_id, version)
            ).fetchone()
        return row[0] if row else None

    def delete_sounds(self, video_id: str) -> int:
        with self._connect() as connection:
            return connection.execute("DELETE FROM sounds WHERE video_id = ?", (video_id,)).rowcount

    def items(self, video_id: str | None = None) -> Iterator[MediaItem]:
        where, values = ("WHERE video_id = ?", (video_id,)) if video_id else ("", ())
        with self._connect() as connection:
            pictures = connection.execute(
                f"SELECT video_id, kind, frame, length(data) FROM pictures {where} ORDER BY video_id, kind, frame",
                values,
            ).fetchall()
            sounds = connection.execute(
                f"SELECT video_id, version, 0, length(data) FROM sounds {where} ORDER BY video_id, version", values
            ).fetchall()
        for row in pictures:
            yield MediaItem("pictures", *row)
        for row in sounds:
            yield MediaItem("sounds", *row)


# --- Azure Blob Storage -------------------------------------------------------------------
class AzureBlobMediaStore:
    """The blobs in an Azure Blob Storage container, named ``pictures/<video>/<kind>/<frame>.jpg``
    and ``sounds/<video>/<version>.flac``.

    ``container`` is an ``azure.storage.blob.ContainerClient``; ``from_connection_string``
    builds it (and creates the container if needed). ``content_settings`` and ``not_found``
    are the SDK's ``ContentSettings`` and ``ResourceNotFoundError`` (passed in, so this
    module loads without the Azure SDK).
    """

    name = "azure"

    def __init__(self, container, content_settings, not_found: type[Exception]) -> None:
        self.container = container
        self.content_settings = content_settings
        self.not_found = not_found

    @classmethod
    def from_connection_string(cls, connection_string: str | None, container_name: str) -> AzureBlobMediaStore:
        if not connection_string:
            raise MediaStoreError(
                "Azure Blob Storage is not connected: set MANAGER_AZURE_STORAGE_CONNECTION_STRING "
                "(and install the azure extra: pip install multivision-db[azure])"
            )
        try:
            from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
            from azure.storage.blob import BlobServiceClient, ContentSettings
        except ImportError as error:
            raise MediaStoreError("the Azure SDK is not installed: pip install multivision-db[azure]") from error
        container = BlobServiceClient.from_connection_string(connection_string).get_container_client(container_name)
        try:
            container.create_container()
        except ResourceExistsError:
            pass
        return cls(container, ContentSettings, ResourceNotFoundError)

    @staticmethod
    def picture_blob(video_id: str, kind: str, frame: int) -> str:
        return f"pictures/{_name(video_id)}/{kind}/{int(frame)}.jpg"

    @staticmethod
    def sound_blob(video_id: str, version: str) -> str:
        return f"sounds/{_name(video_id)}/{version}.flac"

    def _put(self, name: str, data: bytes, content_type: str) -> None:
        self.container.upload_blob(name, data, overwrite=True, content_settings=self.content_settings(content_type))

    def _get(self, name: str) -> bytes | None:
        try:
            return self.container.download_blob(name).readall()
        except self.not_found:
            return None

    def _delete(self, prefix: str) -> int:
        names = [blob.name for blob in self.container.list_blobs(name_starts_with=prefix)]
        for name in names:
            self.container.delete_blob(name)
        return len(names)

    def put_picture(self, video_id: str, kind: str, frame: int, data: bytes) -> None:
        self._put(self.picture_blob(video_id, kind, frame), data, JPEG)

    def picture(self, video_id: str, kind: str, frame: int) -> bytes | None:
        return self._get(self.picture_blob(video_id, kind, frame))

    def delete_pictures(self, video_id: str, kind: str | None = None) -> int:
        return self._delete(f"pictures/{_name(video_id)}/" + (f"{kind}/" if kind else ""))

    def put_sound(self, video_id: str, version: str, data: bytes) -> None:
        self._put(self.sound_blob(video_id, version), data, FLAC)

    def sound(self, video_id: str, version: str) -> bytes | None:
        return self._get(self.sound_blob(video_id, version))

    def delete_sounds(self, video_id: str) -> int:
        return self._delete(f"sounds/{_name(video_id)}/")

    def items(self, video_id: str | None = None) -> Iterator[MediaItem]:
        for table in ("pictures", "sounds"):
            prefix = f"{table}/{_name(video_id)}/" if video_id else f"{table}/"
            for blob in self.container.list_blobs(name_starts_with=prefix):
                parts = blob.name.split("/")
                if table == "pictures" and len(parts) == 4:
                    yield MediaItem(table, parts[1], parts[2], int(parts[3].split(".")[0]), getattr(blob, "size", 0))
                elif table == "sounds" and len(parts) == 3:
                    yield MediaItem(table, parts[1], parts[2].split(".")[0], 0, getattr(blob, "size", 0))


# --- choosing and migrating ---------------------------------------------------------------
def create_media_store(
    kind: str,
    data_dir: Path,
    database: str | None = None,
    azure_connection_string: str | None = None,
    azure_container: str = "multivision-media",
) -> MediaStore:
    if kind == "database":
        return DatabaseMediaStore(Path(database) if database else Path(data_dir) / DATABASE_FILE)
    if kind == "azure":
        return AzureBlobMediaStore.from_connection_string(azure_connection_string, azure_container)
    raise MediaStoreError(f"unknown media store {kind!r}: use 'database' or 'azure'")


def migrate(source: MediaStore, target: MediaStore, report=None) -> int:
    """Copy every picture and sound of ``source`` to ``target``; returns how many."""
    copied = 0
    for item in list(source.items()):
        if item.table == "pictures":
            data = source.picture(item.video_id, item.name, item.frame)
            if data is not None:
                target.put_picture(item.video_id, item.name, item.frame, data)
        else:
            data = source.sound(item.video_id, item.name)
            if data is not None:
                target.put_sound(item.video_id, item.name, data)
        copied += data is not None
        if report and copied and copied % MIGRATION_REPORT_EVERY == 0:
            report(copied)
    return copied
