# MultiVision DB Manager

Saving, editing and managing the data of the
[MultiVision AI Manager](https://github.com/marcomaggiotti/MultiVisionAIManager): every
table, the picture store and a command line to look after them. A Python package,
`multivision_db`, with no web server of its own: the manager imports it (a git submodule in
`packages/db`) and every save, edit or query of its data goes through it. The application
never writes SQL.

It is an independent project, in the same way as the manager's modules
([detect_image_engine](https://github.com/marcomaggiotti/detect_image_engine) for YOLO,
[visual-semantic-engine](https://github.com/marcomaggiotti/visual-semantic-engine) for CLIP,
[vlm_hub_engine](https://github.com/marcomaggiotti/vlm_hub_engine) for the VLM): its own
tests, its own version, usable by any other tool that needs the same data.

## Install

```bash
pip install -e .            # from a clone (Python 3.10+)
pip install -e ".[azure]"   # with the Azure Blob Storage picture store
pip install -e ".[dev]"     # with pytest and ruff
```

## Use it

```python
from multivision_db import Database

db = Database("data")  # every store, on one data folder
video = db.videos.get("20261127-202422-b4ab")  # the library
db.notes.save(video.id, 2.667, "Shoulders down, long neck")
frames = db.keypoint_tracks.frames(video.media_key, start=2, end=4)
record = db.frame_records.frame_record(video.id, 2.667)  # everything stored about a frame
```

| Store | Table(s) | Holds |
|---|---|---|
| `videos` (`VideoStore`) | `videos` + `videos/` files | the library: file, size, duration, origin (upload, cut, made) |
| `analysis_states` | `video_analyses` | each video's background analysis: state, progress, settings |
| `keypoint_tracks` | `video_keypoints` | the dancer's keypoints at each analysed moment |
| `history` | `analyses`, `live_sessions`, `keypoint_adjustments` | picture analyses, live sessions, keypoints corrected by hand |
| `notes` | `video_notes` | text notes on moments of a video |
| `captions` | `video_captions` | a video's caption track, its tags, the tags allowed |
| `audio_states` | `video_audio` | a video's sound: extracted, cleaned, the cleaning's report |
| `snapshots` | `snapshots` + `snapshots/` files | frames kept from the studio |
| `usage` | `module_calls` + `history/` pictures | the history of calls to the modules |
| `documents(kind)` | `documents` | prompts, workflows, pipelines, agent systems, flows |
| `pictures` | `pictures` (own database) or Azure Blob | analysed frames' pictures, analysis documents, sounds |
| `frame_records` | all of the above | everything stored about one frame, table by table |

## The data

Two SQLite databases and three folders, in the data folder (`MANAGER_DATA_DIR`, `/data` in
Docker):

```
data/
  manager.sqlite3     every table but the pictures'
  pictures.sqlite3    the picture store (unless it is Azure Blob Storage)
  videos/             <id>.<ext> and <id>.jpg (thumbnail)
  snapshots/          <id>.jpg
  history/            <call id>.jpg (pictures sent to the modules)
```

They are linked by a video's **id**, its **media key** (`name|size`: keypoint tracks and
corrections follow a file, wherever it was chosen) and the **time in the video**:

```mermaid
erDiagram
    videos ||--o| video_analyses : "video_id"
    videos ||--o{ video_notes : "video_id, source_time"
    videos ||--o| video_captions : "video_id"
    videos ||--o| video_audio : "video_id"
    videos ||--o{ videos : "parent_id (cut or made from)"
    videos ||--o{ video_keypoints : "media_key, source_time"
    videos ||--o{ keypoint_adjustments : "media_key, source_time"
    videos ||--o{ snapshots : "media_key, source_time"
    video_keypoints }o--o| live_sessions : "session_id"
    videos ||--o{ pictures : "analyses/<id>.json, frames/<id>/<run>/<n>.jpg, audio/<id>/<version>.flac"
```

The picture store is a key → bytes store, the same interface for both backends:

| Key | Item |
|---|---|
| `analyses/<video id>.json` | a video's analysis: every frame's result (`frames[i]`) |
| `frames/<video id>/<run>/<index>.jpg` | the analysed pictures of a run |
| `audio/<video id>/<original\|cleaned>.flac` | its sound |

## Manage it: `multivision-db`

```bash
multivision-db info                          # what each database and the picture store hold
multivision-db tables                        # every table: database, use, columns, rows
multivision-db frame-record <video id> 2.667 # everything stored about one frame (--json: all of it)
multivision-db pictures info                 # the picture store's items, by kind
multivision-db pictures migrate --to azure   # copy every picture to Azure Blob Storage
multivision-db backup /backups/2026-11-29    # a consistent copy of the databases (--with-files: and the files)
multivision-db check                         # integrity, and what deleted videos left behind
multivision-db check --fix                   # remove the rows and pictures of deleted videos
```

It reads the same settings as the manager (flags override them): `MANAGER_DATA_DIR`,
`MANAGER_PICTURE_STORE` (`database` or `azure`), `MANAGER_PICTURE_DATABASE`,
`MANAGER_AZURE_STORAGE_CONNECTION_STRING`, `MANAGER_AZURE_STORAGE_CONTAINER`. In the
manager's Docker container:

```bash
docker compose exec manager multivision-db info
```

`check --fix` only removes what belongs to videos no longer in the library. Keypoint tracks
and corrections whose media key is not a library video are reported but kept: they may
belong to files chosen in the browser or to pictures.

### Moving the pictures to Azure

```bash
pip install -e ".[azure]"
export MANAGER_AZURE_STORAGE_CONNECTION_STRING="..."   # the storage account's Access keys
multivision-db pictures migrate --to azure             # copies database -> Azure
```

Then set `MANAGER_PICTURE_STORE=azure` and restart the manager.

## Tests

```bash
pytest -q
ruff check . && ruff format --check .
```
