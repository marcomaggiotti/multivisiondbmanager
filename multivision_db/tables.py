"""Every table of the MultiVision data: which database holds it and what it is for.

Used by the command line (``multivision-db tables``) and the README's schema.
"""

from __future__ import annotations

from multivision_db.core import MAIN_DATABASE
from multivision_db.media import DATABASE_FILE

TABLES: dict[str, tuple[str, str]] = {
    "videos": (MAIN_DATABASE, "the library's videos: file, size, duration, origin (upload, cut, made)"),
    "analysis": (MAIN_DATABASE, "each video's analysis: run, fps, picture size, model, settings, state"),
    "frames": (MAIN_DATABASE, "each analysed frame: time, people, the dancer's box and keypoints, motion"),
    "movements": (MAIN_DATABASE, "the steps recognised in each video: start, end, step, score"),
    "comments": (MAIN_DATABASE, "the corrections said during each video: time, part, status, message"),
    "keypoint_adjustments": (MAIN_DATABASE, "keypoints corrected by hand on media outside the library"),
    "video_notes": (MAIN_DATABASE, "text notes on moments of a video"),
    "video_captions": (MAIN_DATABASE, "a video's caption track: captions, their tags, the tags allowed"),
    "video_audio": (MAIN_DATABASE, "a video's sound: extracted, cleaned, the cleaning's report"),
    "snapshots": (MAIN_DATABASE, "frames kept from the studio, with their video and time"),
    "live_sessions": (MAIN_DATABASE, "camera sessions: title, duration, frames, events, comments, series"),
    "picture_analyses": (MAIN_DATABASE, "picture analyses (pose, angles, step ranking, explanation)"),
    "module_calls": (MAIN_DATABASE, "the history of calls to the modules (YOLO, CLIP, VLM, audio)"),
    "documents": (MAIN_DATABASE, "saved prompts, workflows, pipelines, agent systems and flows"),
    "pictures": (DATABASE_FILE, "blobs: each video's thumbnail and its analysed frames' pictures"),
    "sounds": (DATABASE_FILE, "blobs: each video's sound, original and cleaned"),
}
