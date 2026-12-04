"""CLI harness for testing ReelQuick metadata and watermark classes."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.objects.image_watermarker import ImageWatermarker
from backend.objects.media_metadata import ImageMetadata, MediaMetadata, MediaMetadataConfig
from backend.objects.video_watermarker import VideoWatermarker


POSITIONS = sorted(VideoWatermarker.SUPPORTED_POSITIONS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Apply and verify video metadata and channel branding.",
    )
    media = parser.add_mutually_exclusive_group(required=True)
    media.add_argument("--video", nargs="+", help="One or more MP4/MOV input files")
    media.add_argument("--image", nargs="+", help="One or more JPEG/PNG/WebP input files")
    parser.add_argument("--output-dir", default="./output_files", help="Output directory")
    parser.add_argument("--channel-name", help="Persistent channel-name watermark")
    parser.add_argument("--watermark-image", help="PNG, JPEG, or WebP logo")
    parser.add_argument("--position", choices=POSITIONS, default="bottom-right")
    parser.add_argument("--image-position", choices=POSITIONS)
    parser.add_argument("--font-size", type=float, default=48.0, help="Size at 1080px height")
    parser.add_argument("--font-file", help="Optional TTF/OTF font file")
    parser.add_argument("--color", default="#FFFFFF")
    parser.add_argument("--opacity", type=float, default=0.75)
    parser.add_argument("--margin", type=int, default=32)
    parser.add_argument("--image-width-ratio", type=float, default=0.15)
    parser.add_argument("--crf", type=int, default=18)
    parser.add_argument("--preset", default="medium")

    parser.add_argument("--title")
    parser.add_argument("--author")
    parser.add_argument("--copyright")
    parser.add_argument("--description")
    parser.add_argument("--keywords", help="Comma-separated keywords")
    parser.add_argument("--website-url")
    parser.add_argument("--instagram-url")
    parser.add_argument("--keep-gps", action="store_true", help="Do not remove location metadata")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--metadata-only", action="store_true")
    mode.add_argument("--watermark-only", action="store_true")
    mode.add_argument("--inspect-only", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    return parser


def metadata_config(args: argparse.Namespace) -> MediaMetadataConfig:
    keywords: Sequence[str] = tuple(
        item.strip() for item in (args.keywords or "").split(",") if item.strip()
    )
    return MediaMetadataConfig(
        title=args.title,
        author=args.author,
        copyright=args.copyright,
        description=args.description,
        keywords=keywords,
        website_url=args.website_url,
        instagram_url=args.instagram_url,
    )


def process_video(
    raw_video_path: str,
    args: argparse.Namespace,
    metadata: MediaMetadata,
    watermarker: VideoWatermarker,
    output_dir: Path,
) -> Dict[str, Any]:
    source = Path(raw_video_path).expanduser().resolve()
    if args.inspect_only:
        return {"input_path": str(source), "inspection": metadata.inspect(source)}

    wants_watermark = not args.metadata_only
    has_watermark = bool(args.channel_name or args.watermark_image)
    if wants_watermark and not has_watermark:
        if args.watermark_only:
            raise ValueError("--watermark-only requires --channel-name or --watermark-image")
        wants_watermark = False

    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = source.suffix.lower()
    if args.watermark_only:
        final_output = output_dir / f"{source.stem}_watermarked{suffix}"
        return {
            "watermark": watermarker.apply(
                source,
                channel_name=args.channel_name,
                watermark_image=args.watermark_image,
                output_path=final_output,
                position=args.position,
                image_position=args.image_position,
                font_size=args.font_size,
                font_file=args.font_file,
                color=args.color,
                opacity=args.opacity,
                margin=args.margin,
                image_width_ratio=args.image_width_ratio,
                crf=args.crf,
                preset=args.preset,
                overwrite=args.overwrite,
            )
        }

    final_label = "branded" if wants_watermark else "metadata"
    final_output = output_dir / f"{source.stem}_{final_label}{suffix}"
    watermark_result = None
    metadata_input = source

    with tempfile.TemporaryDirectory(prefix="reel_quick_branding_", dir=str(output_dir)) as temp_dir:
        if wants_watermark:
            intermediate = Path(temp_dir) / f"{source.stem}_watermarked{suffix}"
            watermark_result = watermarker.apply(
                source,
                channel_name=args.channel_name,
                watermark_image=args.watermark_image,
                output_path=intermediate,
                position=args.position,
                image_position=args.image_position,
                font_size=args.font_size,
                font_file=args.font_file,
                color=args.color,
                opacity=args.opacity,
                margin=args.margin,
                image_width_ratio=args.image_width_ratio,
                crf=args.crf,
                preset=args.preset,
            )
            metadata_input = intermediate

        metadata_result = metadata.apply(
            metadata_input,
            metadata_config(args),
            final_output,
            exclude_gps=not args.keep_gps,
            overwrite=args.overwrite,
        )

        if watermark_result is not None:
            watermark_result["output_path"] = str(final_output)
            watermark_result["combined_with_metadata"] = True

    return {"watermark": watermark_result, "metadata": metadata_result}


def process_image(
    raw_image_path: str,
    args: argparse.Namespace,
    metadata: ImageMetadata,
    watermarker: ImageWatermarker,
    output_dir: Path,
) -> Dict[str, Any]:
    source = Path(raw_image_path).expanduser().resolve()
    if args.inspect_only:
        return {"input_path": str(source), "inspection": metadata.inspect(source)}

    wants_watermark = not args.metadata_only
    has_watermark = bool(args.channel_name or args.watermark_image)
    if wants_watermark and not has_watermark:
        if args.watermark_only:
            raise ValueError("--watermark-only requires --channel-name or --watermark-image")
        wants_watermark = False

    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = source.suffix.lower()
    watermark_options = {
        "channel_name": args.channel_name,
        "watermark_image": args.watermark_image,
        "position": args.position,
        "image_position": args.image_position,
        "font_size": args.font_size,
        "font_file": args.font_file,
        "color": args.color,
        "opacity": args.opacity,
        "margin": args.margin,
        "image_width_ratio": args.image_width_ratio,
    }

    if args.watermark_only:
        final_output = output_dir / f"{source.stem}_watermarked{suffix}"
        return {
            "watermark": watermarker.apply(
                source,
                output_path=final_output,
                overwrite=args.overwrite,
                **watermark_options,
            )
        }

    final_label = "branded" if wants_watermark else "metadata"
    final_output = output_dir / f"{source.stem}_{final_label}{suffix}"
    watermark_result = None
    metadata_input = source

    with tempfile.TemporaryDirectory(prefix="reel_quick_image_branding_", dir=str(output_dir)) as temp_dir:
        if wants_watermark:
            intermediate = Path(temp_dir) / f"{source.stem}_watermarked{suffix}"
            watermark_result = watermarker.apply(
                source,
                output_path=intermediate,
                **watermark_options,
            )
            metadata_input = intermediate

        metadata_result = metadata.apply(
            metadata_input,
            metadata_config(args),
            final_output,
            exclude_gps=not args.keep_gps,
            overwrite=args.overwrite,
        )
        if watermark_result is not None:
            watermark_result["output_path"] = str(final_output)
            watermark_result["combined_with_metadata"] = True

    return {"watermark": watermark_result, "metadata": metadata_result}


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    output_dir = Path(args.output_dir).expanduser().resolve()
    results: List[Dict[str, Any]] = []
    failed = False

    if args.video:
        media_kind = "video"
        paths = args.video
        metadata_processor: Any = MediaMetadata()
        watermark_processor: Any = VideoWatermarker()
        processor = process_video
    else:
        media_kind = "image"
        paths = args.image
        metadata_processor = ImageMetadata()
        watermark_processor = ImageWatermarker()
        processor = process_image

    for media_path in paths:
        try:
            result = processor(
                media_path,
                args,
                metadata_processor,
                watermark_processor,
                output_dir,
            )
            results.append(
                {media_kind: media_path, "status": "success", "result": result}
            )
        except Exception as exc:
            failed = True
            results.append({media_kind: media_path, "status": "failed", "error": str(exc)})

    print(json.dumps({"results": results}, indent=2, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
