"""Upload validation and isolated, atomic video denoising orchestration."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from uuid import uuid4

from backend.objects.audio_denoise.factory import get_engine


class DenoiseError(ValueError):
    pass


def resolve_upload(raw_path: str, upload_root: str) -> Path:
    root = Path(upload_root).resolve(strict=True)
    candidate = Path(raw_path)
    if not candidate.is_absolute() or ".." in candidate.parts:
        raise DenoiseError("Input must be an absolute uploaded file path")
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError) as exc:
        raise DenoiseError("Input is missing or outside the upload directory") from exc
    if not resolved.is_file() or candidate.is_symlink():
        raise DenoiseError("Input must be an existing uploaded file")
    return resolved


def probe(path: Path, timeout: int = 20) -> dict:
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], capture_output=True, text=True, check=True, timeout=timeout)
        return json.loads(result.stdout)
    except (subprocess.SubprocessError, json.JSONDecodeError, OSError) as exc:
        raise DenoiseError("Unable to inspect input media") from exc


def validate_media(info: dict) -> tuple[dict, dict, float]:
    streams = info.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio" and s.get("sample_rate")), None)
    if not video:
        raise DenoiseError("Input has no video stream")
    if not audio:
        raise DenoiseError("Input has no usable audio stream")
    if video.get("codec_name") not in {"h264", "hevc", "mpeg4", "av1"}:
        raise DenoiseError("Video codec cannot be copied into MP4")
    duration = float((info.get("format") or {}).get("duration") or 0)
    if duration <= 0:
        raise DenoiseError("Input duration is unavailable")
    return video, audio, duration


def process_video(input_path: str, *, upload_root: str, output_root: str, engine_name: str, preset: str = "standard", timeout: int = 600, threads: int = 1, job_id: str | None = None) -> dict:
    if preset not in {"light", "standard", "strong"}:
        raise DenoiseError("Unsupported noise reduction preset")
    source = resolve_upload(input_path, upload_root)
    _, audio, duration = validate_media(probe(source))
    load_started = time.monotonic()
    engine = get_engine(engine_name)
    model_loading_seconds = round(time.monotonic() - load_started, 3)
    if preset not in engine.supported_presets:
        raise DenoiseError(f"{engine_name} does not support {preset} preset")
    output_dir = Path(output_root).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_id = job_id if job_id and job_id.isalnum() else uuid4().hex
    output_name = f"{source.stem}-denoised-{safe_id}.mp4"
    final = output_dir / output_name
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="denoise-", dir=output_dir) as scratch:
        temp = Path(scratch)
        pcm = temp / "input.wav"
        filtered = temp / "filtered.wav"
        partial = temp / "result.mp4"
        rate = 48000 if engine_name == "rnnoise" else (48000 if engine_name == "deepfilternet" else int(audio["sample_rate"]))
        channels = int(audio.get("channels") or 1)
        if channels not in {1, 2}:
            raise DenoiseError("Only mono and stereo audio are supported")
        def run(args: list[str]) -> None:
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                raise DenoiseError("Audio denoising timed out")
            try:
                subprocess.run(args, check=True, timeout=remaining, capture_output=True)
            except subprocess.TimeoutExpired as exc:
                raise DenoiseError("Audio denoising timed out") from exc
            except (OSError, subprocess.CalledProcessError) as exc:
                raise DenoiseError("Media processing failed") from exc
        run(["ffmpeg", "-nostdin", "-v", "error", "-threads", str(threads), "-i", str(source), "-map", f"0:{audio['index']}", "-vn", "-ar", str(rate), "-ac", str(channels), "-c:a", "pcm_s16le", str(pcm)])
        engine_started = time.monotonic()
        try:
            engine.process(pcm, filtered, preset, timeout=max(1, int(timeout - (time.monotonic() - started))), threads=threads)
        except subprocess.TimeoutExpired as exc:
            raise DenoiseError("Audio denoising timed out") from exc
        except TimeoutError as exc:
            raise DenoiseError("Audio denoising timed out") from exc
        engine_processing_seconds = round(time.monotonic() - engine_started, 3)
        run(["ffmpeg", "-nostdin", "-v", "error", "-threads", str(threads), "-i", str(source), "-i", str(filtered), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-map_metadata", "0", "-movflags", "+faststart", str(partial)])
        validate_media(probe(partial))
        os.replace(partial, final)
    return {"original_filename": source.name, "output_filename": output_name, "output_file_path": str(final), "noise_reduction": preset, "engine": engine_name, "engine_version": engine.version, "model_version": engine.model_version, "processing_method": engine.name, "input_duration_seconds": duration, "model_loading_seconds": model_loading_seconds, "engine_processing_seconds": engine_processing_seconds, "processing_duration_seconds": round(time.monotonic() - started, 3)}
