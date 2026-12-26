"""Wizard render validation and media regression tests."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from backend.main import generate_wizard_video
from backend.models.wizard_render import WizardGenerate
from backend.objects.text_overlayer import TextOverlayer


def payload(duration=2):
    def layer(text, start, end, position):
        return {'text': text, 'fontFamily': 'FreeSans', 'fontSize': 24, 'fontColor': '#FFFFFF', 'start': start, 'end': end, 'yPercent': {'top': 12, 'center': 50, 'bottom': 88}[position]}
    return WizardGenerate(asset_id='a' * 32, hookTitle=layer('Hook', 0, .4, 'top'), hookDescription=layer('Main', .4, 1.6, 'center'), watermark=layer('CTA', 1.6, duration, 'bottom'))


class WizardRenderTests(unittest.TestCase):
    def test_preview_font_size_scales_to_video_width(self):
        from backend.workers.wizard_render import _render_font_size
        self.assertEqual(_render_font_size(64, 1080), 192)
        self.assertEqual(_render_font_size(32, 720), 64)
        self.assertEqual(_render_font_size(24, 360), 24)

    def test_font_and_vertical_position_bounds(self):
        data = payload()
        data.hookTitle.fontSize = 8
        data.hookTitle.yPercent = 0
        self.assertEqual(data.hookTitle.fontSize, 8)
        from pydantic import ValidationError
        raw = data.model_dump()
        raw['hookTitle']['fontSize'] = 65
        with self.assertRaises(ValidationError):
            WizardGenerate(**raw)
        raw['hookTitle']['fontSize'] = 8
        raw['hookTitle']['yPercent'] = 101
        with self.assertRaises(ValidationError):
            WizardGenerate(**raw)

    def test_accepts_overlapping_layers_and_reuses_asset(self):
        data = payload()
        data.hookDescription.start = .1
        collection = MagicMock()
        collection.find_one.return_value = None
        db = MagicMock()
        db.videos = collection
        queue = MagicMock()
        queue.enqueue_job = AsyncMock(return_value=MagicMock(job_id='arq-id'))
        queue.close = AsyncMock()
        with patch('backend.main.get_db', return_value=db), patch('backend.main._get_wizard_asset', return_value=({}, Path('/tmp/source.mp4'))), patch('backend.objects.audio_denoise.service.probe', return_value={'format': {'duration': '2'}, 'streams': [{'codec_type': 'video'}]}), patch('backend.main.create_pool', new=AsyncMock(return_value=queue)), patch('backend.main._require_worker_health', new=AsyncMock()):
            result = asyncio.run(generate_wizard_video(data, 'a' * 20))
        self.assertEqual(result['status'], 'queued')
        self.assertEqual(collection.insert_one.call_count, 1)
        self.assertEqual(queue.enqueue_job.call_count, 1)

    def test_same_key_returns_existing_job_without_enqueue(self):
        import hashlib, json
        data = payload()
        snapshot = data.model_dump()
        fingerprint = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
        db = MagicMock()
        db.videos.find_one.return_value = {'video_id': 'existing', 'status': 'queued', 'wizard_fingerprint': fingerprint}
        with patch('backend.main.get_db', return_value=db), patch('backend.main._get_wizard_asset') as asset_lookup:
            result = asyncio.run(generate_wizard_video(data, 'c' * 20))
        self.assertEqual(result['job_id'], 'existing')
        asset_lookup.assert_not_called()
        db.videos.insert_one.assert_not_called()

    def test_rejects_invalid_timing(self):
        data = payload(3)
        db = MagicMock()
        db.videos.find_one.return_value = None
        with patch('backend.main.get_db', return_value=db), patch('backend.main._get_wizard_asset', return_value=({}, Path('/tmp/source.mp4'))), patch('backend.objects.audio_denoise.service.probe', return_value={'format': {'duration': '2'}, 'streams': [{'codec_type': 'video'}]}):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(generate_wizard_video(data, 'b' * 20))
        self.assertEqual(error.exception.status_code, 400)

    def test_overlay_overlap_allowed(self):
        renderer = TextOverlayer()
        result = renderer._normalize_and_validate_overlays([{'overlay_id': 'a', 'text': 'A', 'start_time': 0, 'end_time': 2}, {'overlay_id': 'b', 'text': 'B', 'start_time': 1, 'end_time': 3}], 3, 720, 1280)
        self.assertEqual(len(result), 2)

class OrientationTests(unittest.TestCase):
    def test_rotation_metadata_requires_normalization(self):
        from backend.workers.wizard_render import _has_display_rotation
        self.assertTrue(_has_display_rotation({'streams': [{'codec_type': 'video', 'tags': {'rotate': '270'}}]}))
        self.assertTrue(_has_display_rotation({'streams': [{'codec_type': 'video', 'side_data_list': [{'rotation': 90}]}]}))
        self.assertFalse(_has_display_rotation({'streams': [{'codec_type': 'video', 'tags': {'rotate': '0'}}]}))


class WorkerStateTests(unittest.TestCase):
    def test_completed_job_cannot_be_claimed_again(self):
        from backend.workers.wizard_render import _process_wizard_video
        db = MagicMock()
        db.videos.find_one_and_update.return_value = None
        with patch('backend.workers.wizard_render.get_db', return_value=db):
            self.assertFalse(_process_wizard_video({}, 'completed-id'))
        db.videos.find_one_and_update.assert_called_once()
        db.videos.update_one.assert_not_called()

    def test_stale_job_is_requeued(self):
        from backend.workers.wizard_render import recover_wizard_jobs
        from datetime import datetime, timedelta
        db = MagicMock()
        db.videos.find.return_value = [{'video_id': 'stale-id', 'status': 'processing', 'lease_until': datetime.utcnow() - timedelta(seconds=1), 'attempt_count': 1}]
        queue = MagicMock()
        queue.enqueue_job = AsyncMock()
        with patch('backend.workers.wizard_render.get_db', return_value=db):
            asyncio.run(recover_wizard_jobs({'redis': queue}))
        queue.enqueue_job.assert_awaited_once()
        self.assertEqual(db.videos.update_one.call_args.args[1]['$set']['status'], 'queued')
