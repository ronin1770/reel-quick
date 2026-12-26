"""MCP-01 shared service and demo policy tests."""
import asyncio
import unittest
from unittest.mock import MagicMock

from config import parse_demo_site
from backend.services.reel_service import (
    DraftCreate, DraftUpdate, FeaturePolicy, PrincipalContext, ReelError, ReelService,
)
from backend.main import reel_capabilities
import json
from unittest.mock import patch
from starlette.requests import Request
from backend.main import add_request_id, on_startup


LAYER = {"text": "Hook", "fontFamily": "FreeSans", "fontSize": 24,
         "fontColor": "#FFFFFF", "start": 0, "end": 1, "yPercent": 50}
CONFIG = {"asset_id": "a" * 32, "hookTitle": LAYER,
          "hookDescription": {**LAYER, "text": ""}, "watermark": {**LAYER, "text": ""}}


class ReelServiceTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.principal = PrincipalContext()
        self.service = ReelService(self.db, FeaturePolicy(False, True), self.principal)
        self.db.wizard_video_assets.find_one.return_value = {
            "asset_id": "a" * 32, "principal_id": self.principal.principal_id}

    def test_demo_parse_and_policy(self):
        self.assertFalse(parse_demo_site(None))
        self.assertFalse(parse_demo_site("0"))
        self.assertTrue(parse_demo_site("1"))
        for invalid in ("true", "2", "", " 1"):
            with self.assertRaises(ValueError):
                parse_demo_site(invalid)
        demo = ReelService(self.db, FeaturePolicy(True, True), self.principal)
        for feature in ("upload", "render", "noise_reduction", "mcp"):
            with self.assertRaises(ReelError) as raised:
                demo.require(feature)
            self.assertEqual(raised.exception.code, "UNSUPPORTED_CAPABILITY")
        self.assertFalse(demo.policy.public()["features"]["render"])
        self.assertTrue(self.service.policy.public()["features"]["render"])
        response = reel_capabilities()
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(json.loads(response.body)["features"]["mcp"], False)

    def test_demo_http_blocks_private_routes_without_work(self):
        with patch("backend.main.DEMO_SITE", True):
            async def should_not_run(_):
                raise AssertionError("route executed")
            for url in ("/videos", "/videos/legacy/view", "/wizard/generate",
                        "/wizard/video-assets", "/videos/legacy/retry", "/videos/audio/denoise"):
                request = Request({"type": "http", "method": "POST", "path": url,
                                   "headers": [], "query_string": b"", "server": ("localhost", 80), "scheme": "http"})
                response = asyncio.run(add_request_id(request, should_not_run))
                self.assertEqual(response.status_code, 403, url)
                self.assertEqual(json.loads(response.body)["detail"]["code"], "UNSUPPORTED_CAPABILITY")

    def test_api_startup_does_not_contact_render_worker(self):
        with patch("backend.main.init_db", return_value=MagicMock()) as init_db, \
             patch("backend.main.AvailableTransitionService.ensure_seed_data"):
            on_startup()
            init_db.assert_called_once()

    def test_draft_creation_and_foreign_asset(self):
        created = self.service.create_draft(DraftCreate(config=CONFIG, caption="Post", hashtags=["reel"]))
        self.assertEqual(created["revision"], 1)
        self.assertEqual(created["caption"], "Post")
        self.assertEqual(self.db.reel_drafts.insert_one.call_args.args[0]["principal_id"], self.principal.principal_id)
        self.db.wizard_video_assets.find_one.return_value["principal_id"] = "foreign"
        with self.assertRaises(ReelError) as raised:
            self.service.create_draft(DraftCreate(config=CONFIG))
        self.assertEqual(raised.exception.code, "NOT_FOUND")

    def test_stale_revision_and_cross_principal_draft(self):
        self.db.reel_drafts.find_one_and_update.return_value = None
        self.db.reel_drafts.find_one.return_value = {"draft_id": "d", "principal_id": self.principal.principal_id}
        with self.assertRaises(ReelError) as raised:
            self.service.update_draft("d", DraftUpdate(expected_revision=1, caption="new"))
        self.assertEqual(raised.exception.code, "CONFLICT")
        self.assertEqual(self.db.reel_drafts.find_one_and_update.call_args.args[0]["revision"], 1)
        self.db.reel_drafts.find_one.return_value = None
        with self.assertRaises(ReelError) as raised:
            self.service.draft("foreign")
        self.assertEqual(raised.exception.code, "NOT_FOUND")

    def test_concurrent_updates_have_one_revision_winner(self):
        self.db.reel_drafts.find_one_and_update.side_effect = [
            {"draft_id": "d", "revision": 2, "state": "draft"}, None]
        self.db.reel_drafts.find_one.return_value = {"draft_id": "d", "revision": 2}
        first = self.service.update_draft("d", DraftUpdate(expected_revision=1, caption="first"))
        self.assertEqual(first["revision"], 2)
        with self.assertRaises(ReelError) as raised:
            self.service.update_draft("d", DraftUpdate(expected_revision=1, caption="second"))
        self.assertEqual(raised.exception.code, "CONFLICT")

    def test_failed_job_retry_and_foreign_job(self):
        self.db.videos.find_one.return_value = {"video_id": "j", "principal_id": self.principal.principal_id}
        self.db.videos.find_one_and_update.return_value = {"video_id": "j", "status": "failed"}
        async def good_enqueue(_):
            return None
        result = asyncio.run(self.service.retry_job("j", good_enqueue))
        self.assertEqual(result["status"], "queued")
        self.db.videos.find_one.return_value = None
        with self.assertRaises(ReelError) as raised:
            asyncio.run(self.service.retry_job("foreign", good_enqueue))
        self.assertEqual(raised.exception.code, "NOT_FOUND")

    def test_generate_idempotency_and_queue_failure(self):
        draft = {"draft_id": "d", "revision": 1, "config": CONFIG,
                 "caption": "Post", "hashtags": ["reel"]}
        self.db.reel_drafts.find_one.return_value = draft
        self.db.videos.find_one.return_value = None
        async def good_enqueue(_):
            return None
        result = asyncio.run(self.service.generate("d", 1, "key_1234567890123", lambda _: None, good_enqueue))
        self.assertEqual(result["status"], "queued")
        inserted = self.db.videos.insert_one.call_args.args[0]
        self.assertEqual(inserted["reel_snapshot"]["caption"], "Post")
        self.db.videos.find_one.return_value = inserted
        again = asyncio.run(self.service.generate("d", 1, "key_1234567890123", lambda _: None, good_enqueue))
        self.assertEqual(again["job_id"], result["job_id"])
        self.db.videos.find_one.return_value = None
        async def broken_enqueue(_):
            raise RuntimeError("down")
        with self.assertRaises(ReelError):
            asyncio.run(self.service.generate("d", 1, "another_key_1234567", lambda _: None, broken_enqueue))
        self.assertEqual(self.db.videos.update_one.call_args.args[1]["$set"]["stage"], "enqueue_failed")


if __name__ == "__main__":
    unittest.main()
