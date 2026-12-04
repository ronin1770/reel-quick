"""Apply scalable text and logo watermarks to standalone images."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from PIL import Image, ImageDraw, ImageFont


class ImageWatermarker:
    """Render channel text and/or a logo onto JPEG, PNG, or WebP images."""

    SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
    SUPPORTED_POSITIONS = {
        "top-left",
        "top-center",
        "top-right",
        "center",
        "bottom-left",
        "bottom-center",
        "bottom-right",
    }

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
        overwrite: bool = False,
        **_: Any,
    ) -> Dict[str, Any]:
        source = self._validate_image(input_path, "input image")
        logo_path = self._validate_image(watermark_image, "watermark image") if watermark_image else None
        text = str(channel_name or "").strip()
        if not text and logo_path is None:
            raise ValueError("channel_name or watermark_image is required")
        if position not in self.SUPPORTED_POSITIONS:
            raise ValueError(f"unsupported position: {position}")
        if image_position is not None and image_position not in self.SUPPORTED_POSITIONS:
            raise ValueError(f"unsupported image position: {image_position}")
        if not 0.0 <= opacity <= 1.0:
            raise ValueError("opacity must be between 0 and 1")
        if font_size <= 0 or margin < 0 or not 0.01 <= image_width_ratio <= 1.0:
            raise ValueError("invalid watermark size or margin")

        destination = self._resolve_output(source, output_path)
        self._validate_output(source, destination, overwrite)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(
            f".{destination.stem}.{uuid.uuid4().hex}{destination.suffix}"
        )

        try:
            with Image.open(source) as original:
                original.load()
                exif = original.getexif()
                icc_profile = original.info.get("icc_profile")
                canvas = original.convert("RGBA")
                width, height = canvas.size
                scale_factor = min(width / 1920.0, height / 1080.0)
                scaled_margin = max(4, int(round(margin * scale_factor)))
                effective_font_size = max(12, int(round(font_size * height / 1080.0)))

                if logo_path is not None:
                    with Image.open(logo_path) as raw_logo:
                        logo = raw_logo.convert("RGBA")
                        target_width = max(1, int(round(width * image_width_ratio)))
                        target_height = max(1, int(round(logo.height * target_width / logo.width)))
                        logo = logo.resize((target_width, target_height), Image.Resampling.LANCZOS)
                        alpha = logo.getchannel("A").point(lambda value: int(value * opacity))
                        logo.putalpha(alpha)
                        logo_position = image_position or ("top-right" if text else position)
                        logo_xy = self._position(logo_position, canvas.size, logo.size, scaled_margin)
                        canvas.alpha_composite(logo, logo_xy)

                if text:
                    font = self._font(font_file, effective_font_size)
                    draw = ImageDraw.Draw(canvas)
                    box = draw.textbbox((0, 0), text, font=font, stroke_width=1)
                    text_size = (box[2] - box[0], box[3] - box[1])
                    text_xy = self._position(position, canvas.size, text_size, scaled_margin)
                    fill = self._rgba(color, opacity)
                    draw.text(
                        text_xy,
                        text,
                        font=font,
                        fill=fill,
                        stroke_width=max(1, effective_font_size // 24),
                        stroke_fill=(0, 0, 0, int(255 * opacity)),
                    )

                save_image = canvas.convert("RGB") if destination.suffix.lower() in {".jpg", ".jpeg"} else canvas
                save_options: Dict[str, Any] = {"exif": exif.tobytes()}
                if icc_profile:
                    save_options["icc_profile"] = icc_profile
                if destination.suffix.lower() in {".jpg", ".jpeg"}:
                    save_options.update({"quality": 95, "subsampling": 0})
                elif destination.suffix.lower() == ".webp":
                    save_options.update({"quality": 95, "method": 6})
                save_image.save(temporary, **save_options)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

        with Image.open(destination) as result_image:
            output_size = result_image.size
        if output_size != (width, height):
            destination.unlink(missing_ok=True)
            raise RuntimeError("image dimensions changed during watermarking")

        return {
            "status": "success",
            "input_path": str(source),
            "output_path": str(destination),
            "channel_name": text or None,
            "watermark_image": str(logo_path) if logo_path else None,
            "position": position,
            "image_position": image_position or ("top-right" if text and logo_path else position),
            "effective_font_size": effective_font_size if text else None,
            "verification": {
                "passed": True,
                "dimensions_before": [width, height],
                "dimensions_after": list(output_size),
            },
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
                path,
                output_path=output_dir / f"{Path(path).stem}_watermarked{Path(path).suffix.lower()}",
                **options,
            )
            for path in input_paths
        ]

    def _validate_image(self, image_path: str | Path, label: str) -> Path:
        path = Path(image_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"{label} not found: {path}")
        if path.suffix.lower() not in self.SUPPORTED_EXTENSIONS:
            raise ValueError(f"{label} must be JPEG, PNG, or WebP")
        return path

    def _resolve_output(self, source: Path, output_path: str | Path | None) -> Path:
        if output_path is not None:
            return Path(output_path).expanduser().resolve()
        return source.with_name(f"{source.stem}_watermarked{source.suffix.lower()}")

    def _validate_output(self, source: Path, destination: Path, overwrite: bool) -> None:
        if destination.suffix.lower() not in self.SUPPORTED_EXTENSIONS:
            raise ValueError("output must use a JPEG, PNG, or WebP extension")
        if source == destination:
            raise ValueError("output path must be different from the original file")
        if destination.exists() and not overwrite:
            raise FileExistsError(f"output already exists: {destination}")

    def _font(self, font_file: str | Path | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        if font_file:
            path = Path(font_file).expanduser().resolve()
            if not path.is_file():
                raise FileNotFoundError(f"font file not found: {path}")
            return ImageFont.truetype(str(path), size)
        try:
            return ImageFont.truetype("DejaVuSans.ttf", size)
        except OSError:
            return ImageFont.load_default()

    def _position(
        self,
        position: str,
        canvas_size: tuple[int, int],
        item_size: tuple[int, int],
        margin: int,
    ) -> tuple[int, int]:
        canvas_width, canvas_height = canvas_size
        item_width, item_height = item_size
        if position.endswith("left"):
            x = margin
        elif position.endswith("right"):
            x = canvas_width - item_width - margin
        else:
            x = (canvas_width - item_width) // 2
        if position.startswith("top"):
            y = margin
        elif position.startswith("bottom"):
            y = canvas_height - item_height - margin
        else:
            y = (canvas_height - item_height) // 2
        return max(0, x), max(0, y)

    def _rgba(self, color: str, opacity: float) -> tuple[int, int, int, int]:
        probe = Image.new("RGBA", (1, 1))
        try:
            ImageDraw.Draw(probe).point((0, 0), fill=color)
        except ValueError as exc:
            raise ValueError(f"unsupported color: {color}") from exc
        red, green, blue, _ = probe.getpixel((0, 0))
        return red, green, blue, int(round(255 * opacity))
