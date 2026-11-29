# MultiVision DB Manager

Saving, editing and managing the data of the
[MultiVision AI Manager](https://github.com/marcomaggiotti/MultiVisionAIManager): every
table, the media store and a command line to look after them. A Python package,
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
pip install -e ".[azure]"   # with the Azure Blob Storage media store
pip install -e ".[dev]"     # with pytest and ruff
```

## Use it

```python
from multivision_db import Database

db = Database("data")  # every store, on one data folder (an older one is upgraded)
video = db.videos.get("20261126-224216-dbb8")  # the library
frames = db.analyses.frames(video.id, start=2, end=4)  # the analysed frames of 2 to 4 s
db.notes.save(video.id, 2.667, "Shoulders down, long neck")
record = db.frame_records.frame_record(video.id, 2.667)  # everything stored about a frame
```

| Store | Table(s) | Holds |
|---|---|---|
| `videos` (`VideoStore`) | `videos` + `videos/` files | the library: file, size, duration, origin (upload, cut, made) |
| `analyses` (`AnalysisStore`) | `analysis`, `frames`, `movements`, `comments` | each video's analysis (see below) |
| `media` (`MediaStore`) | `pictures`, `sounds` (in `media.sqlite3`, or Azure Blob) | thumbnails, analysed frames' pictures, sounds |
| `history` | `picture_analyses`, `live_sessions`, `keypoint_adjustments` | picture analyses, camera sessions, corrections of media outside the library |
| `notes`, `captions` | `video_notes`, `video_captions` | notes on moments, caption tracks and their tags |
| `audio_states` | `video_audio` | a video's sound: extracted, cleaned, the cleaning's report |
| `snapshots` | `snapshots` + `snapshots/` files | frames kept from the studio |
| `usage` | `module_calls` + `history/` pictures | the history of calls to the modules |
| `documents(kind)` | `documents` | prompts, workflows, pipelines, agent systems, flows |
| `frame_records` | all of the above | everything stored about one frame, table by table |
| `rows` (`RowEditor`) | any table of `manager.sqlite3` | raw editing: one column of one row, as given (keys refused) |

## The data: each fact stored once

Two SQLite databases and three folders, in the data folder (`MANAGER_DATA_DIR`, `/data` in
Docker):

```
data/
  manager.sqlite3     every table but the blobs
  media.sqlite3       pictures and sounds (unless the media store is Azure Blob Storage)
  videos/             <id>.<ext>: the video files
  snapshots/          <id>.jpg
  history/            <call id>.jpg (pictures sent to the modules)
```

A video's analysis is four tables:

| Table | One row per | Columns |
|---|---|---|
| `analysis` | video | `video_id`, `run` (this analysis' id: its pictures' URLs change with it), `status`, `progress`, `error`, `fps`, `width` × `height` (the analysed pictures: the keypoints are in their pixels), `model`, `detection_confidence`, `confidence`, `hold`, `smoothing`, `started`, `finished` |
| `frames` | analysed frame | `video_id`, `frame` (its number), `source_time`, `people`, `confidence`, `box_x1` … `box_y2`, `keypoints` (17 × [x, y, confidence]), `detected_keypoints` (YOLO's, only when the keypoints were corrected by hand), `motion` |
| `movements` | step recognised | `video_id`, `start_time`, `end_time`, `step`, `score` |
| `comments` | correction said | `video_id`, `source_time`, `part`, `status`, `message`, `value`, `target` |

and the media store holds the blobs:

| Table | Primary key | Holds |
|---|---|---|
| `pictures` | `video_id`, `kind`, `frame` | `kind` "thumbnail" (frame 0) or "frame" (the analysed picture of frame `frame`), the JPEG, `created` |
| `sounds` | `video_id`, `version` | "original" (extracted) or "cleaned", the FLAC, `created` |

**Not stored, computed when read** (so nothing can disagree): the ballet evaluation of a frame
(angles, step candidates, feedback, body parts: from its keypoints), the step held at a frame
and the counts (from the movements), the number of frames (counted), a picture's size (its
blob's length), a camera session's counts (from its events) and each of its frames' angles,
body parts, pose and step held, a picture analysis' best step and picture count. A correction
by hand is stored once: on the frame of an analysed library video, else (a picture, a video not
analysed yet) in `keypoint_adjustments`, until that video's analysis makes it its frame's.

```mermaid
erDiagram
    videos ||--o| analysis : "video_id"
    videos ||--o{ frames : "video_id, frame"
    videos ||--o{ movements : "video_id"
    videos ||--o{ comments : "video_id"
    videos ||--o{ pictures : "video_id (thumbnail, frame pictures)"
    frames ||--|| pictures : "video_id, frame (kind frame)"
    videos ||--o{ sounds : "video_id"
    videos ||--o{ video_notes : "video_id, source_time"
    videos ||--o| video_captions : "video_id"
    videos ||--o| video_audio : "video_id"
    videos ||--o{ videos : "parent_id (cut or made from)"
    videos ||--o{ snapshots : "media_key (name|size), source_time"
    videos ||--o{ keypoint_adjustments : "media_key (waiting for its analysis)"
```

**Upgrading**: a data folder from an earlier version (analysis documents in a key → bytes
`pictures` table, `video_keypoints`, `video_analyses`, analyses copied into live sessions,
thumbnails as files) is brought to this layout when it is opened, once (`PRAGMA user_version`):
each document becomes `analysis`, `frames`, `movements` and `comments` rows, its pictures and
the sounds move to `media.sqlite3`, and the copies are dropped. `multivision-db upgrade` says
what was done. Back up the data folder first (`multivision-db backup`).

## Manage it: `multivision-db`

```bash
multivision-db info                          # what each database and the media store hold
multivision-db tables                        # every table: database, use, columns, rows
multivision-db frame-record <video id> 2.667 # everything stored about one frame (--json: all of it)
multivision-db media info                    # pictures and sounds, by kind
multivision-db media migrate --to azure      # copy every picture and sound to Azure Blob Storage
multivision-db backup /backups/2026-11-29    # a consistent copy of the databases (--with-files: and the files)
multivision-db check                         # integrity, and what deleted videos left behind
multivision-db check --fix                   # remove the rows and media of deleted videos
multivision-db upgrade                       # bring an older data folder to this layout
```

It reads the same settings as the manager (flags override them): `MANAGER_DATA_DIR`,
`MANAGER_MEDIA_STORE` (`database` or `azure`), `MANAGER_MEDIA_DATABASE`,
`MANAGER_AZURE_STORAGE_CONNECTION_STRING`, `MANAGER_AZURE_STORAGE_CONTAINER`. In the
manager's Docker container:

```bash
docker compose exec manager-api multivision-db info
```

### Moving the media to Azure

```bash
pip install -e ".[azure]"
export MANAGER_AZURE_STORAGE_CONNECTION_STRING="..."   # the storage account's Access keys
multivision-db media migrate --to azure                # copies database -> Azure
```

Then set `MANAGER_MEDIA_STORE=azure` and restart the manager. In Azure the blobs are named
`pictures/<video>/<kind>/<frame>.jpg` and `sounds/<video>/<version>.flac`.

## Tests

```bash
pytest -q
ruff check . && ruff format --check .
```
