"""The media store: pictures and sounds, in a database now and in Azure Blob Storage later."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from multivision_db.cli import main
from multivision_db.media import (
    FRAME,
    THUMBNAIL,
    AzureBlobMediaStore,
    DatabaseMediaStore,
    MediaStoreError,
    create_media_store,
    migrate,
)


class NotFound(Exception):
    pass


@dataclass
class Settings:  # stands in for azure.storage.blob.ContentSettings
    content_type: str


class FakeContainer:
    """The few ContainerClient calls the store uses, in memory."""

    def __init__(self):
        self.blobs: dict[str, tuple[bytes, str]] = {}

    def upload_blob(self, name, data, overwrite, content_settings):
        assert overwrite
        self.blobs[name] = (data, content_settings.content_type)

    def download_blob(self, name):
        if name not in self.blobs:
            raise NotFound(name)
        data = self.blobs[name][0]
        return type("Download", (), {"readall": lambda self: data})()

    def list_blobs(self, name_starts_with=None):
        return [type("Item", (), {"name": name, "size": len(self.blobs[name][0])})()
                for name in sorted(self.blobs) if name.startswith(name_starts_with or "")]  # fmt: skip

    def delete_blob(self, name):
        del self.blobs[name]


def check_store(store):
    store.put_picture("v1", THUMBNAIL, 0, b"\xff\xd8thumb")
    store.put_picture("v1", FRAME, 0, b"\xff\xd8zero")
    store.put_picture("v1", FRAME, 1, b"\xff\xd8one")
    store.put_picture("v2", FRAME, 0, b"\xff\xd8other")
    store.put_sound("v1", "original", b"fLaC")
    assert store.picture("v1", FRAME, 1) == b"\xff\xd8one" and store.picture("v1", FRAME, 9) is None
    assert store.picture("v1", THUMBNAIL, 0) == b"\xff\xd8thumb" and store.sound("v1", "original") == b"fLaC"
    store.put_picture("v1", FRAME, 1, b"\xff\xd8new")  # replaced
    assert store.picture("v1", FRAME, 1) == b"\xff\xd8new"
    items = [(item.table, item.video_id, item.name, item.frame) for item in store.items("v1")]
    assert sorted(items) == [("pictures", "v1", FRAME, 0), ("pictures", "v1", FRAME, 1),
                             ("pictures", "v1", THUMBNAIL, 0), ("sounds", "v1", "original", 0)]  # fmt: skip
    assert store.delete_pictures("v1", FRAME) == 2 and store.picture("v1", THUMBNAIL, 0)  # the thumbnail is kept
    assert store.delete_pictures("v1") == 1 and store.delete_sounds("v1") == 1
    assert [item.video_id for item in store.items()] == ["v2"]


def test_database_store(tmp_path):
    check_store(DatabaseMediaStore(tmp_path / "media.sqlite3"))


def test_azure_store_against_a_fake_container():
    container = FakeContainer()
    check_store(AzureBlobMediaStore(container, Settings, NotFound))
    assert (
        list(container.blobs) == ["pictures/v2/frame/0.jpg"]
        and container.blobs["pictures/v2/frame/0.jpg"][1] == "image/jpeg"
    )


def test_azure_is_not_connected_yet(tmp_path):
    with pytest.raises(MediaStoreError, match="not connected"):
        create_media_store("azure", tmp_path)
    with pytest.raises(MediaStoreError, match="unknown"):
        create_media_store("s3", tmp_path)
    assert create_media_store("database", tmp_path).path == tmp_path / "media.sqlite3"


def test_migration_from_the_database_to_azure(tmp_path):
    database = DatabaseMediaStore(tmp_path / "media.sqlite3")
    for index in range(7):
        database.put_picture("v1", FRAME, index, bytes([0xFF, 0xD8, index]))
    database.put_sound("v1", "cleaned", b"fLaC")
    container = FakeContainer()
    reported = []
    assert migrate(database, AzureBlobMediaStore(container, Settings, NotFound), report=reported.append) == 8
    assert container.blobs["pictures/v1/frame/6.jpg"] == (bytes([0xFF, 0xD8, 6]), "image/jpeg")
    assert container.blobs["sounds/v1/cleaned.flac"] == (b"fLaC", "audio/flac")


def test_command_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MANAGER_DATA_DIR", str(tmp_path))
    DatabaseMediaStore(tmp_path / "media.sqlite3").put_picture("v", FRAME, 0, b"x")
    assert main(["media", "info"]) == 0 and "database media store: 1 items" in capsys.readouterr().out
    assert main(["media", "migrate", "--to", "azure"]) == 1  # Azure not connected yet
    assert "not connected" in capsys.readouterr().err
