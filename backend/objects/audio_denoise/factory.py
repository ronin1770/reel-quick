"""Lazy, configuration selected engine creation."""
from __future__ import annotations

from functools import lru_cache

from backend.objects.audio_denoise.base import DenoiseEngine


@lru_cache(maxsize=4)
def get_engine(name: str) -> DenoiseEngine:
    if name == "ffmpeg":
        from backend.objects.audio_denoise.engines.ffmpeg_engine import FFmpegEngine
        return FFmpegEngine()
    if name == "noisereduce":
        from backend.objects.audio_denoise.engines.noisereduce_engine import NoisereduceEngine
        return NoisereduceEngine()
    if name == "rnnoise":
        from backend.objects.audio_denoise.engines.rnnoise_engine import RNNoiseEngine
        return RNNoiseEngine()
    if name == "deepfilternet":
        from backend.objects.audio_denoise.engines.deepfilternet_engine import DeepFilterNetEngine
        return DeepFilterNetEngine()
    raise ValueError(f"Unsupported audio denoise engine: {name}")
