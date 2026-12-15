"""Dedicated audio denoising API and job contracts."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel

AUDIO_DENOISE_COLLECTION = "audio_denoise_jobs"


class AudioDenoiseRequest(BaseModel):
    input_file_path: str
    noise_reduction: Literal["light", "standard", "strong"] = "standard"


class AudioDenoiseQueued(BaseModel):
    job_id: str
    status: Literal["queued"] = "queued"
    input_file_path: str
