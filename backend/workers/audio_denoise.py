"""Dedicated ARQ queue for uploaded-video audio denoising."""
from __future__ import annotations

import asyncio
from datetime import datetime
import os
from time import monotonic

from arq.connections import RedisSettings

from backend.db import get_db
from backend.models.audio_denoise import AUDIO_DENOISE_COLLECTION
from backend.objects.audio_denoise.service import process_video
from backend.workers.queue_names import AUDIO_DENOISE_QUEUE_NAME
from config import AUDIO_DENOISE_MAX_CONCURRENT_JOBS, AUDIO_DENOISE_TIMEOUT_SECONDS, AUDIO_DENOISE_CPU_THREADS


async def process_audio_denoise(ctx: dict, job_id: str) -> bool:
    collection = get_db()[AUDIO_DENOISE_COLLECTION]
    job = collection.find_one({"job_id": job_id})
    if job is None:
        return False
    collection.update_one({"job_id": job_id}, {"$set": {"status": "processing", "updated_at": datetime.utcnow()}})
    started = monotonic()
    try:
        result = await asyncio.to_thread(process_video, job["input_file_path"], upload_root=os.getenv("UPLOAD_FILES_LOCATION", "./uploads"), output_root=os.getenv("OUTPUT_FILES_LOCATION", "./outputs"), engine_name=job["engine"], preset=job["noise_reduction"], timeout=AUDIO_DENOISE_TIMEOUT_SECONDS, threads=AUDIO_DENOISE_CPU_THREADS, job_id=job_id)
        collection.update_one({"job_id": job_id}, {"$set": {**result, "status": "completed", "updated_at": datetime.utcnow()}})
        return True
    except Exception as exc:
        collection.update_one({"job_id": job_id}, {"$set": {"status": "failed", "error": str(exc) if isinstance(exc, ValueError) else "Audio denoising failed", "processing_duration_seconds": round(monotonic() - started, 3), "updated_at": datetime.utcnow()}})
        return False


class WorkerSettings:
    functions = [process_audio_denoise]
    queue_name = AUDIO_DENOISE_QUEUE_NAME
    redis_settings = RedisSettings.from_dsn(os.getenv("REDIS_URL", "redis://localhost:6379/0"))
    max_jobs = AUDIO_DENOISE_MAX_CONCURRENT_JOBS
    job_timeout = AUDIO_DENOISE_TIMEOUT_SECONDS + 30
