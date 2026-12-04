"""Apply scalable text and image branding to MP4 and MOV videos."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from backend.logger import get_logger


class VideoWatermarker:
    """Render a persistent text and/or image watermark using FFmpeg."""

    SUPPORTED_VIDEO_EXTENSIONS = {".mp4", ".mov"}
    SUPPORTED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
    SUPPORTED_POSITIONS = {
        "top-left",
        "top-center",
        "top-right",
        "center",
        "bottom-left",
        "bottom-center",
        "bottom-right",
    }
    _COLOR_PATTERN = re.compile(r"^(?:#[0-9a-fA-F]{6}|#[0-9a-fA-F]{8}|[a-zA-Z]+)$")

    def __init__(self, ffmpeg_binary: str = "ffmpeg", ffprobe_binary: str = "ffprobe") -> None:
        self.ffmpeg_binary = ffmpeg_binary
        self.ffprobe_binary = ffprobe_binary
        self.logger = get_logger(
            name="reel_quick_video_watermarker",
            service="video_watermark",
        )

    def inspect(self, video_path: str | Path) -> Dict[str, Any]:
        path = self._validate_video(video_path)
        command = [
            self.ffprobe_binary,
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ]
        result = self._run(command, "FFprobe inspection")
        return json.loads(result.stdout or "{}")

    def apply(
        self,
        input_path: str | Path,
        *,
        channel_name: Optional[str] = None,
        watermark_image: str | Path | None = None,
        output_path: str | Path | None = None,
        position: str = "bottom-right",
        image_position: Optional[str] = None,
        font_size: float = 48.0,
        color: str = "#FFFFFF",
        opacity: float = 0.75,
        margin: int = 32,
        image_width_ratio: float = 0.15,
        font_file: str | Path | None = None,
        crf: int = 18,
        preset: str = "medium",
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        source = self._validate_video(input_path)
        text = str(channel_name or "").strip()
        image = self._validate_image(watermark_image) if watermark_image else None
        if not text and image is None:
            raise ValueError("channel_name or watermark_image is required")
        self._validate_options(
            position=position,
            image_position=image_position,
            font_size=font_size,
            color=color,
            opacity=opacity,
            margin=margin,
            image_width_ratio=image_width_ratio,
            crf=crf,
        )

        destination = self._resolve_output(source, output_path)
        self._validate_output(source, destination, overwrite)
        before = self.inspect(source)
        video_stream = self._video_stream(before)
        width = int(video_stream["width"])
        height = int(video_stream["height"])
        duration = self._duration(before, video_stream)
        scaled_font_size = max(12, int(round(font_size * height / 1080.0)))
        scale_factor = min(width / 1920.0, height / 1080.0)
        scaled_margin = max(4, int(round(margin * scale_factor)))

        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(
            f".{destination.stem}.{uuid.uuid4().hex}{destination.suffix}"
        )

        text_file: Optional[Path] = None
        try:
            command = [self.ffmpeg_binary, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source)]
            if image is not None:
                command.extend(["-loop", "1", "-i", str(image)])

            filter_parts: List[str] = []
            current_label = "0:v"
            if image is not None:
                logo_width = max(1, int(round(width * image_width_ratio)))
                logo_position = image_position or ("top-right" if text else position)
                logo_x, logo_y = self._position_expressions(logo_position, scaled_margin, image=True)
                filter_parts.extend(
                    [
                        f"[1:v]scale={logo_width}:-1,format=rgba,"
                        f"colorchannelmixer=aa={opacity}[logo]",
                        f"[{current_label}][logo]overlay={logo_x}:{logo_y}:format=auto[with_logo]",
                    ]
                )
                current_label = "with_logo"

            if text:
                temporary_text = tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    prefix="reel_quick_watermark_",
                    suffix=".txt",
                    dir=str(destination.parent),
                    delete=False,
                )
                with temporary_text:
                    temporary_text.write(text)
                text_file = Path(temporary_text.name)
                text_x, text_y = self._position_expressions(position, scaled_margin, image=False)
                drawtext_options = [
                    f"textfile='{self._escape_filter_path(text_file)}'",
                    f"fontsize={scaled_font_size}",
                    f"fontcolor={color}@{opacity}",
                    f"x={text_x}",
                    f"y={text_y}",
                ]
                if font_file is not None:
                    resolved_font = Path(font_file).expanduser().resolve()
                    if not resolved_font.is_file():
                        raise FileNotFoundError(f"font file not found: {resolved_font}")
                    drawtext_options.insert(0, f"fontfile='{self._escape_filter_path(resolved_font)}'")
                filter_parts.append(
                    f"[{current_label}]drawtext=" + ":".join(drawtext_options) + "[watermarked]"
                )
                current_label = "watermarked"

            command.extend(
                [
                    "-filter_complex",
                    ";".join(filter_parts),
                    "-map",
                    f"[{current_label}]",
                    "-map",
                    "0:a?",
                    "-map_metadata",
                    "0",
                    "-c:v",
                    "libx264",
                    "-crf",
                    str(crf),
                    "-preset",
                    preset,
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "copy",
                    "-movflags",
                    "+faststart",
                    "-t",
                    str(duration),
                    str(temporary),
                ]
            )
            self._run(command, "watermark render")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
            if text_file is not None:
                text_file.unlink(missing_ok=True)

        after = self.inspect(destination)
        verification = self._verify_streams(before, after)
        if not verification["passed"]:
            destination.unlink(missing_ok=True)
            raise RuntimeError(
                "watermark verification failed: " + "; ".join(verification["errors"])
            )

        return {
            "status": "success",
            "input_path": str(source),
            "output_path": str(destination),
            "channel_name": text or None,
            "watermark_image": str(image) if image else None,
            "position": position,
            "image_position": image_position or ("top-right" if text and image else position),
            "configured_font_size": font_size,
            "effective_font_size": scaled_font_size if text else None,
            "color": color if text else None,
            "opacity": opacity,
            "verification": verification,
        }

    def apply_batch(
        self,
        input_paths: Iterable[str | Path],
        output_directory: str | Path,
        **options: Any,
    ) -> List[Dict[str, Any]]:
        output_dir = Path(output_directory).expanduser().resolve()
        return [
            self.apply(
                video_path,
                output_path=output_dir
                / f"{Path(video_path).stem}_watermarked{Path(video_path).suffix.lower()}",
                **options,
            )
            for video_path in input_paths
        ]

    def _validate_video(self, video_path: str | Path) -> Path:
        path = Path(video_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"video file not found: {path}")
        if path.suffix.lower() not in self.SUPPORTED_VIDEO_EXTENSIONS:
            raise ValueError("supported video formats are MP4 and MOV")
        return path

    def _validate_image(self, image_path: str | Path) -> Path:
        path = Path(image_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"watermark image not found: {path}")
        if path.suffix.lower() not in self.SUPPORTED_IMAGE_EXTENSIONS:
            raise ValueError("watermark image must be PNG, JPEG, or WebP")
        return path

    def _validate_options(
        self,
        *,
        position: str,
        image_position: Optional[str],
        font_size: float,
        color: str,
        opacity: float,
        margin: int,
        image_width_ratio: float,
        crf: int,
    ) -> None:
        if position not in self.SUPPORTED_POSITIONS:
            raise ValueError(f"unsupported position: {position}")
        if image_position is not None and image_position not in self.SUPPORTED_POSITIONS:
            raise ValueError(f"unsupported image position: {image_position}")
        if font_size <= 0:
            raise ValueError("font_size must be greater than zero")
        if not self._COLOR_PATTERN.fullmatch(color):
            raise ValueError("color must be a name or #RRGGBB/#RRGGBBAA value")
        if not 0.0 <= opacity <= 1.0:
            raise ValueError("opacity must be between 0 and 1")
        if margin < 0:
            raise ValueError("margin must be zero or greater")
        if not 0.01 <= image_width_ratio <= 1.0:
            raise ValueError("image_width_ratio must be between 0.01 and 1.0")
        if not 0 <= crf <= 51:
            raise ValueError("crf must be between 0 and 51")

    def _resolve_output(self, source: Path, output_path: str | Path | None) -> Path:
        if output_path is not None:
            return Path(output_path).expanduser().resolve()
        return source.with_name(f"{source.stem}_watermarked{source.suffix.lower()}")

    def _validate_output(self, source: Path, destination: Path, overwrite: bool) -> None:
        if destination.suffix.lower() not in self.SUPPORTED_VIDEO_EXTENSIONS:
            raise ValueError("output must use an MP4 or MOV extension")
        if source == destination:
            raise ValueError("output path must be different from the original file")
        if destination.exists() and not overwrite:
            raise FileExistsError(f"output already exists: {destination}")

    def _position_expressions(self, position: str, margin: int, *, image: bool) -> tuple[str, str]:
        width_name = "overlay_w" if image else "text_w"
        height_name = "overlay_h" if image else "text_h"
        main_width = "main_w" if image else "w"
        main_height = "main_h" if image else "h"

        if position.endswith("left"):
            x_value = str(margin)
        elif position.endswith("right"):
            x_value = f"{main_width}-{width_name}-{margin}"
        else:
            x_value = f"({main_width}-{width_name})/2"

        if position.startswith("top"):
            y_value = str(margin)
        elif position.startswith("bottom"):
            y_value = f"{main_height}-{height_name}-{margin}"
        else:
            y_value = f"({main_height}-{height_name})/2"
        return x_value, y_value

    def _video_stream(self, probe: Dict[str, Any]) -> Dict[str, Any]:
        for stream in probe.get("streams", []):
            if stream.get("codec_type") == "video":
                return stream
        raise ValueError("input does not contain a video stream")

    def _duration(self, probe: Dict[str, Any], video_stream: Dict[str, Any]) -> float:
        raw_duration = probe.get("format", {}).get("duration") or video_stream.get("duration")
        try:
            duration = float(raw_duration)
        except (TypeError, ValueError) as exc:
            raise ValueError("input video duration could not be determined") from exc
        if duration <= 0:
            raise ValueError("input video duration must be greater than zero")
        return duration

    def _verify_streams(self, before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
        before_video = self._video_stream(before)
        after_video = self._video_stream(after)
        errors: List[str] = []
        before_size = (int(before_video["width"]), int(before_video["height"]))
        after_size = (int(after_video["width"]), int(after_video["height"]))
        if before_size != after_size:
            errors.append(f"resolution changed from {before_size} to {after_size}")
        before_audio = sum(1 for item in before.get("streams", []) if item.get("codec_type") == "audio")
        after_audio = sum(1 for item in after.get("streams", []) if item.get("codec_type") == "audio")
        if before_audio != after_audio:
            errors.append(f"audio stream count changed from {before_audio} to {after_audio}")
        return {
            "passed": not errors,
            "errors": errors,
            "resolution_before": list(before_size),
            "resolution_after": list(after_size),
            "audio_streams_before": before_audio,
            "audio_streams_after": after_audio,
        }

    def _escape_filter_path(self, path: Path) -> str:
        value = str(path)
        for character in ("\\", "'", ":", ",", "[", "]", ";"):
            value = value.replace(character, "\\" + character)
        return value

    def _run(self, command: List[str], operation: str) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(command, check=True, capture_output=True, text=True)
        except FileNotFoundError as exc:
            raise RuntimeError(f"{command[0]} is not installed or not available in PATH") from exc
        except subprocess.CalledProcessError as exc:
            details = (exc.stderr or exc.stdout or "unknown error").strip()
            self.logger.error("%s failed: %s", operation, details)
            raise RuntimeError(f"{operation} failed: {details}") from exc
