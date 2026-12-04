"""Read, write, and verify metadata for MP4 and MOV media files."""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from PIL import ExifTags, Image

from backend.logger import get_logger


@dataclass(frozen=True)
class MediaMetadataConfig:
    """User-controlled metadata fields for a video container."""

    title: Optional[str] = None
    author: Optional[str] = None
    copyright: Optional[str] = None
    description: Optional[str] = None
    keywords: Sequence[str] = field(default_factory=tuple)
    website_url: Optional[str] = None
    instagram_url: Optional[str] = None

    def as_tags(self) -> Dict[str, str]:
        tags: Dict[str, str] = {}
        scalar_fields = {
            "title": self.title,
            "author": self.author,
            "copyright": self.copyright,
            "description": self.description,
        }
        for key, value in scalar_fields.items():
            normalized = str(value).strip() if value is not None else ""
            if normalized:
                tags[key] = normalized

        normalized_keywords = [str(item).strip() for item in self.keywords if str(item).strip()]
        if normalized_keywords:
            tags["keywords"] = ", ".join(normalized_keywords)

        website = str(self.website_url).strip() if self.website_url else ""
        instagram = str(self.instagram_url).strip() if self.instagram_url else ""
        if website:
            tags["website"] = website
            tags["source"] = website
        if instagram:
            tags["instagram"] = instagram

        links = []
        if website:
            links.append(f"Website: {website}")
        if instagram:
            links.append(f"Instagram: {instagram}")
        if links:
            existing_description = tags.get("description", "").strip()
            tags["description"] = "\n".join(
                part for part in (existing_description, *links) if part
            )
            tags["comment"] = " | ".join(links)

        return tags


class MediaMetadata:
    """Metadata processor that uses FFprobe/FFmpeg without re-encoding streams."""

    SUPPORTED_EXTENSIONS = {".mp4", ".mov"}
    _STRUCTURAL_TAGS = {
        "major_brand",
        "minor_version",
        "compatible_brands",
        "encoder",
    }
    _GPS_MARKERS = (
        "gps",
        "location",
        "latitude",
        "longitude",
        "altitude",
        "iso6709",
    )

    def __init__(self, ffmpeg_binary: str = "ffmpeg", ffprobe_binary: str = "ffprobe") -> None:
        self.ffmpeg_binary = ffmpeg_binary
        self.ffprobe_binary = ffprobe_binary
        self.logger = get_logger(
            name="reel_quick_media_metadata",
            service="video_metadata",
        )

    def inspect(self, media_path: str | Path) -> Dict[str, Any]:
        """Return FFprobe container, stream, and metadata information."""
        path = self._validate_input(media_path)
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
        config: MediaMetadataConfig,
        output_path: str | Path | None = None,
        *,
        exclude_gps: bool = True,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        """Copy media streams and write filtered metadata to a separate file."""
        source = self._validate_input(input_path)
        destination = self._resolve_output(source, output_path, "metadata")
        self._validate_output(source, destination, overwrite)

        before = self.inspect(source)
        existing_tags = dict(before.get("format", {}).get("tags", {}) or {})
        preserved_tags = self._filter_existing_tags(existing_tags, exclude_gps=exclude_gps)
        requested_tags = config.as_tags()
        final_tags = {**preserved_tags, **requested_tags}

        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(
            f".{destination.stem}.{uuid.uuid4().hex}{destination.suffix}"
        )
        command = [
            self.ffmpeg_binary,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-map",
            "0",
            "-map_metadata",
            "-1",
            "-c",
            "copy",
        ]
        for key, value in sorted(final_tags.items()):
            command.extend(["-metadata", f"{key}={value}"])
        command.extend(["-movflags", "+use_metadata_tags+faststart", str(temporary)])

        try:
            self._run(command, "metadata write")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

        after = self.inspect(destination)
        after_tags = dict(after.get("format", {}).get("tags", {}) or {})
        verification = self._verify(
            requested_tags,
            after_tags,
            before,
            after,
            exclude_gps=exclude_gps,
        )
        if not verification["passed"]:
            destination.unlink(missing_ok=True)
            raise RuntimeError(
                "metadata verification failed: " + "; ".join(verification["errors"])
            )

        return {
            "status": "success",
            "input_path": str(source),
            "output_path": str(destination),
            "metadata_before": existing_tags,
            "metadata_after": after_tags,
            "verification": verification,
        }

    def apply_batch(
        self,
        input_paths: Iterable[str | Path],
        config: MediaMetadataConfig,
        output_directory: str | Path,
        *,
        exclude_gps: bool = True,
        overwrite: bool = False,
    ) -> List[Dict[str, Any]]:
        output_dir = Path(output_directory).expanduser().resolve()
        return [
            self.apply(
                media_path,
                config,
                output_dir / f"{Path(media_path).stem}_metadata{Path(media_path).suffix.lower()}",
                exclude_gps=exclude_gps,
                overwrite=overwrite,
            )
            for media_path in input_paths
        ]

    def _validate_input(self, media_path: str | Path) -> Path:
        path = Path(media_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"media file not found: {path}")
        if path.suffix.lower() not in self.SUPPORTED_EXTENSIONS:
            raise ValueError("supported media formats are MP4 and MOV")
        return path

    def _resolve_output(
        self,
        source: Path,
        output_path: str | Path | None,
        suffix: str,
    ) -> Path:
        if output_path is not None:
            return Path(output_path).expanduser().resolve()
        return source.with_name(f"{source.stem}_{suffix}{source.suffix.lower()}")

    def _validate_output(self, source: Path, destination: Path, overwrite: bool) -> None:
        if destination.suffix.lower() not in self.SUPPORTED_EXTENSIONS:
            raise ValueError("output must use an MP4 or MOV extension")
        if source == destination:
            raise ValueError("output path must be different from the original file")
        if destination.exists() and not overwrite:
            raise FileExistsError(f"output already exists: {destination}")

    def _filter_existing_tags(
        self,
        tags: Dict[str, Any],
        *,
        exclude_gps: bool,
    ) -> Dict[str, str]:
        filtered: Dict[str, str] = {}
        for raw_key, raw_value in tags.items():
            key = str(raw_key).strip()
            lowered = key.lower()
            if not key or lowered in self._STRUCTURAL_TAGS:
                continue
            if exclude_gps and any(marker in lowered for marker in self._GPS_MARKERS):
                continue
            filtered[key] = str(raw_value)
        return filtered

    def _verify(
        self,
        requested: Dict[str, str],
        actual: Dict[str, Any],
        before_probe: Dict[str, Any],
        after_probe: Dict[str, Any],
        *,
        exclude_gps: bool,
    ) -> Dict[str, Any]:
        normalized_actual = {str(key).lower(): str(value) for key, value in actual.items()}
        errors: List[str] = []
        for key, expected in requested.items():
            actual_value = normalized_actual.get(key.lower())
            if actual_value != expected:
                errors.append(f"{key} expected {expected!r}, found {actual_value!r}")
        if exclude_gps:
            remaining = [
                key
                for key in normalized_actual
                if any(marker in key for marker in self._GPS_MARKERS)
            ]
            if remaining:
                errors.append("location metadata remains: " + ", ".join(remaining))

        streams_before = [
            self._stream_signature(stream) for stream in before_probe.get("streams", [])
        ]
        streams_after = [
            self._stream_signature(stream) for stream in after_probe.get("streams", [])
        ]
        if streams_before != streams_after:
            errors.append("media stream properties changed during metadata write")

        return {
            "passed": not errors,
            "errors": errors,
            "streams_before": streams_before,
            "streams_after": streams_after,
        }

    def _stream_signature(self, stream: Dict[str, Any]) -> Dict[str, Any]:
        keys = (
            "codec_type",
            "codec_name",
            "width",
            "height",
            "sample_rate",
            "channels",
        )
        return {key: stream[key] for key in keys if key in stream}

    def _run(self, command: List[str], operation: str) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
            )
        except FileNotFoundError as exc:
            raise RuntimeError(f"{command[0]} is not installed or not available in PATH") from exc
        except subprocess.CalledProcessError as exc:
            details = (exc.stderr or exc.stdout or "unknown error").strip()
            self.logger.error("%s failed: %s", operation, details)
            raise RuntimeError(f"{operation} failed: {details}") from exc


class ImageMetadata:
    """Preserve and update EXIF metadata on standalone image files."""

    SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
    _EXIF_FIELDS = {
        "description": 270,
        "author": 315,
        "copyright": 33432,
        "title": 40091,
        "comment": 40092,
        "keywords": 40094,
    }
    _GPS_INFO_TAG = 34853

    def inspect(self, image_path: str | Path) -> Dict[str, Any]:
        path = self._validate_input(image_path)
        with Image.open(path) as image:
            exif = image.getexif()
            tags = {
                ExifTags.TAGS.get(tag_id, str(tag_id)): self._serialize_exif_value(value)
                for tag_id, value in exif.items()
            }
            return {
                "format": image.format,
                "mode": image.mode,
                "width": image.width,
                "height": image.height,
                "metadata": tags,
            }

    def apply(
        self,
        input_path: str | Path,
        config: MediaMetadataConfig,
        output_path: str | Path | None = None,
        *,
        exclude_gps: bool = True,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        source = self._validate_input(input_path)
        destination = self._resolve_output(source, output_path)
        self._validate_output(source, destination, overwrite)
        before = self.inspect(source)
        requested = config.as_tags()

        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(
            f".{destination.stem}.{uuid.uuid4().hex}{destination.suffix}"
        )
        try:
            with Image.open(source) as image:
                image.load()
                exif = image.getexif()
                if exclude_gps and self._GPS_INFO_TAG in exif:
                    del exif[self._GPS_INFO_TAG]

                for field in ("title", "author", "copyright", "description", "keywords"):
                    value = requested.get(field)
                    if not value:
                        continue
                    tag_id = self._EXIF_FIELDS[field]
                    exif[tag_id] = self._encode_windows_exif(value) if tag_id >= 40091 else value

                links = " | ".join(
                    part
                    for part in (
                        f"Website: {requested['website']}" if requested.get("website") else "",
                        f"Instagram: {requested['instagram']}" if requested.get("instagram") else "",
                    )
                    if part
                )
                if links:
                    exif[self._EXIF_FIELDS["comment"]] = self._encode_windows_exif(links)

                save_options: Dict[str, Any] = {"exif": exif.tobytes()}
                if image.info.get("icc_profile"):
                    save_options["icc_profile"] = image.info["icc_profile"]
                if destination.suffix.lower() in {".jpg", ".jpeg"}:
                    save_options.update({"quality": "keep", "subsampling": "keep"})
                elif destination.suffix.lower() == ".webp":
                    save_options.update({"quality": 95, "method": 6})
                image.save(temporary, **save_options)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

        after = self.inspect(destination)
        errors: List[str] = []
        if (before["width"], before["height"]) != (after["width"], after["height"]):
            errors.append("image dimensions changed")
        if exclude_gps and "GPSInfo" in after["metadata"]:
            errors.append("GPS metadata remains")
        verification = {"passed": not errors, "errors": errors}
        if errors:
            destination.unlink(missing_ok=True)
            raise RuntimeError("image metadata verification failed: " + "; ".join(errors))

        return {
            "status": "success",
            "input_path": str(source),
            "output_path": str(destination),
            "metadata_before": before["metadata"],
            "metadata_after": after["metadata"],
            "verification": verification,
        }

    def apply_batch(
        self,
        input_paths: Iterable[str | Path],
        config: MediaMetadataConfig,
        output_directory: str | Path,
        **options: Any,
    ) -> List[Dict[str, Any]]:
        output_dir = Path(output_directory).expanduser().resolve()
        return [
            self.apply(
                path,
                config,
                output_dir / f"{Path(path).stem}_metadata{Path(path).suffix.lower()}",
                **options,
            )
            for path in input_paths
        ]

    def _validate_input(self, image_path: str | Path) -> Path:
        path = Path(image_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"image file not found: {path}")
        if path.suffix.lower() not in self.SUPPORTED_EXTENSIONS:
            raise ValueError("supported image formats are JPEG, PNG, and WebP")
        return path

    def _resolve_output(self, source: Path, output_path: str | Path | None) -> Path:
        if output_path is not None:
            return Path(output_path).expanduser().resolve()
        return source.with_name(f"{source.stem}_metadata{source.suffix.lower()}")

    def _validate_output(self, source: Path, destination: Path, overwrite: bool) -> None:
        if destination.suffix.lower() not in self.SUPPORTED_EXTENSIONS:
            raise ValueError("output must use a JPEG, PNG, or WebP extension")
        if source == destination:
            raise ValueError("output path must be different from the original file")
        if destination.exists() and not overwrite:
            raise FileExistsError(f"output already exists: {destination}")

    def _encode_windows_exif(self, value: str) -> bytes:
        return (value + "\x00").encode("utf-16le")

    def _serialize_exif_value(self, value: Any) -> Any:
        if isinstance(value, bytes):
            try:
                return value.decode("utf-16le").rstrip("\x00")
            except UnicodeDecodeError:
                return value.hex()
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        return str(value)
