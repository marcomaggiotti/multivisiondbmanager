"""Every table of the MultiVision data: which database holds it and what it is for.

Used by the command line (``multivision-db tables``) and the README's schema.
"""

from __future__ import annotations

from multivision_db.core import MAIN_DATABASE
from multivision_db.pictures import DATABASE_FILE

TABLES: dict[str, tuple[str, str]] = {
    "videos": (MAIN_DATABASE, "the library's videos: file, size, duration, origin (upload, cut, made)"),
    "video_analyses": (MAIN_DATABASE, "each video's background analysis: state, progress, settings"),
    "video_keypoints": (MAIN_DATABASE, "the dancer's keypoints at each analysed moment, by media key and time"),
    "keypoint_adjustments": (MAIN_DATABASE, "keypoints corrected by hand, by media key and time"),
    "video_notes": (MAIN_DATABASE, "text notes on moments of a video"),
    "video_captions": (MAIN_DATABASE, "a video's caption track: captions, their tags, the tags allowed"),
    "video_audio": (MAIN_DATABASE, "a video's sound: extracted, cleaned, the cleaning's report"),
    "snapshots": (MAIN_DATABASE, "frames kept from the studio, with their video and time"),
    "live_sessions": (MAIN_DATABASE, "live sessions: every frame's result, the counts"),
    "analyses": (MAIN_DATABASE, "picture analyses (pose, angles, step ranking, explanation)"),
    "module_calls": (MAIN_DATABASE, "the history of calls to the modules (YOLO, CLIP, VLM, audio)"),
    "documents": (MAIN_DATABASE, "saved prompts, workflows, pipelines, agent systems and flows"),
    "pictures": (DATABASE_FILE, "blobs: analysed frames' pictures, analysis documents, sounds"),
}
