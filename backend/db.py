"""MongoDB client and initialization helpers."""

from __future__ import annotations

import os
from typing import Optional

from dotenv import find_dotenv, load_dotenv
from pymongo import MongoClient
from pymongo.database import Database

DB_NAME = "instagram_reel_creator"
DEFAULT_URI = "mongodb://localhost:27017"

_client: Optional[MongoClient] = None


def get_client() -> MongoClient:
    """Return a singleton MongoClient instance."""
    global _client
    if _client is None:
        load_dotenv(find_dotenv())
        uri = os.getenv("MONGODB_URI", DEFAULT_URI)
        _client = MongoClient(uri)
    return _client


def get_db() -> Database:
    """Return the instagram_reel_creator database handle."""
    return get_client()[DB_NAME]


def init_db() -> Database:
    """Ensure the database and collections exist."""
    db = get_db()
    existing = set(db.list_collection_names())
    for name in (
        "videos",
        "video_parts",
        "available_transitions",
        "video_overlay_text",
        "text_overlay_jobs",
        "raw_posts_data",
        "voice_clone_job",
        "sound_design_prompt",
        "custom_voices",
        "wizard_step_1",
        "step_2",
        "wizard_audio_search",
        "audio_denoise_jobs",
        "wizard_video_assets",
        "reel_drafts",
    ):
        if name not in existing:
            db.create_collection(name)

    db.videos.create_index("video_id", unique=True)
    # Legacy global key index would prevent principal-scoped idempotency.
    if "wizard_idempotency_key_1" in db.videos.index_information():
        db.videos.drop_index("wizard_idempotency_key_1")
    db.videos.create_index("transition_name")
    db.available_transitions.create_index("id", unique=True)
    db.available_transitions.create_index("name", unique=True)
    db.video_overlay_text.create_index("video_id", unique=True)
    db.text_overlay_jobs.create_index("video_id", unique=True)
    db.raw_posts_data.create_index("code", unique=True)
    db.voice_clone_job.create_index("job_id", unique=True)
    db.sound_design_prompt.create_index("sound_design_id", unique=True)
    db.custom_voices.create_index("request_id", unique=True)
    db.wizard_step_1.create_index("status")
    db.step_2.create_index("wizard_id", unique=True)
    db.step_2.create_index("status")
    db.wizard_audio_search.create_index("wizard_id", unique=True)
    db.wizard_audio_search.create_index("status")
    db.audio_denoise_jobs.create_index("job_id", unique=True)
    db.audio_denoise_jobs.create_index("status")
    db.wizard_video_assets.create_index("asset_id", unique=True)
    db.reel_drafts.create_index("draft_id", unique=True)
    db.reel_drafts.create_index([("principal_id", 1), ("draft_id", 1)])
    db.videos.create_index([("principal_id", 1), ("wizard_idempotency_key", 1)], unique=True, sparse=True)
    return db


def close_client() -> None:
    """Close the cached MongoClient, if any."""
    global _client
    if _client is not None:
        _client.close()
        _client = None


if __name__ == "__main__":
    init_db()
