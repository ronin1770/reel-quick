"""Shared reel policy, principal, draft, and render operations."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable
from uuid import uuid4

from pydantic import BaseModel, Field
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from backend.models.wizard_render import WizardGenerate
from config import DEMO_SITE, AUDIO_DENOISE_ENABLED


class ReelError(Exception):
    def __init__(self, code: str, message: str):
        self.code, self.message = code, message
        super().__init__(message)


@dataclass(frozen=True)
class PrincipalContext:
    principal_id: str = "installation:local"


@dataclass(frozen=True)
class FeaturePolicy:
    demo_site: bool = DEMO_SITE
    audio_denoise_enabled: bool = AUDIO_DENOISE_ENABLED

    def require(self, feature: str) -> None:
        allowed = {"upload": not self.demo_site, "render": not self.demo_site,
                   "noise_reduction": not self.demo_site and self.audio_denoise_enabled,
                   "mcp": False}
        if not allowed.get(feature, False):
            raise ReelError("UNSUPPORTED_CAPABILITY", f"{feature} is unavailable")

    def public(self) -> dict[str, Any]:
        return {"demo_site": self.demo_site,
                "features": {"upload": not self.demo_site, "render": not self.demo_site,
                             "noise_reduction": not self.demo_site and self.audio_denoise_enabled,
                             "mcp": False},
                "supported_formats": ["mp4", "webm", "mov"],
                "limits": {"max_upload_bytes": 1_000_000_000, "max_assets_per_draft": 1,
                           "max_text_length": 300}}


class DraftCreate(BaseModel):
    config: WizardGenerate
    caption: str = Field(default="", max_length=2200)
    hashtags: list[str] = Field(default_factory=list, max_length=30)


class DraftUpdate(BaseModel):
    expected_revision: int = Field(ge=1)
    config: WizardGenerate | None = None
    caption: str | None = Field(default=None, max_length=2200)
    hashtags: list[str] | None = Field(default=None, max_length=30)


def _validate_tags(tags: list[str]) -> None:
    if any(not re.fullmatch(r"[A-Za-z0-9_]{1,100}", tag) for tag in tags):
        raise ReelError("INVALID_INPUT", "Invalid hashtag")


class ReelService:
    def __init__(self, db: Any, policy: FeaturePolicy, principal: PrincipalContext):
        self.db, self.policy, self.principal = db, policy, principal

    def require(self, feature: str) -> None:
        self.policy.require(feature)

    def asset(self, asset_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[0-9a-f]{32}", asset_id):
            raise ReelError("NOT_FOUND", "Asset not found")
        doc = self.db.wizard_video_assets.find_one({"asset_id": asset_id})
        if not doc or doc.get("principal_id") != self.principal.principal_id:
            raise ReelError("NOT_FOUND", "Asset not found")
        return doc

    def create_draft(self, data: DraftCreate) -> dict[str, Any]:
        self.require("render")
        if data.config.noise_reduction:
            self.require("noise_reduction")
        _validate_tags(data.hashtags)
        self.asset(data.config.asset_id)
        now = datetime.utcnow()
        doc = {"draft_id": uuid4().hex, "principal_id": self.principal.principal_id,
               "revision": 1, "state": "draft", "config": data.config.model_dump(),
               "caption": data.caption, "hashtags": data.hashtags, "created_at": now, "updated_at": now}
        self.db.reel_drafts.insert_one(doc)
        doc.pop("_id", None)
        return doc

    def draft(self, draft_id: str) -> dict[str, Any]:
        doc = self.db.reel_drafts.find_one({"draft_id": draft_id, "principal_id": self.principal.principal_id})
        if not doc:
            raise ReelError("NOT_FOUND", "Draft not found")
        doc.pop("_id", None)
        return doc

    def update_draft(self, draft_id: str, data: DraftUpdate) -> dict[str, Any]:
        self.require("render")
        changes = data.model_dump(exclude_unset=True, exclude={"expected_revision"})
        if not changes:
            raise ReelError("INVALID_INPUT", "Empty update")
        if any(value is None for value in changes.values()):
            raise ReelError("INVALID_INPUT", "Draft fields cannot be null")
        if "hashtags" in changes:
            _validate_tags(changes["hashtags"])
        if "config" in changes:
            if changes["config"]["noise_reduction"]:
                self.require("noise_reduction")
            self.asset(changes["config"]["asset_id"])
        doc = self.db.reel_drafts.find_one_and_update(
            {"draft_id": draft_id, "principal_id": self.principal.principal_id,
             "revision": data.expected_revision, "state": "draft"},
            {"$set": {**changes, "updated_at": datetime.utcnow()}, "$inc": {"revision": 1}},
            return_document=ReturnDocument.AFTER)
        if not doc:
            self.draft(draft_id)
            raise ReelError("CONFLICT", "Draft revision changed")
        doc.pop("_id", None)
        return doc

    def job(self, job_id: str) -> dict[str, Any]:
        doc = self.db.videos.find_one({"video_id": job_id, "principal_id": self.principal.principal_id})
        if not doc:
            raise ReelError("NOT_FOUND", "Job not found")
        doc.pop("_id", None)
        return doc

    async def retry_job(self, job_id: str, enqueue: Callable[[str], Awaitable[None]]) -> dict[str, Any]:
        self.require("render")
        self.job(job_id)
        query = {"video_id": job_id, "principal_id": self.principal.principal_id,
                 "wizard_job": True, "status": "failed"}
        claimed = self.db.videos.find_one_and_update(query,
            {"$set": {"status": "queued", "stage": "queued", "error_reason": None,
                      "modification_time": datetime.utcnow()}})
        if not claimed:
            raise ReelError("CONFLICT", "Job is not failed")
        try:
            await enqueue(job_id)
        except Exception as exc:
            self.db.videos.update_one({"video_id": job_id, "principal_id": self.principal.principal_id,
                                       "status": "queued"},
                {"$set": {"status": "failed", "stage": "enqueue_failed",
                          "error_reason": "Queue unavailable. Please retry."}})
            raise ReelError("INTERNAL_ERROR", "Video queue unavailable") from exc
        return {"job_id": job_id, "status": "queued"}

    async def generate(self, draft_id: str, revision: int, key: str,
                       validate: Callable[[WizardGenerate], None],
                       enqueue: Callable[[str], Awaitable[None]]) -> dict[str, Any]:
        self.require("render")
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,100}", key):
            raise ReelError("INVALID_INPUT", "Invalid idempotency key")
        draft = self.draft(draft_id)
        if draft["revision"] != revision:
            raise ReelError("CONFLICT", "Draft revision changed")
        payload = WizardGenerate(**draft["config"])
        self.asset(payload.asset_id)
        validate(payload)
        frozen = {"draft_id": draft_id, "revision": revision, "config": draft["config"],
                  "caption": draft["caption"], "hashtags": draft["hashtags"]}
        fingerprint = hashlib.sha256(json.dumps(frozen, sort_keys=True).encode()).hexdigest()
        query = {"principal_id": self.principal.principal_id, "wizard_idempotency_key": key}
        existing = self.db.videos.find_one(query)
        if existing:
            if existing.get("wizard_fingerprint") != fingerprint:
                raise ReelError("CONFLICT", "Idempotency key conflict")
            if existing.get("stage") == "enqueue_failed":
                claimed = self.db.videos.find_one_and_update(
                    {**query, "video_id": existing["video_id"], "stage": "enqueue_failed"},
                    {"$set": {"stage": "enqueueing"}})
                if not claimed:
                    return {"job_id": existing["video_id"], "status": "queued"}
                try:
                    await enqueue(existing["video_id"])
                except Exception as exc:
                    self.db.videos.update_one({"video_id": existing["video_id"], "stage": "enqueueing"},
                        {"$set": {"stage": "enqueue_failed"}})
                    raise ReelError("INTERNAL_ERROR", "Video queue unavailable") from exc
                self.db.videos.update_one({**query, "video_id": existing["video_id"], "stage": "enqueueing"},
                    {"$set": {"status": "queued", "stage": "queued", "error_reason": None}})
                return {"job_id": existing["video_id"], "status": "queued"}
            return {"job_id": existing["video_id"], "status": existing["status"]}
        now = datetime.utcnow()
        job_id = uuid4().hex
        doc = {"video_id": job_id, "principal_id": self.principal.principal_id,
               "video_title": payload.hookTitle.text[:120], "creation_time": now,
               "modification_time": now, "status": "queued", "stage": "queued",
               "wizard_job": True, "wizard_config": draft["config"], "reel_snapshot": frozen,
               "wizard_idempotency_key": key, "wizard_fingerprint": fingerprint,
               "attempt_count": 0, "output_file_location": None, "error_reason": None}
        try:
            self.db.videos.insert_one(doc)
        except DuplicateKeyError:
            existing = self.db.videos.find_one(query)
            if existing and existing.get("wizard_fingerprint") == fingerprint:
                return {"job_id": existing["video_id"], "status": existing["status"]}
            raise ReelError("CONFLICT", "Idempotency key conflict")
        try:
            await enqueue(job_id)
        except Exception as exc:
            self.db.videos.update_one({"video_id": job_id, "principal_id": self.principal.principal_id},
                {"$set": {"status": "failed", "stage": "enqueue_failed",
                          "error_reason": "Queue unavailable. Please retry."}})
            raise ReelError("INTERNAL_ERROR", "Video queue unavailable") from exc
        return {"job_id": job_id, "status": "queued"}
