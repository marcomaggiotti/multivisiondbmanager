"""``multivision-db``: manage the MultiVision data from a terminal.

    multivision-db info                         what each database and the media store hold
    multivision-db tables                       every table: its database, its use, its columns, its rows
    multivision-db frame-record VIDEO SECONDS   everything stored about one frame (--json: all of it)
    multivision-db media info                   the media store's pictures and sounds
    multivision-db media migrate --to azure     copy every picture and sound to another store
    multivision-db backup FOLDER                a consistent copy of the databases (--with-files: and the files)
    multivision-db check [--fix]                integrity, and what deleted videos left behind (--fix removes it)
    multivision-db upgrade                      bring an older data folder to this layout (done at every open)

Where the data is comes from the same settings as the manager's (flags override them):
``MANAGER_DATA_DIR`` (default ``data``), ``MANAGER_MEDIA_STORE`` (``database`` or ``azure``),
``MANAGER_MEDIA_DATABASE``, ``MANAGER_AZURE_STORAGE_CONNECTION_STRING``,
``MANAGER_AZURE_STORAGE_CONTAINER``. In Docker: ``docker compose exec manager-api multivision-db info``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

from multivision_db import Database
from multivision_db.core import RecordNotFoundError
from multivision_db.media import DatabaseMediaStore, MediaStore, MediaStoreError, create_media_store, migrate
from multivision_db.tables import TABLES

FILE_FOLDERS = ("videos", "snapshots", "history", "analyses")  # beside the databases
BY_VIDEO = ("analysis", "frames", "movements", "comments", "video_notes", "video_captions", "video_audio")


def _settings(arguments: argparse.Namespace) -> dict:
    return {
        "data_dir": Path(arguments.data_dir or os.environ.get("MANAGER_DATA_DIR", "data")),
        "media": arguments.media or os.environ.get("MANAGER_MEDIA_STORE", "database"),
        "media_database": os.environ.get("MANAGER_MEDIA_DATABASE") or None,
        "azure": os.environ.get("MANAGER_AZURE_STORAGE_CONNECTION_STRING") or None,
        "container": os.environ.get("MANAGER_AZURE_STORAGE_CONTAINER", "multivision-media"),
    }


def _media_store(settings: dict, kind: str | None = None) -> MediaStore:
    return create_media_store(
        kind or settings["media"], settings["data_dir"], settings["media_database"], settings["azure"],
        settings["container"],
    )  # fmt: skip


def _open(settings: dict) -> Database:
    return Database(settings["data_dir"], _media_store(settings))


def _databases(database: Database) -> list[Path]:
    paths = [database.path]
    if isinstance(database.media, DatabaseMediaStore):
        paths.append(database.media.path)
    return paths


def _size(path: Path) -> str:
    size = path.stat().st_size if path.exists() else 0
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def _tables_of(path: Path) -> dict[str, int]:
    """Each table of a database and its number of rows."""
    if not path.exists():
        return {}
    with sqlite3.connect(path) as connection:
        query = "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        names = [row[0] for row in connection.execute(query)]
        return {name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in names}


# --- the commands -----------------------------------------------------------------------------
def info(settings: dict) -> int:
    database = _open(settings)
    print(f"data folder: {settings['data_dir'].resolve()}")
    for path in _databases(database):
        print(f"\n{path.name} ({_size(path)})")
        for name, rows in _tables_of(path).items():
            print(f"  {name:<22} {rows:>8} rows")
    if not isinstance(database.media, DatabaseMediaStore):
        print(f"\nmedia: {database.media.name}, {sum(1 for _ in database.media.items())} items")
    for folder in FILE_FOLDERS:
        path = settings["data_dir"] / folder
        if path.is_dir():
            files = [item for item in path.rglob("*") if item.is_file()]
            print(f"files {folder + '/':<12} {len(files):>6} files, {sum(item.stat().st_size for item in files)} bytes")
    return 0


def tables(settings: dict) -> int:
    database = _open(settings)
    for path in _databases(database):
        with sqlite3.connect(path) as connection:
            for name, rows in _tables_of(path).items():
                columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{name}")')]
                use = TABLES.get(name, ("", "(not described)"))[1]
                print(f"{path.name} · {name} ({rows} rows): {use}\n    {', '.join(columns)}")
    return 0


def frame_record(settings: dict, video_id: str, seconds: float, as_json: bool) -> int:
    record = _open(settings).frame_records.frame_record(video_id, seconds)
    if as_json:
        print(json.dumps(record, indent=2, default=str))
        return 0
    print(f"{record['video']['name']} · {record['seconds']} s · frame {record['index']} of run {record['run']}")
    for section in record["sections"]:
        print(f"  {section['database']:<17} {section['table']:<16} {len(section['rows'])} row(s)  {section['query']}")
    return 0


def media_info(settings: dict) -> int:
    store = _media_store(settings)
    kinds: dict[str, list[int]] = {}
    for item in store.items():
        counted = kinds.setdefault(f"{item.table} · {item.name}", [0, 0])
        counted[0] += 1
        counted[1] += item.size
    print(f"{store.name} media store: {sum(count for count, _ in kinds.values())} items")
    for kind, (count, size) in sorted(kinds.items()):
        print(f"  {kind:<22} {count:>6} items, {size} bytes")
    return 0


def media_migrate(settings: dict, source_kind: str, target_kind: str) -> int:
    if source_kind == target_kind:
        raise MediaStoreError("--from and --to must differ")
    source, target = _media_store(settings, source_kind), _media_store(settings, target_kind)
    copied = migrate(source, target, report=lambda count: print(f"  {count} copied…"))
    print(f"{copied} items copied from {source.name} to {target.name}.")
    print(f"Then set MANAGER_MEDIA_STORE={target.name} and restart the manager.")
    return 0


def backup(settings: dict, folder: Path, with_files: bool) -> int:
    """SQLite's backup: a consistent copy, even while the manager writes."""
    database = _open(settings)
    folder.mkdir(parents=True, exist_ok=True)
    for source in _databases(database):
        target = folder / source.name
        with sqlite3.connect(source) as reading, sqlite3.connect(target) as writing:
            reading.backup(writing)
        print(f"{source.name} → {target} ({_size(target)})")
    if with_files:
        for name in FILE_FOLDERS:
            if (settings["data_dir"] / name).is_dir():
                shutil.copytree(settings["data_dir"] / name, folder / name, dirs_exist_ok=True)
                print(f"{name}/ → {folder / name}")
    return 0


def check(settings: dict, fix: bool) -> int:
    """Integrity of each database, and the rows and media of videos no longer in the library."""
    database = _open(settings)
    problems = 0
    for path in _databases(database):
        with sqlite3.connect(path) as connection:
            result = connection.execute("PRAGMA integrity_check").fetchone()[0]
        print(f"{path.name}: integrity {result}")
        problems += result != "ok"
    ids = {video.id for video in database.videos.list()}
    with sqlite3.connect(database.path) as connection:
        for table in BY_VIDEO:
            left = [row[0] for row in connection.execute(f"SELECT DISTINCT video_id FROM {table}")]  # noqa: S608
            orphans = [video_id for video_id in left if video_id not in ids]
            print(f"{table}: {len(orphans)} video(s) deleted whose rows are still there")
            if fix and orphans:
                connection.executemany(f"DELETE FROM {table} WHERE video_id = ?", [(video_id,) for video_id in orphans])  # noqa: S608
            problems += bool(orphans) and not fix
    orphans = sorted({item.video_id for item in database.media.items()} - ids)
    print(f"media: {len(orphans)} video(s) deleted whose pictures or sounds are still stored")
    if fix:
        for video_id in orphans:
            database.media.delete_pictures(video_id)
            database.media.delete_sounds(video_id)
        print("fixed: the rows and media of deleted videos are removed")
    else:
        problems += bool(orphans)
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="multivision-db", description=__doc__.split("\n\n")[0].strip('"'))
    parser.add_argument("--data-dir", help="the data folder (default: MANAGER_DATA_DIR, else ./data)")
    parser.add_argument("--media", choices=["database", "azure"], help="the media store (default: MANAGER_MEDIA_STORE)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("info", help="what each database and the media store hold")
    commands.add_parser("tables", help="every table: database, use, columns, rows")
    commands.add_parser("upgrade", help="bring an older data folder to this layout")
    record = commands.add_parser("frame-record", help="everything stored about one frame")
    record.add_argument("video_id")
    record.add_argument("seconds", type=float)
    record.add_argument("--json", action="store_true", help="the whole record, as JSON")
    media = commands.add_parser("media", help="the media store").add_subparsers(dest="action", required=True)
    media.add_parser("info", help="the media store's pictures and sounds")
    move = media.add_parser("migrate", help="copy every picture and sound from one store to the other")
    move.add_argument("--from", dest="source", default="database", choices=["database", "azure"])
    move.add_argument("--to", dest="target", default="azure", choices=["database", "azure"])
    copy = commands.add_parser("backup", help="a consistent copy of the databases")
    copy.add_argument("folder", type=Path)
    copy.add_argument("--with-files", action="store_true", help="and the videos, snapshots and history pictures")
    checking = commands.add_parser("check", help="integrity, and what deleted videos left behind")
    checking.add_argument("--fix", action="store_true", help="remove the rows and media of deleted videos")
    arguments = parser.parse_args(argv)
    settings = _settings(arguments)
    try:
        if arguments.command == "info":
            return info(settings)
        if arguments.command == "tables":
            return tables(settings)
        if arguments.command == "upgrade":
            done = _open(settings).upgraded
            print("\n".join(done) if done else "already up to date")
            return 0
        if arguments.command == "frame-record":
            return frame_record(settings, arguments.video_id, arguments.seconds, arguments.json)
        if arguments.command == "media":
            if arguments.action == "info":
                return media_info(settings)
            return media_migrate(settings, arguments.source, arguments.target)
        if arguments.command == "backup":
            return backup(settings, arguments.folder, arguments.with_files)
        return check(settings, arguments.fix)
    except (MediaStoreError, RecordNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
