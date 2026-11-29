"""``multivision-db``: manage the MultiVision data from a terminal.

    multivision-db info                         what each database and the picture store hold
    multivision-db tables                       every table: its database, its use, its columns, its rows
    multivision-db frame-record VIDEO SECONDS   everything stored about one frame (--json: all of it)
    multivision-db pictures info                the picture store's items
    multivision-db pictures migrate --to azure  copy every picture to another store
    multivision-db backup FOLDER                a consistent copy of the databases (--with-files: and the files)
    multivision-db check [--fix]                integrity, and what deleted videos left behind (--fix removes it)

Where the data is comes from the same settings as the manager's (flags override them):
``MANAGER_DATA_DIR`` (default ``data``), ``MANAGER_PICTURE_STORE`` (``database`` or ``azure``),
``MANAGER_PICTURE_DATABASE``, ``MANAGER_AZURE_STORAGE_CONNECTION_STRING``,
``MANAGER_AZURE_STORAGE_CONTAINER``. In Docker: ``docker compose exec manager multivision-db info``.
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
from multivision_db.core import MAIN_DATABASE, RecordNotFoundError
from multivision_db.pictures import (
    DatabasePictureStore,
    PictureStore,
    PictureStoreError,
    analysis_key,
    audio_prefix,
    create_picture_store,
    frames_prefix,
    migrate,
)
from multivision_db.tables import TABLES

FILE_FOLDERS = ("videos", "snapshots", "history", "analyses")  # beside the databases
BY_VIDEO = ("video_analyses", "video_notes", "video_captions", "video_audio")  # rows keyed by video id
BY_MEDIA = ("video_keypoints", "keypoint_adjustments")  # rows keyed by media key (name|size)


def _settings(arguments: argparse.Namespace) -> dict:
    return {
        "data_dir": Path(arguments.data_dir or os.environ.get("MANAGER_DATA_DIR", "data")),
        "pictures": arguments.pictures or os.environ.get("MANAGER_PICTURE_STORE", "database"),
        "picture_database": os.environ.get("MANAGER_PICTURE_DATABASE") or None,
        "azure": os.environ.get("MANAGER_AZURE_STORAGE_CONNECTION_STRING") or None,
        "container": os.environ.get("MANAGER_AZURE_STORAGE_CONTAINER", "multivision-pictures"),
    }


def _picture_store(settings: dict, kind: str | None = None) -> PictureStore:
    return create_picture_store(
        kind or settings["pictures"], settings["data_dir"], settings["picture_database"],
        settings["azure"], settings["container"],
    )  # fmt: skip


def _open(settings: dict) -> Database:
    return Database(settings["data_dir"], _picture_store(settings))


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
    print(f"\n{MAIN_DATABASE} ({_size(database.path)})")
    for name, rows in _tables_of(database.path).items():
        print(f"  {name:<22} {rows:>8} rows")
    pictures = database.pictures
    if isinstance(pictures, DatabasePictureStore):
        items, total = pictures.size()
        print(f"\npictures: database {pictures.path.name} ({_size(pictures.path)}), {items} items, {total} bytes")
    else:
        print(f"\npictures: {pictures.name}, {sum(1 for _ in pictures.keys())} items")
    for folder in FILE_FOLDERS:
        path = settings["data_dir"] / folder
        if path.is_dir():
            files = [item for item in path.rglob("*") if item.is_file()]
            print(f"files {folder + '/':<12} {len(files):>6} files, {sum(item.stat().st_size for item in files)} bytes")
    return 0


def tables(settings: dict) -> int:
    database = _open(settings)
    databases = {MAIN_DATABASE: database.path}
    if isinstance(database.pictures, DatabasePictureStore):
        databases[database.pictures.path.name] = database.pictures.path
    for file, path in databases.items():
        counts = _tables_of(path)
        with sqlite3.connect(path) as connection:
            for name, rows in counts.items():
                columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{name}")')]
                use = TABLES.get(name, ("", "(not described)"))[1]
                print(f"{file} · {name} ({rows} rows): {use}\n    {', '.join(columns)}")
    return 0


def frame_record(settings: dict, video_id: str, seconds: float, as_json: bool) -> int:
    record = _open(settings).frame_records.frame_record(video_id, seconds)
    if as_json:
        print(json.dumps(record, indent=2, default=str))
        return 0
    print(f"{record['video']['name']} · {record['seconds']} s · frame {record['index']} of run {record['run']}")
    for section in record["sections"]:
        print(f"  {section['database']:<17} {section['table']:<30} {len(section['rows'])} row(s)  {section['query']}")
    return 0


def pictures_info(settings: dict) -> int:
    store = _picture_store(settings)
    kinds: dict[str, int] = {}
    for key in store.keys():
        kinds[key.split("/", 1)[0]] = kinds.get(key.split("/", 1)[0], 0) + 1
    print(f"{store.name} store: {sum(kinds.values())} items")
    for kind, count in sorted(kinds.items()):
        print(f"  {kind + '/':<12} {count}")
    return 0


def pictures_migrate(settings: dict, source_kind: str, target_kind: str, prefix: str) -> int:
    if source_kind == target_kind:
        raise PictureStoreError("--from and --to must differ")
    source, target = _picture_store(settings, source_kind), _picture_store(settings, target_kind)
    copied = migrate(source, target, prefix, report=lambda count: print(f"  {count} copied…"))
    print(f"{copied} items copied from {source.name} to {target.name}.")
    print(f"Then set MANAGER_PICTURE_STORE={target.name} and restart the manager.")
    return 0


def backup(settings: dict, folder: Path, with_files: bool) -> int:
    """SQLite's backup: a consistent copy, even while the manager writes."""
    database = _open(settings)
    folder.mkdir(parents=True, exist_ok=True)
    sources = [database.path]
    if isinstance(database.pictures, DatabasePictureStore):
        sources.append(database.pictures.path)
    for source in sources:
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
    """Integrity of each database, and the rows and pictures of videos no longer in the library."""
    database = _open(settings)
    problems = 0
    paths = [database.path]
    if isinstance(database.pictures, DatabasePictureStore):
        paths.append(database.pictures.path)
    for path in paths:
        with sqlite3.connect(path) as connection:
            result = connection.execute("PRAGMA integrity_check").fetchone()[0]
        print(f"{path.name}: integrity {result}")
        problems += result != "ok"
    videos = database.videos.list()
    ids, media_keys = {video.id for video in videos}, {video.media_key for video in videos}
    with sqlite3.connect(database.path) as connection:
        for table in BY_VIDEO:
            left = [row[0] for row in connection.execute(f"SELECT DISTINCT video_id FROM {table}")]  # noqa: S608
            orphans = [video_id for video_id in left if video_id not in ids]
            print(f"{table}: {len(orphans)} row(s) of deleted videos")
            if fix and orphans:
                connection.executemany(f"DELETE FROM {table} WHERE video_id = ?", [(video_id,) for video_id in orphans])  # noqa: S608
            problems += bool(orphans) and not fix
        for table in BY_MEDIA:
            keys = [row[0] for row in connection.execute(f"SELECT DISTINCT media_key FROM {table}")]  # noqa: S608
            outside = [key for key in keys if key not in media_keys]
            print(f"{table}: {len(outside)} media not in the library (kept: files chosen outside it, pictures)")
    stored = {key.split("/")[1].removesuffix(".json") for key in database.pictures.keys() if key.count("/") >= 1}
    orphans = sorted(stored - ids)
    print(f"pictures: {len(orphans)} video(s) deleted whose analysis, frames or sound are still stored")
    if fix:
        for video_id in orphans:
            for prefix in (analysis_key(video_id), frames_prefix(video_id), audio_prefix(video_id)):
                database.pictures.delete_prefix(prefix)
    else:
        problems += bool(orphans)
    if fix:
        print("fixed: the rows and pictures of deleted videos are removed")
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="multivision-db", description=__doc__.split("\n\n")[0].strip('"'))
    parser.add_argument("--data-dir", help="the data folder (default: MANAGER_DATA_DIR, else ./data)")
    parser.add_argument(
        "--pictures", choices=["database", "azure"], help="the picture store (default: MANAGER_PICTURE_STORE)"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("info", help="what each database and the picture store hold")
    commands.add_parser("tables", help="every table: database, use, columns, rows")
    record = commands.add_parser("frame-record", help="everything stored about one frame")
    record.add_argument("video_id")
    record.add_argument("seconds", type=float)
    record.add_argument("--json", action="store_true", help="the whole record, as JSON")
    pictures = commands.add_parser("pictures", help="the picture store").add_subparsers(dest="action", required=True)
    pictures.add_parser("info", help="the picture store's items, by kind")
    move = pictures.add_parser("migrate", help="copy every picture from one store to the other")
    move.add_argument("--from", dest="source", default="database", choices=["database", "azure"])
    move.add_argument("--to", dest="target", default="azure", choices=["database", "azure"])
    move.add_argument("--prefix", default="", help="only keys starting with this (e.g. frames/)")
    copy = commands.add_parser("backup", help="a consistent copy of the databases")
    copy.add_argument("folder", type=Path)
    copy.add_argument("--with-files", action="store_true", help="and the videos, snapshots and history pictures")
    checking = commands.add_parser("check", help="integrity, and what deleted videos left behind")
    checking.add_argument("--fix", action="store_true", help="remove the rows and pictures of deleted videos")
    arguments = parser.parse_args(argv)
    settings = _settings(arguments)
    try:
        if arguments.command == "info":
            return info(settings)
        if arguments.command == "tables":
            return tables(settings)
        if arguments.command == "frame-record":
            return frame_record(settings, arguments.video_id, arguments.seconds, arguments.json)
        if arguments.command == "pictures":
            if arguments.action == "info":
                return pictures_info(settings)
            return pictures_migrate(settings, arguments.source, arguments.target, arguments.prefix)
        if arguments.command == "backup":
            return backup(settings, arguments.folder, arguments.with_files)
        return check(settings, arguments.fix)
    except (PictureStoreError, RecordNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
