"""FFmpeg FFT denoising."""
import subprocess
from pathlib import Path

from backend.objects.audio_denoise.base import DenoiseEngine


class FFmpegEngine(DenoiseEngine):
    name = "ffmpeg"
    _strength = {"light": 6, "standard": 10, "strong": 14}

    def __init__(self) -> None:
        result = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=10)
        if result.returncode or "afftdn" not in result.stdout:
            raise RuntimeError("FFmpeg afftdn filter is unavailable")
        version_result = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=10, check=True)
        self.version = version_result.stdout.splitlines()[0]

    def process(self, source: Path, target: Path, preset: str, *, timeout: int, threads: int) -> None:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-threads", str(threads), "-i", str(source), "-af", f"afftdn=nr={self._strength[preset]}", "-c:a", "pcm_s16le", str(target)], check=True, timeout=timeout, capture_output=True)
