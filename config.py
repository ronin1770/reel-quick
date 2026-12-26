"""Shared configuration for video processing."""

from __future__ import annotations

import os

from dotenv import find_dotenv, load_dotenv

load_dotenv(find_dotenv())

def parse_demo_site(value: str | None) -> bool:
    if value is None:
        return False
    if value not in {"0", "1"}:
        raise ValueError("DEMO_SITE must be 0 or 1")
    return value == "1"

DEMO_SITE = parse_demo_site(os.getenv("DEMO_SITE"))

OUTPUT_FOLDER = os.getenv("OUTPUT_FILES_LOCATION") or "./outputs"
INPUT_FOLDER = os.getenv("INPUT_FILES_LOCATION", "")


def _positive_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


_denoise_enabled = os.getenv("AUDIO_DENOISE_ENABLED", "true").lower()
if _denoise_enabled not in {"true", "false", "1", "0", "yes", "no"}:
    raise ValueError("AUDIO_DENOISE_ENABLED must be true or false")
AUDIO_DENOISE_ENABLED = _denoise_enabled in {"true", "1", "yes"}
AUDIO_DENOISE_ENGINE = os.getenv("AUDIO_DENOISE_ENGINE", "ffmpeg").lower()
if AUDIO_DENOISE_ENGINE not in {"ffmpeg", "noisereduce", "rnnoise", "deepfilternet"}:
    raise ValueError("AUDIO_DENOISE_ENGINE must be ffmpeg, noisereduce, rnnoise, or deepfilternet")
AUDIO_DENOISE_CPU_THREADS = _positive_int("AUDIO_DENOISE_CPU_THREADS", 1)
AUDIO_DENOISE_MAX_CONCURRENT_JOBS = _positive_int("AUDIO_DENOISE_MAX_CONCURRENT_JOBS", 1)
AUDIO_DENOISE_TIMEOUT_SECONDS = _positive_int("AUDIO_DENOISE_TIMEOUT_SECONDS", 600)
AUDIO_DENOISE_MODEL_DIR = os.getenv("AUDIO_DENOISE_MODEL_DIR", "")
AUDIO_DENOISE_MODEL_SHA256 = os.getenv("AUDIO_DENOISE_MODEL_SHA256", "")

if OUTPUT_FOLDER and not OUTPUT_FOLDER.endswith(os.sep):
    OUTPUT_FOLDER += os.sep
if INPUT_FOLDER and not INPUT_FOLDER.endswith(os.sep):
    INPUT_FOLDER += os.sep
