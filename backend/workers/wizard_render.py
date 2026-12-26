"""Single-asset wizard rendering on the existing video ARQ queue."""
from __future__ import annotations

import os
import asyncio
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from uuid import uuid4

from backend.db import get_db
from backend.objects.audio_denoise.service import process_video as denoise
from backend.objects.audio_denoise.service import probe
from backend.objects.text_overlayer import TextOverlayer

OUTPUT_ROOT = Path(os.getenv('OUTPUT_FILES_LOCATION', './outputs'))
UPLOAD_ROOT = os.getenv('UPLOAD_FILES_LOCATION', './uploads')
WIZARD_PREVIEW_WIDTH = 360


def _render_font_size(preview_font_size: int, video_width: int) -> int:
    """Convert CSS pixels in the wizard preview to source-video pixels."""
    return max(1, round(preview_font_size * video_width / WIZARD_PREVIEW_WIDTH))


def _has_display_rotation(info: dict) -> bool:
    video = next((stream for stream in info.get('streams', []) if stream.get('codec_type') == 'video'), {})
    values = [video.get('tags', {}).get('rotate')]
    values += [entry.get('rotation') for entry in video.get('side_data_list', [])]
    return any(value is not None and float(value) % 360 != 0 for value in values)


def _stage(db, video_id, stage):
    db.videos.update_one({'video_id': video_id}, {'$set': {'stage': stage, 'modification_time': datetime.utcnow()}})


def _process_wizard_video(ctx, video_id: str) -> bool:
    db = get_db()
    now = datetime.utcnow()
    lease = uuid4().hex
    claim = db.videos.find_one_and_update(
        {'video_id': video_id, 'wizard_job': True, '$or': [{'status': 'queued'}, {'status': 'processing', 'lease_until': {'$lt': now}}]},
        {'$set': {'status': 'processing', 'stage': 'validating', 'lease': lease, 'lease_until': now + timedelta(hours=2), 'modification_time': now}, '$inc': {'attempt_count': 1}},
    )
    if not claim:
        return False
    config = claim['wizard_config']
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    temporary = []
    try:
        asset = db.wizard_video_assets.find_one({'asset_id': config['asset_id']})
        if not asset:
            raise ValueError('Source video is no longer available')
        root = Path(UPLOAD_ROOT).resolve()
        source = (root / asset['stored_name']).resolve()
        if source.parent != root or not source.is_file() or source.is_symlink():
            raise ValueError('Source video is no longer available')
        current = source
        if config['noise_reduction']:
            _stage(db, video_id, 'denoising')
            result = denoise(str(source), upload_root=UPLOAD_ROOT, output_root=str(OUTPUT_ROOT), engine_name=config['engine'], job_id=video_id)
            current = Path(result['output_file_path'])
            temporary.append(current)
        # MoviePy reads encoded dimensions but ignores display rotation metadata.
        # Physically rotate before placing text so portrait phone footage stays portrait.
        if _has_display_rotation(probe(current)):
            _stage(db, video_id, 'normalizing_orientation')
            oriented = OUTPUT_ROOT / f'{video_id}.oriented.mp4'
            temporary.append(oriented)
            subprocess.run(['ffmpeg', '-y', '-nostdin', '-v', 'error', '-i', str(current), '-map', '0:v:0', '-map', '0:a?', '-c:v', 'libx264', '-c:a', 'aac', '-metadata:s:v:0', 'rotate=0', '-movflags', '+faststart', str(oriented)], check=True, timeout=3600)
            current = oriented
        video_stream = next((stream for stream in probe(current).get('streams', []) if stream.get('codec_type') == 'video'), None)
        if not video_stream or not video_stream.get('width'):
            raise ValueError('Source video dimensions are unavailable')
        video_width = int(video_stream['width'])
        layers = []
        for key in ('hookTitle', 'hookDescription', 'watermark'):
            item = config[key]
            if item['text'].strip():
                layers.append({'overlay_id': key, 'text': item['text'], 'start_time': item['start'], 'end_time': item['end'], 'position': {'preset': 'vertical_percent', 'y': item['yPercent']}, 'style': {'font_family': item['fontFamily'], 'font_size': _render_font_size(item['fontSize'], video_width), 'text_color': item['fontColor']}})
        partial = OUTPUT_ROOT / f'{video_id}.partial.mp4'
        temporary.append(partial)
        _stage(db, video_id, 'rendering_overlays' if layers else 'encoding')
        if layers:
            result = TextOverlayer().apply_text_overlays(video_id, str(current), layers, str(partial))
            if result['status'] != 'success':
                raise RuntimeError('Text rendering failed')
        else:
            subprocess.run(['ffmpeg', '-y', '-nostdin', '-v', 'error', '-i', str(current), '-c:v', 'libx264', '-c:a', 'aac', '-movflags', '+faststart', str(partial)], check=True, timeout=3600)
        info = probe(partial)
        streams = info.get('streams') or []
        if not any(stream.get('codec_type') == 'video' for stream in streams):
            raise RuntimeError('Output has no video')
        source_has_audio = any(stream.get('codec_type') == 'audio' for stream in probe(source).get('streams') or [])
        if source_has_audio and not any(stream.get('codec_type') == 'audio' for stream in streams):
            raise RuntimeError('Output has no audio')
        _stage(db, video_id, 'publishing')
        final = OUTPUT_ROOT / f'{video_id}.mp4'
        os.replace(partial, final)
        db.videos.update_one({'video_id': video_id, 'lease': lease}, {'$set': {'status': 'completed', 'stage': 'completed', 'output_file_location': str(final.resolve()), 'video_size': str(final.stat().st_size), 'error_reason': None, 'modification_time': datetime.utcnow()}, '$unset': {'lease': '', 'lease_until': ''}})
        return True
    except Exception:
        db.videos.update_one({'video_id': video_id, 'lease': lease}, {'$set': {'status': 'failed', 'stage': 'failed', 'error_reason': 'Video processing failed. Please retry.', 'modification_time': datetime.utcnow()}, '$unset': {'lease': '', 'lease_until': ''}})
        return False
    finally:
        for path in temporary:
            path.unlink(missing_ok=True)

async def process_wizard_video(ctx, video_id: str) -> bool:
    return await asyncio.to_thread(_process_wizard_video, ctx, video_id)


async def recover_wizard_jobs(ctx) -> None:
    """Requeue abandoned claims and submissions after worker restart."""
    from backend.workers.queue_names import VIDEO_QUEUE_NAME
    db = get_db()
    now = datetime.utcnow()
    stale = db.videos.find({'wizard_job': True, '$or': [{'status': 'queued', 'modification_time': {'$lt': now - timedelta(minutes=2)}}, {'status': 'processing', 'lease_until': {'$lt': now}}]})
    redis = ctx.get('redis')
    for doc in stale:
        video_id = doc['video_id']
        attempts = int(doc.get('attempt_count') or 0)
        if attempts >= 3:
            db.videos.update_one({'video_id': video_id, 'status': {'$in': ['queued', 'processing']}}, {'$set': {'status': 'failed', 'stage': 'retry_exhausted', 'error_reason': 'Processing stopped. Please retry.', 'modification_time': now}})
            continue
        db.videos.update_one({'video_id': video_id, 'status': {'$in': ['queued', 'processing']}}, {'$set': {'status': 'queued', 'stage': 'queued', 'modification_time': now}, '$unset': {'lease': '', 'lease_until': ''}})
        await redis.enqueue_job('process_wizard_video', video_id, _queue_name=VIDEO_QUEUE_NAME)
