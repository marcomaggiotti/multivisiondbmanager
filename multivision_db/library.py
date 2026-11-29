"""The video library: videos uploaded (or cut, or made) once, then chosen anywhere in the app.

    <data_dir>/videos/<id>.<ext>        the video file
    table ``videos``                    the records
    media store, pictures               its thumbnail (kind "thumbnail")

Reading the video (its duration, size, a thumbnail) is the application's job: it moves the
file to ``reserve``'s path, probes it, then ``insert``s the record with its thumbnail.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from multivision_db.core import RecordNotFoundError, SqliteStore, new_id
from multivision_db.media import THUMBNAIL, MediaStore

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS videos ("
    "id TEXT PRIMARY KEY, name TEXT, file TEXT, size INTEGER, duration REAL, width INTEGER, height INTEGER, "
    "created REAL, source TEXT, parent_id TEXT, notes TEXT)"
)
COLUMNS = "id, name, file, size, duration, width, height, created, source, parent_id, notes"


@dataclass(frozen=True)
class LibraryVideo:
    id: str
    name: str
    file: str  # file name in the library folder
    size: int
    duration: float
    width: int
    height: int
    created: float
    source: str  # "upload", "cut", "comparison" or "annotated"
    parent_id: str | None  # the video it was cut (or made) from
    notes: str

    @property
    def media_key(self) -> str:
        """Same key as a file chosen in the browser: keypoint adjustments follow the video."""
        return f"{self.name}|{self.size}"

    def to_api(self) -> dict:
        return {
            **asdict(self),
            "media_key": self.media_key,
            "url": f"/api/videos/{self.id}/file",
            "thumbnail_url": f"/api/videos/{self.id}/thumbnail",
        }


class VideoStore(SqliteStore):
    SCHEMA = (SCHEMA,)

    def __init__(self, data_dir: Path, database_path: Path, media: MediaStore) -> None:
        self.folder = Path(data_dir) / "videos"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.media = media
        super().__init__(database_path)

    # --- adding -----------------------------------------------------------------------
    def reserve(self, name: str) -> tuple[str, Path]:
        """A new video's id and the path its file goes to (the extension of ``name`` kept)."""
        video_id = new_id()
        return video_id, self.folder / f"{video_id}{Path(name).suffix.lower() or '.mp4'}"

    def insert(self, video: LibraryVideo, thumbnail: bytes | None = None) -> LibraryVideo:
        """Record a video whose file is in place (at ``reserve``'s path)."""
        if thumbnail is not None:
            self.media.put_picture(video.id, THUMBNAIL, 0, thumbnail)
        with self._connect() as connection:
            connection.execute(f"INSERT INTO videos ({COLUMNS}) VALUES ({', '.join('?' * 11)})", astuple(video))
        return video

    # --- reading and editing ----------------------------------------------------------
    def list(self) -> list[LibraryVideo]:
        with self._connect() as connection:
            rows = connection.execute(f"SELECT {COLUMNS} FROM videos ORDER BY created DESC").fetchall()
        return [LibraryVideo(*row) for row in rows]

    def get(self, video_id: str) -> LibraryVideo:
        with self._connect() as connection:
            row = connection.execute(f"SELECT {COLUMNS} FROM videos WHERE id = ?", (video_id,)).fetchone()
        if row is None:
            raise RecordNotFoundError(f"video {video_id!r} not found")
        return LibraryVideo(*row)

    def update(self, video_id: str, name: str | None = None, notes: str | None = None) -> LibraryVideo:
        """Rename (the extension is kept) or annotate a video."""
        video = self.get(video_id)
        if name is not None:
            stem = Path(name).stem.strip() or Path(video.name).stem
            name = f"{stem}{Path(video.name).suffix}"
        with self._connect() as connection:
            connection.execute(
                "UPDATE videos SET name = ?, notes = ? WHERE id = ?",
                (name if name is not None else video.name, notes if notes is not None else video.notes, video_id),
            )
        return self.get(video_id)

    def delete(self, video_id: str) -> None:
        video = self.get(video_id)
        (self.folder / video.file).unlink(missing_ok=True)
        self.media.delete_pictures(video.id)  # its thumbnail and its frames' pictures
        with self._connect() as connection:
            connection.execute("DELETE FROM videos WHERE id = ?", (video_id,))

    def file_path(self, video_id: str) -> Path:
        return self.folder / self.get(video_id).file

    def thumbnail(self, video_id: str) -> bytes | None:
        return self.media.picture(self.get(video_id).id, THUMBNAIL, 0)


def astuple(video: LibraryVideo) -> tuple:
    return tuple(asdict(video).values())
