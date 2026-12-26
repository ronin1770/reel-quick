"""FastAPI entrypoint."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from enum import Enum
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4
import re

from arq import create_pool
from arq.connections import RedisSettings
from bson import ObjectId
from bson.errors import InvalidId
from dotenv import find_dotenv, load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from backend.db import get_db, init_db
from backend.models.audio_denoise import AUDIO_DENOISE_COLLECTION, AudioDenoiseRequest, AudioDenoiseQueued
from backend.models.wizard_render import WizardGenerate
from backend.objects.audio_denoise.factory import get_engine as get_audio_denoise_engine
from backend.objects.audio_denoise.service import DenoiseError, resolve_upload, probe as probe_denoise_media, validate_media as validate_denoise_media
from backend.workers.queue_names import AUDIO_DENOISE_QUEUE_NAME
from config import AUDIO_DENOISE_ENABLED, AUDIO_DENOISE_ENGINE, DEMO_SITE
from backend.services.reel_service import FeaturePolicy, PrincipalContext, ReelService, ReelError, DraftCreate, DraftUpdate
from backend.logger import get_logger
from backend.system_logging import get_recent_log_events, read_log_events
from backend.models.available_transition import (
    AVAILABLE_TRANSITIONS_COLLECTION,
    AvailableTransitionCreate,
    AvailableTransitionSchema,
    AvailableTransitionUpdate,
)
from backend.objects.prompt_constants import (
    AI_TYPE_PROMPT_MAP,
    AI_TYPE_REQUIRED_FIELDS,
    AI_TYPES,
)
from backend.objects.available_transition_service import AvailableTransitionService
from backend.objects.sound_prompt_creator import (
    SoundPromptCreator,
    VoiceProfile as SoundPromptVoiceProfile,
)
from backend.objects.sound_prompt_preset import SoundPromptPreset
from backend.models.person_bio import PERSON_BIO_COLLECTION
from backend.models.quotes import QUOTES_COLLECTION
from backend.models.raw_posts_data import (
    RAW_POSTS_COLLECTION,
    RawPostsDataCreate,
    RawPostsDataModel,
    RawPostsDataResponse,
    RawPostsDataUpdate,
    _now_str,
)
from backend.models.sound_design_prompt import (
    SOUND_DESIGN_PROMPT_COLLECTION,
    SoundDesignPromptModel,
    SoundDesignPromptStatus,
)
from backend.models.custom_voices import CUSTOM_VOICES_COLLECTION
from backend.models.text_overlay_jobs import (
    TEXT_OVERLAY_JOB_COLLECTION,
    TextOverlayEnqueueRequest,
    TextOverlayEnqueueResponse,
    TextOverlayJobModel,
)
from backend.models.video_model import (
    DEFAULT_TRANSITION_DURATION,
    VideoCreate,
    VideoSchema,
    VideoUpdate,
    normalize_transition_duration,
)
from backend.models.wizard_step_1 import (
    DEFAULT_TREND_LIMIT,
    DEFAULT_WIZARD_LANGUAGE,
    DEFAULT_WIZARD_PLATFORM,
    MIN_TREND_COUNT,
    WIZARD_STATUS_COMPLETED,
    WIZARD_STATUS_DRAFT,
    WIZARD_STATUS_FAILED,
    WIZARD_STATUS_RUNNING,
    WIZARD_STEP_1_COLLECTION,
    Step1WizardCreate,
    Step1WizardModel,
    Step1WizardResponse,
    _now_str as _wizard_now_str,
)
from backend.models.wizard_audio_search import (
    AUDIO_SEARCH_COLLECTION,
    AUDIO_SEARCH_STATUS_COMPLETED,
    AUDIO_SEARCH_STATUS_FAILED,
    AUDIO_SEARCH_STATUS_PROCESSING,
    DEFAULT_AUDIO_SEARCH_MAX_RESULTS,
    MIN_AUDIO_SEARCH_MAX_RESULTS,
    AudioSearchWizardCreate,
    AudioSearchWizardModel,
    AudioSearchWizardResponse,
)
from backend.models.wizard_step_2 import (
    DEFAULT_STEP_2_MAX_RESULTS,
    MIN_STEP_2_MAX_RESULTS,
    STEP_2_COLLECTION,
    STEP_2_STATUS_COMPLETED,
    STEP_2_STATUS_COMPLETED_WITH_WARNINGS,
    STEP_2_STATUS_FAILED,
    STEP_2_STATUS_PROCESSING,
    Step2WizardCreate,
    Step2WizardResponse,
)
from backend.models.voice_job_status import (
    VOICE_CLONE_JOB_COLLECTION,
    VoiceCloneJobModel,
)
from backend.models.video_part_model import (
    VideoPartCreate,
    VideoPartSchema,
    VideoPartUpdate,
)
from backend.models.video_text import (
    VIDEO_OVERLAY_TEXT_COLLECTION,
    VideoTextModel,
    VideoTextOverlayItemsUpsert,
    VideoTextSchema,
)
from backend.workers.queue_names import (
    AI_QUEUE_NAME,
    POST_QUEUE_NAME,
    SOUND_DESIGNER_QUEUE_NAME,
    TEXT_OVERLAY_QUEUE_NAME,
    VIDEO_QUEUE_NAME,
    VOICE_CLONE_QUEUE_NAME,
    queue_health_key,
)
from backend.wizard.step_1_idea import (
    Step1IdeaService,
    Step1ResearchValidationError,
)
from backend.wizard.step_2_video_search import (
    Step2VideoSearchService,
    Step2VideoSearchValidationError,
)
from backend.wizard.step_3_audio_search import (
    Step3AudioSearchService,
    Step3AudioSearchValidationError,
)

app = FastAPI()
FEATURE_POLICY = FeaturePolicy()
INSTALLATION_PRINCIPAL = PrincipalContext()

def _reels(db: Any = None) -> ReelService:
    return ReelService(db if db is not None else get_db(), FEATURE_POLICY, INSTALLATION_PRINCIPAL)

async def _enqueue_wizard_job(job_id: str) -> None:
    redis = await create_pool(RedisSettings.from_dsn(REDIS_URL))
    try:
        await _require_worker_health(redis, VIDEO_QUEUE_NAME, "video")
        job = await redis.enqueue_job("process_wizard_video", job_id, _queue_name=VIDEO_QUEUE_NAME)
        if job is None:
            raise RuntimeError("Queue rejected job")
    finally:
        await redis.close()

@app.exception_handler(ReelError)
async def reel_error_handler(request: Request, exc: ReelError) -> JSONResponse:
    status_code = {"UNSUPPORTED_CAPABILITY": 403, "NOT_FOUND": 404,
                   "CONFLICT": 409, "INVALID_INPUT": 400}.get(exc.code, 503)
    return JSONResponse(status_code=status_code, content={"detail": {"code": exc.code, "message": exc.message}})

@app.get("/reel-capabilities")
def reel_capabilities() -> Response:
    return JSONResponse(FEATURE_POLICY.public(), headers={"Cache-Control": "no-store"})

@app.post("/reel-drafts", status_code=201)
def create_reel_draft(payload: DraftCreate) -> Dict[str, Any]:
    return _reels().create_draft(payload)

@app.get("/reel-drafts/{draft_id}")
def get_reel_draft(draft_id: str) -> Dict[str, Any]:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "draft access is unavailable")
    return _reels().draft(draft_id)

@app.patch("/reel-drafts/{draft_id}")
def update_reel_draft(draft_id: str, payload: DraftUpdate) -> Dict[str, Any]:
    return _reels().update_draft(draft_id, payload)

@app.post("/reel-drafts/{draft_id}/generate", status_code=202)
async def generate_reel_draft(draft_id: str, expected_revision: int,
                              idempotency_key: str = Header(..., alias="Idempotency-Key")) -> Dict[str, Any]:
    def validate(payload: WizardGenerate) -> None:
        _, path = _get_wizard_asset(payload.asset_id)
        from backend.objects.audio_denoise.service import probe, validate_media
        info = probe(path)
        duration = float((info.get("format") or {}).get("duration") or 0)
        if duration <= 0 or not any(s.get("codec_type") == "video" for s in info.get("streams") or []):
            raise ReelError("INVALID_INPUT", "Source has no usable video stream")
        if payload.noise_reduction:
            _reels().require("noise_reduction")
            try:
                validate_media(info)
            except ValueError as exc:
                raise ReelError("INVALID_INPUT", str(exc)) from exc
        for layer in (payload.hookTitle, payload.hookDescription, payload.watermark):
            if not 0 <= layer.start < layer.end <= duration:
                raise ReelError("INVALID_INPUT", "Text timing is outside video duration")
        if not payload.hookTitle.text.strip():
            raise ReelError("INVALID_INPUT", "Hook text is required")

    return await _reels().generate(draft_id, expected_revision, idempotency_key, validate, _enqueue_wizard_job)

@app.get("/reel-jobs/{job_id}")
def get_reel_job(job_id: str) -> Dict[str, Any]:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "job access is unavailable")
    doc = _reels().job(job_id)
    return {"job_id": job_id, "status": doc["status"], "stage": doc.get("stage"),
            "error": doc.get("error_reason") if doc["status"] == "failed" else None}

@app.post("/reel-jobs/{job_id}/retry", status_code=202)
async def retry_reel_job(job_id: str) -> Dict[str, Any]:
    return await _reels().retry_job(job_id, _enqueue_wizard_job)

@app.get("/reel-jobs/{job_id}/output")
def get_reel_job_output(job_id: str) -> Dict[str, Any]:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "output is unavailable")
    doc = _reels().job(job_id)
    if doc["status"] != "completed":
        raise ReelError("CONFLICT", "Output is not ready")
    if "reel_snapshot" not in doc:
        raise ReelError("NOT_FOUND", "Output not found")
    snapshot = doc["reel_snapshot"]
    return {"job_id": job_id, "download_ref": f"/reel-jobs/{job_id}/download",
            "caption": snapshot["caption"], "hashtags": snapshot["hashtags"]}

@app.get("/reel-jobs/{job_id}/download")
def download_reel_job(job_id: str) -> FileResponse:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "output is unavailable")
    doc = _reels().job(job_id)
    if doc["status"] != "completed":
        raise ReelError("CONFLICT", "Output is not ready")
    path = _resolve_existing_media_path(str(doc.get("output_file_location") or ""))
    if not path.is_file():
        raise ReelError("NOT_FOUND", "Output not found")
    return FileResponse(path, media_type="video/mp4", filename=path.name)
logger = get_logger(name="instagram_reel_creation_fastapi")

load_dotenv(find_dotenv())
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
UPLOAD_FILES_LOCATION = os.getenv("UPLOAD_FILES_LOCATION", "./uploads")
WIZARD_ASSET_COLLECTION = "wizard_video_assets"
WIZARD_UPLOAD_MAX_BYTES = 1_000_000_000
WIZARD_VIDEO_TYPES = {"video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov"}
LOG_API_KEY_ENV_VAR = "LOG_API_KEY"
LOG_HISTORY_DEFAULT_LIMIT = 100
LOG_HISTORY_MAX_LIMIT = 500


def _require_log_api_key(
    x_log_api_key: Optional[str] = Header(default=None),
) -> None:
    expected_key = os.getenv(LOG_API_KEY_ENV_VAR)
    if not expected_key:
        logger.error("Log API access is unavailable because LOG_API_KEY is not configured")
        raise HTTPException(status_code=503, detail="Log service is unavailable")
    if not x_log_api_key or not secrets.compare_digest(x_log_api_key, expected_key):
        raise HTTPException(status_code=401, detail="Invalid log API key")


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count"],
)


@app.middleware("http")
async def add_request_id(request: Request, call_next: Any) -> Response:
    if DEMO_SITE and request.url.path not in {"/reel-capabilities", "/docs", "/openapi.json", "/redoc"}:
        return JSONResponse(status_code=403, content={"detail": {"code": "UNSUPPORTED_CAPABILITY", "message": "This operation is unavailable in demo mode"}})
    request_id = request.headers.get("X-Request-ID") or str(uuid4())
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


@app.on_event("startup")
def on_startup() -> None:
    db = init_db()
    AvailableTransitionService.ensure_seed_data(db)
    logger.info("Database initialized")


@app.exception_handler(Exception)
async def unhandled_exception_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    logger.exception(
        "Unhandled exception on %s %s",
        request.method,
        request.url.path,
        extra={"request_id": getattr(request.state, "request_id", None)},
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


VOICE_DESIGN_ROUTE = "/api/v1/voice-design/"
VOICE_DESIGN_PRESETS_ROUTE = "/api/v1/voice-design/presets"
CONTROL_PANEL_WORKERS_ROUTE = "/api/v1/control-panel/workers"
CONTROL_PANEL_ERROR_LOG_ROUTE = "/api/v1/control-panel/error-log"
APPLICATION_LOGS_ROUTE = "/api/logs"
APPLICATION_LOG_STREAM_ROUTE = "/api/logs/stream"
REPO_ROOT = Path(__file__).resolve().parents[1]
CONTROL_PANEL_RUNTIME_DIR_RAW = Path(
    os.getenv("CONTROL_PANEL_RUNTIME_DIR", "./llogs/control_panel")
)
if CONTROL_PANEL_RUNTIME_DIR_RAW.is_absolute():
    CONTROL_PANEL_RUNTIME_DIR = CONTROL_PANEL_RUNTIME_DIR_RAW
else:
    CONTROL_PANEL_RUNTIME_DIR = REPO_ROOT / CONTROL_PANEL_RUNTIME_DIR_RAW
CONTROL_PANEL_WORKER_LOG_DIR = CONTROL_PANEL_RUNTIME_DIR / "workers"
CONTROL_PANEL_PID_FILE = CONTROL_PANEL_RUNTIME_DIR / "worker_pids.json"

CONTROL_PANEL_WORKERS: Dict[str, Dict[str, str]] = {
    "audio_denoise": {
        "name": "Audio Denoise Worker",
        "settings_path": "backend.workers.audio_denoise.WorkerSettings",
    },
    "video_maker": {
        "name": "Video Maker Worker",
        "settings_path": "backend.workers.video_maker.WorkerSettings",
    },
    "ai_worker": {
        "name": "AI Worker",
        "settings_path": "backend.workers.ai_worker.WorkerSettings",
    },
    "post_worker": {
        "name": "Post Worker",
        "settings_path": "backend.workers.post_worker.WorkerSettings",
    },
    "voice_cloner_worker": {
        "name": "Voice Cloner Worker",
        "settings_path": "backend.workers.voice_cloner_worker.WorkerSettings",
    },
    "sound_designer_worker": {
        "name": "Sound Designer Worker",
        "settings_path": "backend.workers.sound_designer_worker.WorkerSettings",
    },
    "text_overlay_worker": {
        "name": "Text Overlay Worker",
        "settings_path": "backend.workers.text_overlay_worker.WorkerSettings",
    },
}


class WorkerControlStatus(BaseModel):
    key: str
    name: str
    settings_path: str
    running: bool
    pid: Optional[int] = None
    started_at: Optional[str] = None


class WorkerControlListResponse(BaseModel):
    workers: List[WorkerControlStatus]


class WorkerControlActionResponse(BaseModel):
    message: str
    worker: WorkerControlStatus


class WorkerErrorLogResponse(BaseModel):
    logs: List[str] = Field(default_factory=list)


class ApplicationLogHistoryResponse(BaseModel):
    logs: List[Dict[str, Any]] = Field(default_factory=list)


@app.get(APPLICATION_LOGS_ROUTE, response_model=ApplicationLogHistoryResponse)
def get_application_logs(
    limit: int = Query(
        default=LOG_HISTORY_DEFAULT_LIMIT,
        ge=1,
        le=LOG_HISTORY_MAX_LIMIT,
    ),
    _: None = Depends(_require_log_api_key),
) -> ApplicationLogHistoryResponse:
    try:
        return ApplicationLogHistoryResponse(logs=get_recent_log_events(limit))
    except Exception:
        logger.exception("Unable to load application log history")
        raise HTTPException(status_code=503, detail="Log service is unavailable")


@app.get(APPLICATION_LOG_STREAM_ROUTE)
async def stream_application_logs(
    request: Request,
    last_event_id: Optional[str] = Query(default=None),
    last_event_id_header: Optional[str] = Header(default=None, alias="Last-Event-ID"),
    _: None = Depends(_require_log_api_key),
) -> StreamingResponse:
    cursor = last_event_id or last_event_id_header or "$"

    async def event_stream() -> Any:
        nonlocal cursor
        while not await request.is_disconnected():
            try:
                events = await asyncio.to_thread(read_log_events, cursor)
            except Exception:
                logger.exception("Application log stream temporarily lost Redis access")
                yield "event: error\ndata: {\"detail\":\"Log stream temporarily unavailable\"}\n\n"
                await asyncio.sleep(3)
                continue

            if not events:
                yield ": keepalive\n\n"
                continue

            for event in events:
                cursor = str(event["id"])
                data = json.dumps(event, separators=(",", ":"))
                yield f"id: {cursor}\nevent: log\ndata: {data}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


class WorkerProcessManager:
    def __init__(self, pid_file: Path, log_dir: Path) -> None:
        self._pid_file = pid_file
        self._log_dir = log_dir
        self._lock = threading.Lock()
        self._ensure_runtime_paths()

    def _ensure_runtime_paths(self) -> None:
        self._pid_file.parent.mkdir(parents=True, exist_ok=True)
        self._log_dir.mkdir(parents=True, exist_ok=True)

    def _read_state(self) -> Dict[str, Dict[str, Any]]:
        if not self._pid_file.exists():
            return {}
        try:
            raw = json.loads(self._pid_file.read_text(encoding="utf-8"))
        except Exception:
            logger.exception("Failed to read worker PID file at %s", self._pid_file)
            return {}
        if not isinstance(raw, dict):
            return {}
        state: Dict[str, Dict[str, Any]] = {}
        for key, value in raw.items():
            if not isinstance(key, str) or not isinstance(value, dict):
                continue
            pid = value.get("pid")
            if not isinstance(pid, int) or pid <= 0:
                continue
            state[key] = {
                "pid": pid,
                "started_at": str(value.get("started_at") or ""),
                "command": str(value.get("command") or ""),
            }
        return state

    def _write_state(self, state: Dict[str, Dict[str, Any]]) -> None:
        self._ensure_runtime_paths()
        payload = json.dumps(state, indent=2, sort_keys=True)
        tmp_file = self._pid_file.with_suffix(".tmp")
        tmp_file.write_text(payload, encoding="utf-8")
        tmp_file.replace(self._pid_file)

    def _is_pid_alive(self, pid: int) -> bool:
        # Reap exited child processes when possible to avoid zombie PIDs being
        # treated as running.
        self._reap_child_process(pid)

        stat_path = Path(f"/proc/{pid}/stat")
        if stat_path.exists():
            try:
                stat_parts = stat_path.read_text(encoding="utf-8").split()
                if len(stat_parts) > 2 and stat_parts[2] == "Z":
                    self._reap_child_process(pid)
                    return False
            except OSError:
                pass

        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False

    def _reap_child_process(self, pid: int) -> bool:
        try:
            reaped_pid, _ = os.waitpid(pid, os.WNOHANG)
            return reaped_pid == pid
        except ChildProcessError:
            return False
        except OSError:
            return False

    def _pid_matches_worker(self, pid: int, settings_path: str) -> bool:
        cmdline_path = Path(f"/proc/{pid}/cmdline")
        if not cmdline_path.exists():
            return True
        try:
            cmdline = cmdline_path.read_bytes().replace(b"\x00", b" ").decode(
                "utf-8",
                errors="ignore",
            )
        except OSError:
            return True
        return settings_path in cmdline and "arq" in cmdline

    def _cleanup_stale_state(
        self, state: Dict[str, Dict[str, Any]]
    ) -> Dict[str, Dict[str, Any]]:
        clean: Dict[str, Dict[str, Any]] = {}
        for key, entry in state.items():
            spec = CONTROL_PANEL_WORKERS.get(key)
            if spec is None:
                continue
            pid = entry.get("pid")
            if not isinstance(pid, int) or pid <= 0:
                continue
            if not self._is_pid_alive(pid):
                continue
            if not self._pid_matches_worker(pid, spec["settings_path"]):
                logger.warning(
                    "Skipping stale worker PID tracking key=%s pid=%s due to command mismatch",
                    key,
                    pid,
                )
                continue
            clean[key] = entry
        return clean

    def _build_status_from_state(
        self,
        worker_key: str,
        state: Dict[str, Dict[str, Any]],
    ) -> WorkerControlStatus:
        spec = CONTROL_PANEL_WORKERS[worker_key]
        entry = state.get(worker_key)
        if entry is None:
            return WorkerControlStatus(
                key=worker_key,
                name=spec["name"],
                settings_path=spec["settings_path"],
                running=False,
                pid=None,
                started_at=None,
            )

        pid = entry.get("pid")
        if not isinstance(pid, int):
            return WorkerControlStatus(
                key=worker_key,
                name=spec["name"],
                settings_path=spec["settings_path"],
                running=False,
                pid=None,
                started_at=None,
            )

        return WorkerControlStatus(
            key=worker_key,
            name=spec["name"],
            settings_path=spec["settings_path"],
            running=True,
            pid=pid,
            started_at=str(entry.get("started_at") or "") or None,
        )

    def list_workers(self) -> List[WorkerControlStatus]:
        with self._lock:
            state = self._cleanup_stale_state(self._read_state())
            self._write_state(state)
            return [
                self._build_status_from_state(key, state)
                for key in CONTROL_PANEL_WORKERS
            ]

    def start_worker(self, worker_key: str) -> Tuple[WorkerControlStatus, bool]:
        spec = CONTROL_PANEL_WORKERS[worker_key]
        with self._lock:
            state = self._cleanup_stale_state(self._read_state())
            current = self._build_status_from_state(worker_key, state)
            if current.running:
                return current, False

            self._ensure_runtime_paths()
            worker_log_path = self._log_dir / f"{worker_key}.log"
            command = [sys.executable, "-m", "arq", spec["settings_path"]]
            environment = dict(os.environ)
            environment["PYTHONUNBUFFERED"] = "1"

            with worker_log_path.open("ab") as worker_log_file:
                process = subprocess.Popen(
                    command,
                    cwd=str(REPO_ROOT),
                    env=environment,
                    stdout=worker_log_file,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )

            time.sleep(0.2)
            if process.poll() is not None:
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to start worker {worker_key}",
                )

            state[worker_key] = {
                "pid": process.pid,
                "started_at": datetime.utcnow().isoformat(),
                "command": " ".join(command),
            }
            self._write_state(state)
            logger.info("Started worker key=%s pid=%s", worker_key, process.pid)
            return self._build_status_from_state(worker_key, state), True

    def stop_worker(self, worker_key: str) -> Tuple[WorkerControlStatus, bool]:
        spec = CONTROL_PANEL_WORKERS[worker_key]
        with self._lock:
            state = self._cleanup_stale_state(self._read_state())
            current = self._build_status_from_state(worker_key, state)
            if not current.running or current.pid is None:
                state.pop(worker_key, None)
                self._write_state(state)
                return self._build_status_from_state(worker_key, state), False

            pid = current.pid
            if not self._pid_matches_worker(pid, spec["settings_path"]):
                state.pop(worker_key, None)
                self._write_state(state)
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Refused to stop pid={pid}; process does not match worker {worker_key}"
                    ),
                )

            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                state.pop(worker_key, None)
                self._write_state(state)
                return self._build_status_from_state(worker_key, state), False

            timeout_at = time.time() + 5.0
            while time.time() < timeout_at:
                if not self._is_pid_alive(pid):
                    break
                time.sleep(0.2)

            if self._is_pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
                hard_timeout_at = time.time() + 1.0
                while time.time() < hard_timeout_at:
                    if not self._is_pid_alive(pid):
                        break
                    time.sleep(0.1)

            if self._is_pid_alive(pid):
                raise HTTPException(
                    status_code=500,
                    detail=f"Unable to stop worker {worker_key} pid={pid}",
                )

            state.pop(worker_key, None)
            self._write_state(state)
            logger.info("Stopped worker key=%s pid=%s", worker_key, pid)
            return self._build_status_from_state(worker_key, state), True


worker_process_manager = WorkerProcessManager(
    pid_file=CONTROL_PANEL_PID_FILE,
    log_dir=CONTROL_PANEL_WORKER_LOG_DIR,
)


class VoiceDesignLanguage(str, Enum):
    en = "en"
    zh = "zh"
    ar = "ar"
    ur = "ur"


class VoiceDesignPresetName(str, Enum):
    alpha_mentor = "alpha_mentor"
    wise_king = "wise_king"
    borderline_angry_coach = "borderline_angry_coach"
    dark_cinematic_narrator = "dark_cinematic_narrator"


class VoiceDesignGenderPresentation(str, Enum):
    masculine = "masculine"
    feminine = "feminine"
    neutral = "neutral"


class VoiceDesignAgeImpression(str, Enum):
    teen = "teen"
    young = "young"
    mature = "mature"
    elder = "elder"


class VoiceDesignAccentPronunciation(str, Enum):
    neutral_english = "neutral_english"
    american_english = "american_english"
    british_english = "british_english"


class VoiceDesignPitch(str, Enum):
    very_low = "very_low"
    low = "low"
    mid = "mid"
    high = "high"


class VoiceDesignVocalWeight(str, Enum):
    light = "light"
    medium = "medium"
    heavy = "heavy"
    very_heavy = "very_heavy"


class VoiceDesignRoughness(str, Enum):
    smooth = "smooth"
    slight = "slight"
    rough = "rough"
    gritty = "gritty"


class VoiceDesignSpeakingPace(str, Enum):
    very_slow = "very_slow"
    slow = "slow"
    medium = "medium"
    fast = "fast"


class VoiceDesignEnergyLevel(str, Enum):
    calm = "calm"
    controlled = "controlled"
    intense = "intense"
    explosive = "explosive"


class VoiceDesignDramaticPauseIntensity(str, Enum):
    minimal = "minimal"
    natural = "natural"
    strong = "strong"
    cinematic = "cinematic"


class VoiceDesignEmotionalTone(str, Enum):
    serious = "serious"
    inspirational = "inspirational"
    aggressive = "aggressive"


class VoiceDesignAuthorityDominance(str, Enum):
    soft = "soft"
    balanced = "balanced"
    dominant = "dominant"
    commanding = "commanding"


class VoiceDesignWarmthColdness(str, Enum):
    cold = "cold"
    slight_cold = "slight_cold"
    balanced = "balanced"
    warm = "warm"


class VoiceDesignOutputFormat(str, Enum):
    wav = "wav"
    mp3 = "mp3"


class VoiceDesignSampleRate(int, Enum):
    sr_16000 = 16000
    sr_22050 = 22050
    sr_24000 = 24000
    sr_44100 = 44100


class VoiceDesignIdentity(BaseModel):
    gender_presentation: Optional[VoiceDesignGenderPresentation] = None
    age_impression: Optional[VoiceDesignAgeImpression] = None
    accent_pronunciation: Optional[VoiceDesignAccentPronunciation] = None


class VoiceDesignVoiceBody(BaseModel):
    pitch: Optional[VoiceDesignPitch] = None
    vocal_weight: Optional[VoiceDesignVocalWeight] = None
    roughness_grit: Optional[VoiceDesignRoughness] = None


class VoiceDesignDelivery(BaseModel):
    speaking_pace: Optional[VoiceDesignSpeakingPace] = None
    energy_level: Optional[VoiceDesignEnergyLevel] = None
    dramatic_pause_intensity: Optional[VoiceDesignDramaticPauseIntensity] = None


class VoiceDesignPersonality(BaseModel):
    emotional_tone: Optional[List[VoiceDesignEmotionalTone]] = None
    authority_dominance: Optional[VoiceDesignAuthorityDominance] = None
    warmth_coldness: Optional[VoiceDesignWarmthColdness] = None


class VoiceDesignVoiceProfile(BaseModel):
    identity: Optional[VoiceDesignIdentity] = None
    voice_body: Optional[VoiceDesignVoiceBody] = None
    delivery: Optional[VoiceDesignDelivery] = None
    personality: Optional[VoiceDesignPersonality] = None


class VoiceDesignGenerationOptions(BaseModel):
    max_new_tokens: int = Field(2048, ge=1)
    output_format: VoiceDesignOutputFormat = VoiceDesignOutputFormat.wav
    sample_rate: VoiceDesignSampleRate = VoiceDesignSampleRate.sr_24000
    return_base64: bool = False


class VoiceDesignRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=5000)
    language: VoiceDesignLanguage = VoiceDesignLanguage.en
    preset_name: Optional[VoiceDesignPresetName] = None
    voice_profile: Optional[VoiceDesignVoiceProfile] = None
    generation_options: VoiceDesignGenerationOptions = Field(
        default_factory=VoiceDesignGenerationOptions
    )


class VoiceDesignResponse(BaseModel):
    success: bool
    request_id: str
    derived_instruction: str


VOICE_DESIGN_PRESETS: Dict[str, Dict[str, Any]] = {
    VoiceDesignPresetName.alpha_mentor.value: {
        "identity": {
            "gender_presentation": VoiceDesignGenderPresentation.masculine.value,
            "age_impression": VoiceDesignAgeImpression.mature.value,
            "accent_pronunciation": VoiceDesignAccentPronunciation.neutral_english.value,
        },
        "voice_body": {
            "pitch": VoiceDesignPitch.low.value,
            "vocal_weight": VoiceDesignVocalWeight.heavy.value,
            "roughness_grit": VoiceDesignRoughness.slight.value,
        },
        "delivery": {
            "speaking_pace": VoiceDesignSpeakingPace.slow.value,
            "energy_level": VoiceDesignEnergyLevel.intense.value,
            "dramatic_pause_intensity": VoiceDesignDramaticPauseIntensity.strong.value,
        },
        "personality": {
            "emotional_tone": [
                VoiceDesignEmotionalTone.serious.value,
                VoiceDesignEmotionalTone.inspirational.value,
                VoiceDesignEmotionalTone.aggressive.value,
            ],
            "authority_dominance": VoiceDesignAuthorityDominance.commanding.value,
            "warmth_coldness": VoiceDesignWarmthColdness.balanced.value,
        },
    },
    VoiceDesignPresetName.wise_king.value: {
        "identity": {
            "gender_presentation": VoiceDesignGenderPresentation.masculine.value,
            "age_impression": VoiceDesignAgeImpression.elder.value,
            "accent_pronunciation": VoiceDesignAccentPronunciation.british_english.value,
        },
        "voice_body": {
            "pitch": VoiceDesignPitch.low.value,
            "vocal_weight": VoiceDesignVocalWeight.heavy.value,
            "roughness_grit": VoiceDesignRoughness.smooth.value,
        },
        "delivery": {
            "speaking_pace": VoiceDesignSpeakingPace.slow.value,
            "energy_level": VoiceDesignEnergyLevel.controlled.value,
            "dramatic_pause_intensity": VoiceDesignDramaticPauseIntensity.cinematic.value,
        },
        "personality": {
            "emotional_tone": [
                VoiceDesignEmotionalTone.serious.value,
                VoiceDesignEmotionalTone.inspirational.value,
            ],
            "authority_dominance": VoiceDesignAuthorityDominance.dominant.value,
            "warmth_coldness": VoiceDesignWarmthColdness.warm.value,
        },
    },
    VoiceDesignPresetName.borderline_angry_coach.value: {
        "identity": {
            "gender_presentation": VoiceDesignGenderPresentation.masculine.value,
            "age_impression": VoiceDesignAgeImpression.mature.value,
            "accent_pronunciation": VoiceDesignAccentPronunciation.american_english.value,
        },
        "voice_body": {
            "pitch": VoiceDesignPitch.low.value,
            "vocal_weight": VoiceDesignVocalWeight.heavy.value,
            "roughness_grit": VoiceDesignRoughness.rough.value,
        },
        "delivery": {
            "speaking_pace": VoiceDesignSpeakingPace.medium.value,
            "energy_level": VoiceDesignEnergyLevel.intense.value,
            "dramatic_pause_intensity": VoiceDesignDramaticPauseIntensity.strong.value,
        },
        "personality": {
            "emotional_tone": [
                VoiceDesignEmotionalTone.inspirational.value,
                VoiceDesignEmotionalTone.aggressive.value,
            ],
            "authority_dominance": VoiceDesignAuthorityDominance.commanding.value,
            "warmth_coldness": VoiceDesignWarmthColdness.slight_cold.value,
        },
    },
    VoiceDesignPresetName.dark_cinematic_narrator.value: {
        "identity": {
            "gender_presentation": VoiceDesignGenderPresentation.masculine.value,
            "age_impression": VoiceDesignAgeImpression.mature.value,
            "accent_pronunciation": VoiceDesignAccentPronunciation.neutral_english.value,
        },
        "voice_body": {
            "pitch": VoiceDesignPitch.very_low.value,
            "vocal_weight": VoiceDesignVocalWeight.heavy.value,
            "roughness_grit": VoiceDesignRoughness.gritty.value,
        },
        "delivery": {
            "speaking_pace": VoiceDesignSpeakingPace.very_slow.value,
            "energy_level": VoiceDesignEnergyLevel.controlled.value,
            "dramatic_pause_intensity": VoiceDesignDramaticPauseIntensity.cinematic.value,
        },
        "personality": {
            "emotional_tone": [
                VoiceDesignEmotionalTone.serious.value,
                VoiceDesignEmotionalTone.aggressive.value,
            ],
            "authority_dominance": VoiceDesignAuthorityDominance.dominant.value,
            "warmth_coldness": VoiceDesignWarmthColdness.cold.value,
        },
    },
}


def _voice_design_json_safe(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {
            key: _voice_design_json_safe(inner_value)
            for key, inner_value in value.items()
        }
    if isinstance(value, list):
        return [_voice_design_json_safe(inner_value) for inner_value in value]
    return value


def _voice_design_model_dump(model: BaseModel) -> Dict[str, Any]:
    if hasattr(model, "model_dump"):
        return _voice_design_json_safe(
            model.model_dump(exclude_none=True)  # type: ignore[attr-defined]
        )
    return _voice_design_json_safe(model.dict(exclude_none=True))


def _voice_design_deep_merge(
    base: Dict[str, Any], override: Dict[str, Any]
) -> Dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if (
            isinstance(value, dict)
            and isinstance(merged.get(key), dict)
        ):
            merged[key] = _voice_design_deep_merge(merged[key], value)
            continue
        merged[key] = value
    return merged


def _resolve_voice_design_profile(
    payload: VoiceDesignRequest,
) -> Optional[VoiceDesignVoiceProfile]:
    preset_data: Dict[str, Any] = {}
    if payload.preset_name is not None:
        preset_data = VOICE_DESIGN_PRESETS.get(payload.preset_name.value, {})

    custom_data: Dict[str, Any] = {}
    if payload.voice_profile is not None:
        custom_data = _voice_design_model_dump(payload.voice_profile)

    merged_profile = _voice_design_deep_merge(preset_data, custom_data)
    if not merged_profile:
        return None
    return VoiceDesignVoiceProfile(**merged_profile)


def _voice_design_invalid_parameter_content(
    field: str,
    message: str,
    received: Any = None,
    allowed_values: Optional[List[Any]] = None,
) -> Dict[str, Any]:
    details: Dict[str, Any] = {"field": field}
    if received is not None:
        details["received"] = received
    if allowed_values:
        details["allowed_values"] = allowed_values
    return {
        "success": False,
        "error": {
            "code": "INVALID_PARAMETER",
            "message": message,
            "details": details,
        },
    }


def _voice_design_request_payload(payload: Any) -> Dict[str, Any]:
    if isinstance(payload, BaseModel):
        return _voice_design_model_dump(payload)
    if isinstance(payload, dict):
        return _voice_design_json_safe(payload)
    if payload is None:
        return {}
    return {"raw_payload": _voice_design_json_safe(payload)}


def _record_sound_design_prompt(
    *,
    prompt_status: SoundDesignPromptStatus,
    request_payload: Any,
    response_payload: Dict[str, Any],
    request_id: Optional[str] = None,
    derived_instruction: Optional[str] = None,
    error_code: Optional[str] = None,
    error_message: Optional[str] = None,
) -> None:
    payload_doc = _voice_design_request_payload(request_payload)
    now = datetime.utcnow()
    language = payload_doc.get("language")
    preset_name = payload_doc.get("preset_name")
    text = str(payload_doc.get("text") or "")
    doc = SoundDesignPromptModel(
        sound_design_id=uuid4().hex,
        status=prompt_status,
        request_payload=payload_doc,
        response_payload=_voice_design_json_safe(response_payload),
        text=text,
        custom_voice_text=text,
        language=None if language is None else str(language),
        preset_name=None if preset_name is None else str(preset_name),
        request_id=request_id,
        derived_instruction=derived_instruction,
        error_code=error_code,
        error_message=error_message,
        created_at=now,
        updated_at=now,
    ).to_bson()

    try:
        db = get_db()
        db[SOUND_DESIGN_PROMPT_COLLECTION].insert_one(doc)
    except Exception:
        logger.exception(
            "Failed to store sound design prompt log sound_design_id=%s",
            doc["sound_design_id"],
        )


def _voice_design_error_allowed_values(error: Dict[str, Any]) -> Optional[List[Any]]:
    ctx = error.get("ctx") or {}
    enum_values = ctx.get("enum_values")
    if enum_values:
        return [
            value.value if hasattr(value, "value") else value
            for value in enum_values
        ]
    expected = ctx.get("expected")
    if isinstance(expected, str):
        raw_parts = expected.replace(" or ", ", ").split(",")
        parsed: List[Any] = []
        for raw_value in raw_parts:
            value = raw_value.strip().strip("'").strip('"')
            if not value:
                continue
            if value.isdigit():
                parsed.append(int(value))
                continue
            parsed.append(value)
        if parsed:
            return parsed
    return None


def _voice_design_error_field(loc: Tuple[Any, ...]) -> str:
    fields: List[str] = []
    for raw_part in loc:
        if raw_part == "body":
            continue
        if raw_part == "voice_profile":
            continue
        fields.append(str(raw_part))
    if not fields:
        return "body"
    return ".".join(fields)


def _voice_design_error_received(
    body: Any, loc: Tuple[Any, ...], fallback: Any
) -> Any:
    if fallback is not None:
        return fallback
    if body is None:
        return None

    current = body
    for raw_part in loc:
        if raw_part == "body":
            continue

        if isinstance(current, dict):
            if raw_part not in current:
                return None
            current = current[raw_part]
            continue

        if isinstance(current, list) and isinstance(raw_part, int):
            if raw_part < 0 or raw_part >= len(current):
                return None
            current = current[raw_part]
            continue

        return None
    return current


@app.exception_handler(RequestValidationError)
async def request_validation_exception(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    if not request.url.path.startswith(VOICE_DESIGN_ROUTE.rstrip("/")):
        return await request_validation_exception_handler(request, exc)

    request_payload = _voice_design_request_payload(getattr(exc, "body", None))
    errors = exc.errors()
    if not errors:
        content = _voice_design_invalid_parameter_content(
            field="body",
            message="Invalid request body",
        )
        _record_sound_design_prompt(
            prompt_status="failed",
            request_payload=request_payload,
            response_payload=content,
            error_code="INVALID_PARAMETER",
            error_message="Invalid request body",
        )
        return JSONResponse(status_code=400, content=content)

    primary_error = errors[0]
    loc = tuple(primary_error.get("loc", ()))
    field = _voice_design_error_field(loc)
    error_type = str(primary_error.get("type", ""))
    message = f"Invalid value for {field}"
    if "missing" in error_type:
        message = f"Missing required field {field}"

    received = _voice_design_error_received(
        getattr(exc, "body", None),
        loc,
        primary_error.get("input"),
    )
    allowed_values = _voice_design_error_allowed_values(primary_error)
    content = _voice_design_invalid_parameter_content(
        field=field,
        message=message,
        received=received,
        allowed_values=allowed_values,
    )
    _record_sound_design_prompt(
        prompt_status="failed",
        request_payload=request_payload,
        response_payload=content,
        error_code="INVALID_PARAMETER",
        error_message=message,
    )
    return JSONResponse(status_code=400, content=content)


def _serialize(doc: Dict[str, Any]) -> Dict[str, Any]:
    doc = dict(doc)
    doc.pop("_id", None)
    return doc


def _serialize_raw_post(doc: Dict[str, Any]) -> Dict[str, Any]:
    doc = dict(doc)
    if "_id" in doc:
        doc["_id"] = str(doc["_id"])
    return doc


def _serialize_with_id(doc: Dict[str, Any]) -> Dict[str, Any]:
    doc = dict(doc)
    if "_id" in doc:
        doc["_id"] = str(doc["_id"])
    return doc


def _normalize_audio_search_doc_for_response(
    db: Any,
    doc: Dict[str, Any],
) -> Dict[str, Any]:
    normalized = _serialize_with_id(doc)
    research_period = normalized.get("research_period")
    if (
        isinstance(research_period, dict)
        and research_period.get("start_date")
        and research_period.get("end_date")
    ):
        return normalized

    wizard_id = normalized.get("wizard_id")
    if not wizard_id:
        raise HTTPException(
            status_code=409,
            detail="audio search record is missing wizard_id",
        )

    wizard_doc = db[WIZARD_STEP_1_COLLECTION].find_one({"_id": _parse_object_id(wizard_id)})
    if wizard_doc is None:
        raise HTTPException(
            status_code=409,
            detail="audio search record is stored in a legacy format and cannot be normalized",
        )

    wizard_research_period = wizard_doc.get("research_period", {})
    if (
        not isinstance(wizard_research_period, dict)
        or not wizard_research_period.get("start_date")
        or not wizard_research_period.get("end_date")
    ):
        raise HTTPException(
            status_code=409,
            detail="wizard research period is missing for this audio search record",
        )

    normalized["research_period"] = wizard_research_period
    normalized["niche"] = normalized.get("niche") or wizard_doc.get("niche", "")
    normalized["maximum_results"] = (
        normalized.get("maximum_results") or DEFAULT_AUDIO_SEARCH_MAX_RESULTS
    )

    db[AUDIO_SEARCH_COLLECTION].find_one_and_update(
        {"_id": doc["_id"]},
        {
            "$set": {
                "research_period": wizard_research_period,
                "niche": normalized["niche"],
                "maximum_results": normalized["maximum_results"],
                "updated_at": _wizard_now_str(),
            }
        },
    )
    return normalized


def _parse_object_id(raw_id: str) -> ObjectId:
    try:
        return ObjectId(raw_id)
    except (InvalidId, TypeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid _id") from exc


def _parse_iso_date_or_400(raw_value: str, field_name: str) -> str:
    try:
        parsed = datetime.strptime(raw_value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} must be in YYYY-MM-DD format",
        ) from exc

    if parsed > date.today():
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} cannot be in the future",
        )

    return parsed.isoformat()


def _validate_wizard_dates_or_400(start_date: str, end_date: str) -> Dict[str, str]:
    normalized_start = _parse_iso_date_or_400(start_date, "start_date")
    normalized_end = _parse_iso_date_or_400(end_date, "end_date")
    if normalized_start > normalized_end:
        raise HTTPException(
            status_code=400,
            detail="start_date must be less than or equal to end_date",
        )
    return {
        "start_date": normalized_start,
        "end_date": normalized_end,
    }


def _validate_step_2_max_results_or_400(maximum_results: Optional[int]) -> int:
    normalized = (
        maximum_results
        if maximum_results is not None
        else DEFAULT_STEP_2_MAX_RESULTS
    )
    if (
        normalized < MIN_STEP_2_MAX_RESULTS
        or normalized > DEFAULT_STEP_2_MAX_RESULTS
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "maximum_results must be between "
                f"{MIN_STEP_2_MAX_RESULTS} and {DEFAULT_STEP_2_MAX_RESULTS}"
            ),
        )
    return normalized


def _validate_audio_search_max_results_or_400(maximum_results: Optional[int]) -> int:
    normalized = (
        maximum_results
        if maximum_results is not None
        else DEFAULT_AUDIO_SEARCH_MAX_RESULTS
    )
    if (
        normalized < MIN_AUDIO_SEARCH_MAX_RESULTS
        or normalized > DEFAULT_AUDIO_SEARCH_MAX_RESULTS
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "maximum_results must be between "
                f"{MIN_AUDIO_SEARCH_MAX_RESULTS} and {DEFAULT_AUDIO_SEARCH_MAX_RESULTS}"
            ),
        )
    return normalized


def _resolve_transition_name_or_400(
    db: Any,
    transition_name: Optional[str],
    *,
    allow_default: bool,
) -> str:
    try:
        return AvailableTransitionService.resolve_transition_name(
            db,
            transition_name,
            allow_default=allow_default,
            require_active=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _resolve_transition_duration_or_400(
    transition_duration: Any,
    *,
    default: float = DEFAULT_TRANSITION_DURATION,
) -> float:
    try:
        return normalize_transition_duration(
            transition_duration,
            default=default,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class CallApiRequest(BaseModel):
    ai_type: str = Field(..., min_length=1)
    input: Dict[str, Any] = Field(default_factory=dict)


class CallApiResponse(BaseModel):
    message: str
    ai_type: str
    job_id: str
    status: str


class VoiceCloneEnqueueRequest(BaseModel):
    ref_audio_path: str = Field(..., min_length=1)
    ref_text: str = Field(..., min_length=1)


class VoiceCloneEnqueueResponse(BaseModel):
    message: str
    voice_clone_job_id: str
    status: str


class CustomVoiceDesignEnqueueRequest(BaseModel):
    request_id: str = Field(..., min_length=1)


class CustomVoiceStatusResponse(BaseModel):
    request_id: str
    status: str
    custom_voice_available: bool
    error_code: Optional[str] = None
    error_message: Optional[str] = None


def _parse_hms(value: str) -> int:
    parts = value.split(":")
    if len(parts) != 3:
        raise HTTPException(status_code=400, detail="Invalid time format")
    hours, minutes, seconds = parts
    try:
        h = int(hours)
        m = int(minutes)
        s = int(seconds)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid time format") from exc
    if h < 0 or m < 0 or s < 0 or m > 59 or s > 59:
        raise HTTPException(status_code=400, detail="Invalid time format")
    return h * 3600 + m * 60 + s


def _format_hms(total_seconds: float) -> str:
    total = int(total_seconds)
    hours = total // 3600
    minutes = (total % 3600) // 60
    seconds = total % 60
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _probe_duration_seconds(file_location: str) -> float:
    path = Path(file_location)
    if not path.exists():
        raise HTTPException(status_code=400, detail="file_location not found")
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        raise HTTPException(status_code=400, detail="Unable to read media duration")
    try:
        return float(result.stdout.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid media duration") from exc


def _resolve_existing_media_path(raw_path: str) -> Path:
    candidate = Path(raw_path)
    candidates: List[Path] = []
    if candidate.is_absolute():
        candidates.append(candidate)
    else:
        candidates.extend(
            [
                Path.cwd() / candidate,
                REPO_ROOT / candidate,
                (REPO_ROOT / "backend") / candidate,
            ]
        )

    for path in candidates:
        if path.exists():
            return path.resolve()

    return candidate if candidate.is_absolute() else (REPO_ROOT / candidate)


def _validate_times(start_time: str, end_time: str, duration_seconds: float) -> None:
    start_seconds = _parse_hms(start_time)
    end_seconds = _parse_hms(end_time)
    if start_seconds < 0:
        raise HTTPException(status_code=400, detail="start_time must be >= 00:00:00")
    if end_seconds > int(duration_seconds):
        raise HTTPException(status_code=400, detail="end_time exceeds file duration")
    if end_seconds <= start_seconds:
        raise HTTPException(status_code=400, detail="end_time must be > start_time")


def _validate_transition_duration_against_parts(
    parts: List[Dict[str, Any]],
    transition_duration: float,
) -> None:
    if transition_duration <= 0:
        return

    for index, part in enumerate(parts, start=1):
        start_seconds = _parse_hms(str(part.get("start_time", "")))
        end_seconds = _parse_hms(str(part.get("end_time", "")))
        clip_duration = end_seconds - start_seconds
        if clip_duration <= transition_duration:
            part_number = part.get("part_number", index)
            raise HTTPException(
                status_code=400,
                detail=(
                    "part "
                    f"{part_number} must be longer than transition_duration "
                    f"({transition_duration:.1f}s)"
                ),
            )


def _require_video_for_text_overlay(db: Any, video_id: str) -> Dict[str, Any]:
    video_doc = db.videos.find_one({"video_id": video_id})
    if video_doc is None:
        raise HTTPException(status_code=404, detail="video not found")
    return video_doc


def _require_completed_video_for_text_overlay(db: Any, video_id: str) -> Dict[str, Any]:
    video_doc = _require_video_for_text_overlay(db, video_id)

    status_value = str(video_doc.get("status") or "").strip().lower()
    if status_value != "completed":
        raise HTTPException(status_code=409, detail="video is not completed yet")

    output_file_location = str(video_doc.get("output_file_location") or "").strip()
    if not output_file_location:
        raise HTTPException(status_code=404, detail="output file not available")

    output_path = _resolve_existing_media_path(output_file_location)
    if not output_path.exists():
        raise HTTPException(status_code=404, detail="output file not found")

    return video_doc


def _normalize_overlay_item(item: Dict[str, Any]) -> Dict[str, Any]:
    start_time = float(item.get("start_time", 0.0))
    end_time = float(item.get("end_time", 0.0))
    duration = end_time - start_time

    normalized = dict(item)
    normalized["start_time"] = start_time
    normalized["end_time"] = end_time
    normalized["duration"] = duration
    return normalized


async def _require_worker_health(
    redis: Any, queue_name: str, worker_label: str
) -> None:
    health_key = queue_health_key(queue_name)
    health_data = await redis.get(health_key)
    if health_data:
        return
    logger.error(
        "%s worker is unavailable. Missing health key=%s queue=%s",
        worker_label,
        health_key,
        queue_name,
    )
    raise HTTPException(
        status_code=503,
        detail=f"{worker_label} worker unavailable",
    )


def _normalize_worker_key(worker_key: str) -> str:
    normalized = worker_key.strip().lower()
    if normalized not in CONTROL_PANEL_WORKERS:
        raise HTTPException(status_code=404, detail="Worker not found")
    return normalized


@app.get(CONTROL_PANEL_WORKERS_ROUTE, response_model=WorkerControlListResponse)
def list_control_panel_workers() -> WorkerControlListResponse:
    workers = worker_process_manager.list_workers()
    return WorkerControlListResponse(workers=workers)


@app.post(
    f"{CONTROL_PANEL_WORKERS_ROUTE}/{{worker_key}}/start",
    response_model=WorkerControlActionResponse,
)
def start_control_panel_worker(worker_key: str) -> WorkerControlActionResponse:
    normalized_key = _normalize_worker_key(worker_key)
    worker, started = worker_process_manager.start_worker(normalized_key)
    message = f"{worker.name} started" if started else f"{worker.name} already running"
    return WorkerControlActionResponse(message=message, worker=worker)


@app.post(
    f"{CONTROL_PANEL_WORKERS_ROUTE}/{{worker_key}}/stop",
    response_model=WorkerControlActionResponse,
)
def stop_control_panel_worker(worker_key: str) -> WorkerControlActionResponse:
    normalized_key = _normalize_worker_key(worker_key)
    worker, stopped = worker_process_manager.stop_worker(normalized_key)
    message = f"{worker.name} stopped" if stopped else f"{worker.name} already stopped"
    return WorkerControlActionResponse(message=message, worker=worker)


@app.get(CONTROL_PANEL_ERROR_LOG_ROUTE, response_model=WorkerErrorLogResponse)
def list_control_panel_error_log() -> WorkerErrorLogResponse:
    # Placeholder for now; log aggregation will be added in a later step.
    return WorkerErrorLogResponse(logs=[])


@app.get(VOICE_DESIGN_PRESETS_ROUTE)
def list_voice_design_presets() -> Dict[str, Any]:
    return SoundPromptPreset.get_presets()


@app.get(f"{VOICE_DESIGN_PRESETS_ROUTE}/{{preset_id}}")
def get_voice_design_preset(preset_id: str) -> Any:
    response = SoundPromptPreset.get_preset_value(preset_id)
    if response.get("success"):
        return response
    return JSONResponse(status_code=404, content=response)


@app.post(VOICE_DESIGN_ROUTE, response_model=VoiceDesignResponse)
def create_voice_design(payload: VoiceDesignRequest) -> Any:
    request_payload = _voice_design_model_dump(payload)

    try:
        profile = _resolve_voice_design_profile(payload)
        if profile is None:
            message = "Either preset_name or voice_profile is required"
            content = _voice_design_invalid_parameter_content(
                field="voice_profile",
                message=message,
            )
            _record_sound_design_prompt(
                prompt_status="failed",
                request_payload=request_payload,
                response_payload=content,
                error_code="INVALID_PARAMETER",
                error_message=message,
            )
            return JSONResponse(status_code=400, content=content)

        profile_data = _voice_design_model_dump(profile)
        try:
            resolved_profile = SoundPromptVoiceProfile(**profile_data)
        except ValidationError as exc:
            errors = exc.errors()
            primary_error = errors[0] if errors else {}
            loc = tuple(primary_error.get("loc", ()))
            field = "voice_profile"
            if loc:
                field = f"voice_profile.{'.'.join(str(part) for part in loc)}"
            message = (
                "Resolved voice_profile is incomplete. "
                "Provide a complete profile or use a complete preset."
            )
            content = _voice_design_invalid_parameter_content(
                field=field,
                message=message,
                received=profile_data,
                allowed_values=_voice_design_error_allowed_values(primary_error),
            )
            _record_sound_design_prompt(
                prompt_status="failed",
                request_payload=request_payload,
                response_payload=content,
                error_code="INVALID_PARAMETER",
                error_message=message,
            )
            return JSONResponse(status_code=400, content=content)

        derived_instruction = SoundPromptCreator.build_voice_instruction(resolved_profile)
        request_id = str(uuid4())
        response_payload = {
            "success": True,
            "request_id": request_id,
            "derived_instruction": derived_instruction,
        }
        _record_sound_design_prompt(
            prompt_status="passed",
            request_payload=request_payload,
            response_payload=response_payload,
            request_id=request_id,
            derived_instruction=derived_instruction,
        )

        logger.info(
            "Voice design generated request_id=%s language=%s preset=%s",
            request_id,
            payload.language.value,
            payload.preset_name.value if payload.preset_name is not None else None,
        )
        return response_payload
    except Exception as exc:
        failure_content = {
            "success": False,
            "error": {
                "code": "INTERNAL_SERVER_ERROR",
                "message": "Internal server error",
            },
        }
        _record_sound_design_prompt(
            prompt_status="failed",
            request_payload=request_payload,
            response_payload=failure_content,
            error_code="INTERNAL_SERVER_ERROR",
            error_message=str(exc),
        )
        raise


@app.post("/enqueue/custom_voice_design")
async def enqueue_custom_voice_design(
    payload: CustomVoiceDesignEnqueueRequest,
) -> JSONResponse:
    request_id = payload.request_id.strip()
    if not request_id:
        raise HTTPException(status_code=400, detail="request_id is required")

    db = get_db()
    prompt_doc = db[SOUND_DESIGN_PROMPT_COLLECTION].find_one(
        {"request_id": request_id},
        {"_id": 0, "status": 1},
    )
    if prompt_doc is None:
        raise HTTPException(status_code=404, detail="request_id not found")

    if prompt_doc.get("status") != "passed":
        raise HTTPException(
            status_code=409,
            detail="voice design is not in passed state",
        )

    try:
        redis = await create_pool(RedisSettings.from_dsn(REDIS_URL))
    except Exception as exc:
        logger.error("Unable to connect to Redis: %s", exc)
        raise HTTPException(status_code=503, detail="redis unavailable") from exc

    try:
        await _require_worker_health(
            redis,
            SOUND_DESIGNER_QUEUE_NAME,
            "sound designer",
        )
        job = await redis.enqueue_job(
            "process_sound_design",
            request_id,
            _queue_name=SOUND_DESIGNER_QUEUE_NAME,
        )
    finally:
        await redis.close()

    if job is None:
        raise HTTPException(status_code=500, detail="enqueue failed")

    logger.info(
        "Enqueued sound designer job request_id=%s as arq job %s",
        request_id,
        job.job_id,
    )
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "message": "custom voice design job queued",
            "request_id": request_id,
            "job_id": job.job_id,
            "status": "queued",
        },
    )


@app.post("/wizard/video-assets", status_code=201)
def create_wizard_video_asset(file: UploadFile = File(...)) -> Dict[str, Any]:
    """Store a wizard video and return only an opaque reference and playable URL."""
    _reels().require("upload")
    media_type = (file.content_type or "").lower()
    extension = WIZARD_VIDEO_TYPES.get(media_type)
    if not extension or Path(file.filename or "").suffix.lower() != extension:
        raise HTTPException(status_code=400, detail="Supported video formats: MP4, WebM, MOV")
    asset_id = uuid4().hex
    root = Path(UPLOAD_FILES_LOCATION).resolve()
    root.mkdir(parents=True, exist_ok=True)
    destination = root / f"{asset_id}{extension}"
    size = 0
    try:
        with destination.open("xb") as output:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > WIZARD_UPLOAD_MAX_BYTES:
                    raise HTTPException(status_code=413, detail="Video exceeds 1,000 MB")
                output.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail="Video is empty")
        get_db()[WIZARD_ASSET_COLLECTION].insert_one({
            "asset_id": asset_id, "stored_name": destination.name,
            "principal_id": INSTALLATION_PRINCIPAL.principal_id,
            "original_name": Path(file.filename or "").name,
            "media_type": media_type, "size": size, "created_at": datetime.utcnow(),
        })
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        file.file.close()
    return {"asset_id": asset_id, "file_name": Path(file.filename or "").name,
            "size": size, "media_type": media_type,
            "preview_url": f"/api/wizard/video-assets/{asset_id}/stream"}


def _get_wizard_asset(asset_id: str) -> tuple[dict, Path]:
    if not re.fullmatch(r"[0-9a-f]{32}", asset_id):
        raise HTTPException(status_code=404, detail="Video asset not found")
    doc = get_db()[WIZARD_ASSET_COLLECTION].find_one({"asset_id": asset_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Video asset not found")
    if doc.get("principal_id") not in {None, INSTALLATION_PRINCIPAL.principal_id}:
        raise HTTPException(status_code=404, detail="Video asset not found")
    root = Path(UPLOAD_FILES_LOCATION).resolve()
    path = (root / str(doc.get("stored_name", ""))).resolve()
    if path.parent != root or not path.is_file():
        raise HTTPException(status_code=404, detail="Video asset not found")
    return doc, path


@app.get("/wizard/video-assets/{asset_id}")
def get_wizard_video_asset(asset_id: str) -> Dict[str, Any]:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "asset access is unavailable")
    doc, _ = _get_wizard_asset(asset_id)
    return {"asset_id": asset_id, "file_name": doc["original_name"],
            "size": doc["size"], "media_type": doc["media_type"],
            "preview_url": f"/api/wizard/video-assets/{asset_id}/stream"}


@app.get("/wizard/video-assets/{asset_id}/stream")
def stream_wizard_video_asset(asset_id: str) -> FileResponse:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "asset access is unavailable")
    doc, path = _get_wizard_asset(asset_id)
    return FileResponse(path, media_type=doc["media_type"],
                        headers={"Cache-Control": "private, no-store", "Accept-Ranges": "bytes"})


@app.post("/uploads")
def upload_video_file(file: UploadFile = File(...)) -> Dict[str, Any]:
    _reels().require("upload")
    if not file.filename:
        raise HTTPException(status_code=400, detail="file is required")
    if file.content_type and not (
        file.content_type.startswith("video/")
        or file.content_type.startswith("audio/")
    ):
        raise HTTPException(
            status_code=400,
            detail="only video or audio uploads are supported",
        )

    upload_dir = Path(UPLOAD_FILES_LOCATION)
    upload_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(file.filename).suffix
    stored_name = f"{uuid4().hex}{ext}"
    destination = upload_dir / stored_name

    try:
        with destination.open("wb") as buffer:
            shutil.copyfileobj(file.file, buffer)
    finally:
        file.file.close()

    return {
        "file_name": file.filename,
        "stored_name": stored_name,
        "file_location": str(destination.resolve()),
    }


@app.post("/videos/audio/denoise", response_model=AudioDenoiseQueued, status_code=202)
async def enqueue_audio_denoise(payload: AudioDenoiseRequest) -> Dict[str, Any]:
    _reels().require("noise_reduction")
    if not AUDIO_DENOISE_ENABLED:
        raise HTTPException(status_code=503, detail="Audio denoising is disabled")
    try:
        source = resolve_upload(payload.input_file_path, UPLOAD_FILES_LOCATION)
        validate_denoise_media(probe_denoise_media(source))
        engine = get_audio_denoise_engine(AUDIO_DENOISE_ENGINE)
        if payload.noise_reduction not in engine.supported_presets:
            raise DenoiseError("Preset is unsupported by configured engine")
    except (DenoiseError, OSError, ImportError, RuntimeError) as exc:
        raise HTTPException(status_code=400 if isinstance(exc, DenoiseError) else 503, detail=str(exc)) from exc
    job_id = uuid4().hex
    collection = get_db()[AUDIO_DENOISE_COLLECTION]
    collection.insert_one({"job_id": job_id, "status": "queued", "input_file_path": str(source), "original_filename": source.name, "noise_reduction": payload.noise_reduction, "engine": AUDIO_DENOISE_ENGINE, "created_at": datetime.utcnow(), "updated_at": datetime.utcnow()})
    try:
        redis = await create_pool(RedisSettings.from_dsn(REDIS_URL))
        try:
            job = await redis.enqueue_job("process_audio_denoise", job_id, _queue_name=AUDIO_DENOISE_QUEUE_NAME)
        finally:
            await redis.close()
        if job is None:
            raise RuntimeError("Queue rejected job")
    except Exception as exc:
        collection.update_one({"job_id": job_id}, {"$set": {"status": "failed", "error": "Queue unavailable", "updated_at": datetime.utcnow()}})
        raise HTTPException(status_code=503, detail="Denoising queue unavailable") from exc
    return {"job_id": job_id, "status": "queued", "input_file_path": str(source)}


@app.get("/videos/audio/denoise/{job_id}")
def get_audio_denoise_job(job_id: str) -> Dict[str, Any]:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "job access is unavailable")
    doc = get_db()[AUDIO_DENOISE_COLLECTION].find_one({"job_id": job_id}, {"_id": 0})
    if doc is None:
        raise HTTPException(status_code=404, detail="Denoising job not found")
    return doc


@app.get("/videos/audio/denoise/{job_id}/download")
def download_audio_denoise_job(job_id: str) -> FileResponse:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "output is unavailable")
    doc = get_db()[AUDIO_DENOISE_COLLECTION].find_one({"job_id": job_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="Denoising job not found")
    if doc.get("status") != "completed":
        raise HTTPException(status_code=409, detail="Denoising output is not ready")
    output_root = Path(os.getenv("OUTPUT_FILES_LOCATION", "./outputs")).resolve()
    path = (output_root / str(doc.get("output_filename", ""))).resolve()
    if path.parent != output_root or not path.is_file():
        raise HTTPException(status_code=404, detail="Denoising output not found")
    return FileResponse(path, media_type="video/mp4", filename=path.name)


@app.post("/available-transitions", response_model=AvailableTransitionSchema)
def create_available_transition(payload: AvailableTransitionCreate) -> Dict[str, Any]:
    db = get_db()
    normalized_name = AvailableTransitionService.normalize_name(payload.name)
    if not AvailableTransitionService.is_supported_name(normalized_name):
        raise HTTPException(status_code=400, detail="transition name is not supported")

    now = datetime.utcnow()
    doc = {
        "id": (payload.id or normalized_name).strip(),
        "name": normalized_name,
        "active": True if payload.active is None else payload.active,
        "date_added": now,
        "date_updated": now,
    }

    try:
        db[AVAILABLE_TRANSITIONS_COLLECTION].insert_one(doc)
    except DuplicateKeyError as exc:
        logger.error("Duplicate transition insert: %s", exc)
        raise HTTPException(status_code=409, detail="transition already exists") from exc

    return _serialize(doc)


@app.get("/available-transitions", response_model=List[AvailableTransitionSchema])
def list_available_transitions(active: Optional[bool] = None) -> List[Dict[str, Any]]:
    db = get_db()
    docs = AvailableTransitionService.list_transitions(db, active=active)
    return [_serialize(doc) for doc in docs]


@app.get("/available-transitions/{transition_id}", response_model=AvailableTransitionSchema)
def get_available_transition(transition_id: str) -> Dict[str, Any]:
    db = get_db()
    doc = db[AVAILABLE_TRANSITIONS_COLLECTION].find_one({"id": transition_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="available transition not found")
    return _serialize(doc)


@app.patch("/available-transitions/{transition_id}", response_model=AvailableTransitionSchema)
def update_available_transition(
    transition_id: str, payload: AvailableTransitionUpdate
) -> Dict[str, Any]:
    db = get_db()
    existing = db[AVAILABLE_TRANSITIONS_COLLECTION].find_one({"id": transition_id})
    if existing is None:
        raise HTTPException(status_code=404, detail="available transition not found")

    update = payload.dict(exclude_unset=True)
    if "name" in update:
        normalized_name = AvailableTransitionService.normalize_name(update["name"])
        if not AvailableTransitionService.is_supported_name(normalized_name):
            raise HTTPException(status_code=400, detail="transition name is not supported")
        update["name"] = normalized_name
    update["date_updated"] = datetime.utcnow()

    try:
        doc = db[AVAILABLE_TRANSITIONS_COLLECTION].find_one_and_update(
            {"id": transition_id},
            {"$set": update},
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError as exc:
        logger.error("Duplicate transition update: %s", exc)
        raise HTTPException(status_code=409, detail="transition already exists") from exc

    if doc is None:
        raise HTTPException(status_code=404, detail="available transition not found")

    return _serialize(doc)


@app.delete("/available-transitions/{transition_id}", response_model=AvailableTransitionSchema)
def delete_available_transition(transition_id: str) -> Dict[str, Any]:
    db = get_db()
    doc = db[AVAILABLE_TRANSITIONS_COLLECTION].find_one_and_delete({"id": transition_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="available transition not found")
    return _serialize(doc)


@app.post("/videos", response_model=VideoSchema)
def create_video(payload: VideoCreate) -> Dict[str, Any]:
    db = get_db()
    now = datetime.utcnow()
    video_id = uuid4().hex
    transition_name = _resolve_transition_name_or_400(
        db,
        payload.transition_name,
        allow_default=True,
    )
    transition_duration = _resolve_transition_duration_or_400(
        payload.transition_duration
    )

    doc = {
        "video_id": video_id,
        "video_title": payload.video_title,
        "transition_name": transition_name,
        "transition_duration": transition_duration,
        "video_size": payload.video_size,
        "video_introduction": payload.video_introduction,
        "creation_time": now,
        "modification_time": now,
        "active": True if payload.active is None else payload.active,
        "video_tags": payload.video_tags or [],
        "status": "created",
        "output_file_location": None,
        "job_id": None,
        "error_reason": None,
    }

    try:
        db.videos.insert_one(doc)
    except DuplicateKeyError as exc:
        logger.error("Duplicate video_id on insert: %s", exc)
        raise HTTPException(status_code=409, detail="video_id already exists") from exc

    logger.info("Created video %s", video_id)
    return _serialize(doc)


@app.get("/videos", response_model=List[VideoSchema])
def list_videos() -> List[Dict[str, Any]]:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "video listing is unavailable")
    try:
        db = get_db()
        docs = [_serialize(doc) for doc in db.videos.find({})]
        logger.info(f"Documents length: {len(docs)}\n{docs}")
        return docs
    except Exception as exc:
        logger.exception("Failed to list videos")
        raise HTTPException(status_code=500, detail="Unable to list videos") from exc


@app.get("/videos/{video_id}", response_model=VideoSchema)
def get_video(video_id: str) -> Dict[str, Any]:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "video status is unavailable")
    db = get_db()
    doc = db.videos.find_one({"video_id": video_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="video not found")
    return _serialize(doc)


@app.post("/videos/{video_id}/text-overlays", response_model=VideoTextSchema)
def add_video_text_overlays(
    video_id: str, payload: VideoTextOverlayItemsUpsert
) -> Dict[str, Any]:
    db = get_db()
    video_doc = _require_video_for_text_overlay(db, video_id)

    incoming_overlays = [item.dict() for item in payload.overlays]
    if not incoming_overlays:
        raise HTTPException(status_code=400, detail="at least one overlay is required")

    existing_doc = db[VIDEO_OVERLAY_TEXT_COLLECTION].find_one({"video_id": video_id})
    replaced_overlays = [_normalize_overlay_item(item) for item in incoming_overlays]

    output_video_path = payload.output_video_path.strip()
    if not output_video_path and existing_doc is not None:
        output_video_path = str(existing_doc.get("output_video_path") or "").strip()

    input_video_path = str(video_doc.get("output_file_location") or "").strip()
    if not input_video_path and existing_doc is not None:
        input_video_path = str(existing_doc.get("input_video_path") or "").strip()

    result_payload: Dict[str, Any] = {
        "video_id": video_id,
        "input_video_path": input_video_path,
        "output_video_path": output_video_path,
        "status": "pending",
        "message": "Text overlays saved. Ready to enqueue.",
        "video_overlay_config": {
            "has_text_overlays": len(replaced_overlays) > 0,
            "total_overlays": len(replaced_overlays),
            "overlays": replaced_overlays,
        },
        "exception": None,
    }

    model = VideoTextModel.from_response(result_payload)
    db[VIDEO_OVERLAY_TEXT_COLLECTION].update_one(
        {"video_id": model.video_id},
        model.to_upsert_update(),
        upsert=True,
    )

    saved_doc = db[VIDEO_OVERLAY_TEXT_COLLECTION].find_one({"video_id": video_id})
    if saved_doc is None:
        raise HTTPException(status_code=500, detail="failed to save text overlays")

    return _serialize(saved_doc)


@app.get("/videos/{video_id}/text-overlays", response_model=VideoTextSchema)
def get_video_text_overlays(video_id: str) -> Dict[str, Any]:
    db = get_db()
    _require_video_for_text_overlay(db, video_id)
    doc = db[VIDEO_OVERLAY_TEXT_COLLECTION].find_one({"video_id": video_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="text overlays not found for video")
    return _serialize(doc)


@app.post(
    "/enqueue/text-overlay",
    response_model=TextOverlayEnqueueResponse,
)
async def enqueue_text_overlay(payload: TextOverlayEnqueueRequest) -> JSONResponse:
    _reels().require("render")
    db = get_db()
    video_id = payload.video_id.strip()
    _require_completed_video_for_text_overlay(db, video_id)

    text_doc = db[VIDEO_OVERLAY_TEXT_COLLECTION].find_one({"video_id": video_id})
    if text_doc is None:
        raise HTTPException(status_code=404, detail="text overlays not found for video")

    config = text_doc.get("video_overlay_config") or {}
    overlays = config.get("overlays") or []
    if not isinstance(overlays, list) or len(overlays) == 0:
        raise HTTPException(status_code=400, detail="at least one overlay is required")

    declared_total = int(config.get("total_overlays", len(overlays)))
    if declared_total != len(overlays):
        raise HTTPException(status_code=409, detail="overlay list is incomplete")

    existing_job = db[TEXT_OVERLAY_JOB_COLLECTION].find_one(
        {"video_id": video_id},
        {"status": 1},
    )
    if existing_job is not None:
        status_value = str(existing_job.get("status") or "").strip().lower()
        if status_value in {"pending", "progressing"}:
            raise HTTPException(
                status_code=409,
                detail="text overlay job already in progress",
            )

    now = datetime.utcnow()
    job_doc = TextOverlayJobModel(
        video_id=video_id,
        status="pending",
        status_message="job queued",
        arq_job_id=None,
        created_at=now,
        updated_at=now,
    ).to_bson()

    db[TEXT_OVERLAY_JOB_COLLECTION].update_one(
        {"video_id": video_id},
        {
            "$set": {
                "status": job_doc["status"],
                "status_message": job_doc["status_message"],
                "arq_job_id": None,
                "updated_at": now,
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )

    try:
        redis = await create_pool(RedisSettings.from_dsn(REDIS_URL))
    except Exception as exc:
        db[TEXT_OVERLAY_JOB_COLLECTION].update_one(
            {"video_id": video_id},
            {
                "$set": {
                    "status": "error",
                    "status_message": "redis unavailable",
                    "updated_at": datetime.utcnow(),
                }
            },
        )
        logger.error("Unable to connect to Redis: %s", exc)
        raise HTTPException(status_code=503, detail="redis unavailable") from exc

    try:
        job = await redis.enqueue_job(
            "process_text_overlay_job",
            video_id,
            _queue_name=TEXT_OVERLAY_QUEUE_NAME,
        )
    except Exception as exc:
        db[TEXT_OVERLAY_JOB_COLLECTION].update_one(
            {"video_id": video_id},
            {
                "$set": {
                    "status": "error",
                    "status_message": "enqueue failed",
                    "updated_at": datetime.utcnow(),
                }
            },
        )
        logger.error("Failed to enqueue text overlay job: %s", exc)
        raise HTTPException(status_code=500, detail="enqueue failed") from exc
    finally:
        await redis.close()

    if job is None:
        db[TEXT_OVERLAY_JOB_COLLECTION].update_one(
            {"video_id": video_id},
            {
                "$set": {
                    "status": "error",
                    "status_message": "enqueue failed",
                    "updated_at": datetime.utcnow(),
                }
            },
        )
        raise HTTPException(status_code=500, detail="enqueue failed")

    now = datetime.utcnow()
    db[TEXT_OVERLAY_JOB_COLLECTION].update_one(
        {"video_id": video_id},
        {
            "$set": {
                "status": "pending",
                "status_message": "job queued",
                "arq_job_id": job.job_id,
                "updated_at": now,
            }
        },
    )
    db[VIDEO_OVERLAY_TEXT_COLLECTION].update_one(
        {"video_id": video_id},
        {
            "$set": {
                "status": "pending",
                "message": "Text overlay job queued",
                "exception": None,
                "modification_time": now,
            }
        },
    )

    logger.info("Enqueued text overlay for video %s as job %s", video_id, job.job_id)
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "message": "text overlay job queued",
            "video_id": video_id,
            "job_id": job.job_id,
            "status": "pending",
        },
    )


@app.get("/text-overlay-jobs")
def list_text_overlay_jobs() -> List[Dict[str, Any]]:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "job listing is unavailable")
    db = get_db()
    docs = list(
        db[TEXT_OVERLAY_JOB_COLLECTION]
        .find({}, {"_id": 0})
        .sort("updated_at", -1)
    )
    job_docs = [dict(doc) for doc in docs]

    video_ids = [
        str(doc.get("video_id") or "").strip()
        for doc in job_docs
        if str(doc.get("video_id") or "").strip()
    ]
    if not video_ids:
        return job_docs

    overlay_cursor = db[VIDEO_OVERLAY_TEXT_COLLECTION].find(
        {"video_id": {"$in": video_ids}},
        {"_id": 0, "video_id": 1, "output_video_path": 1, "status": 1},
    )
    overlay_map: Dict[str, Dict[str, Any]] = {}
    for overlay_doc in overlay_cursor:
        video_id = str(overlay_doc.get("video_id") or "").strip()
        if not video_id:
            continue
        overlay_map[video_id] = dict(overlay_doc)

    for doc in job_docs:
        video_id = str(doc.get("video_id") or "").strip()
        overlay_doc = overlay_map.get(video_id, {})
        doc["output_video_path"] = str(overlay_doc.get("output_video_path") or "").strip()
        doc["overlay_result_status"] = str(overlay_doc.get("status") or "").strip().lower()

    return job_docs


@app.get("/videos/{video_id}/text-overlays/download")
def download_text_overlay_video(video_id: str) -> FileResponse:
    db = get_db()
    job_doc = db[TEXT_OVERLAY_JOB_COLLECTION].find_one(
        {"video_id": video_id},
        {"_id": 0, "status": 1},
    )
    if job_doc is None:
        raise HTTPException(status_code=404, detail="text overlay job not found")

    job_status = str(job_doc.get("status") or "").strip().lower()
    if job_status != "finished":
        raise HTTPException(status_code=409, detail="text overlay is not finished yet")

    overlay_doc = db[VIDEO_OVERLAY_TEXT_COLLECTION].find_one(
        {"video_id": video_id},
        {"_id": 0, "status": 1, "output_video_path": 1},
    )
    if overlay_doc is None:
        raise HTTPException(status_code=404, detail="text overlay result not found")

    overlay_status = str(overlay_doc.get("status") or "").strip().lower()
    if overlay_status != "success":
        raise HTTPException(status_code=409, detail="text overlay result is not available")

    output_video_path = str(overlay_doc.get("output_video_path") or "").strip()
    if not output_video_path:
        raise HTTPException(status_code=404, detail="text overlay output file not available")

    output_path = _resolve_existing_media_path(output_video_path)
    if not output_path.exists():
        raise HTTPException(status_code=404, detail="text overlay output file not found")

    return FileResponse(
        path=output_path,
        media_type="video/mp4",
        filename=output_path.name,
    )


@app.get("/videos/{video_id}/download")
def download_video(video_id: str) -> FileResponse:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "output is unavailable")
    db = get_db()
    doc = db.videos.find_one({"video_id": video_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="video not found")

    status_value = str(doc.get("status") or "").strip().lower()
    if status_value != "completed":
        raise HTTPException(status_code=409, detail="video is not completed yet")

    output_file_location = str(doc.get("output_file_location") or "").strip()
    if not output_file_location:
        raise HTTPException(status_code=404, detail="output file not available")

    output_path = _resolve_existing_media_path(output_file_location)
    if not output_path.exists():
        raise HTTPException(status_code=404, detail="output file not found")

    return FileResponse(
        path=output_path,
        media_type="video/mp4",
        filename=output_path.name,
    )


@app.patch("/videos/{video_id}", response_model=VideoSchema)
def update_video(video_id: str, payload: VideoUpdate) -> Dict[str, Any]:
    db = get_db()
    update = payload.dict(exclude_unset=True)
    if "transition_name" in update:
        update["transition_name"] = _resolve_transition_name_or_400(
            db,
            update.get("transition_name"),
            allow_default=True,
        )
    if "transition_duration" in update:
        update["transition_duration"] = _resolve_transition_duration_or_400(
            update.get("transition_duration")
        )
    update["modification_time"] = datetime.utcnow()

    doc = db.videos.find_one_and_update(
        {"video_id": video_id},
        {"$set": update},
        return_document=ReturnDocument.AFTER,
    )

    if doc is None:
        raise HTTPException(status_code=404, detail="video not found")

    logger.info("Updated video %s", video_id)
    return _serialize(doc)


@app.delete("/videos/{video_id}", response_model=VideoSchema)
def delete_video(video_id: str) -> Dict[str, Any]:
    db = get_db()
    doc = db.videos.find_one_and_delete({"video_id": video_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="video not found")

    parts = list(
        db.video_parts.find({"video_id": video_id}, {"file_location": 1})
    )
    db.video_parts.delete_many({"video_id": video_id})

    file_locations = [doc.get("output_file_location")] + [
        part.get("file_location") for part in parts
    ]
    for file_location in file_locations:
        if not file_location:
            continue
        try:
            path = Path(file_location)
            if path.exists():
                path.unlink()
        except Exception as exc:
            logger.warning("Failed to delete file %s: %s", file_location, exc)

    logger.info("Deleted video %s", video_id)
    return _serialize(doc)


async def _enqueue_video_render(
    *,
    db: Any,
    video_id: str,
    require_failed: bool = False,
) -> Dict[str, Any]:
    _reels(db).require("render")
    video = db.videos.find_one({"video_id": video_id})
    if video is None:
        raise HTTPException(status_code=404, detail="video not found")

    current_status = str(video.get("status") or "").strip().lower()
    if current_status in {"pending", "queued", "processing"}:
        raise HTTPException(
            status_code=409,
            detail="video is already pending or processing",
        )
    if require_failed and current_status != "failed":
        raise HTTPException(
            status_code=409,
            detail="only failed videos can be retried",
        )

    resolved_transition_name = _resolve_transition_name_or_400(
        db,
        video.get("transition_name"),
        allow_default=True,
    )
    resolved_transition_duration = _resolve_transition_duration_or_400(
        video.get("transition_duration")
    )

    update_fields: Dict[str, Any] = {}
    if video.get("transition_name") != resolved_transition_name:
        update_fields["transition_name"] = resolved_transition_name
    if video.get("transition_duration") != resolved_transition_duration:
        update_fields["transition_duration"] = resolved_transition_duration
    if update_fields:
        db.videos.update_one(
            {"video_id": video_id},
            {
                "$set": {
                    **update_fields,
                    "modification_time": datetime.utcnow(),
                }
            },
        )

    parts = list(
        db.video_parts.find(
            {"video_id": video_id},
            {"start_time": 1, "end_time": 1, "part_number": 1},
        ).sort("part_number", 1)
    )
    _validate_transition_duration_against_parts(
        parts,
        resolved_transition_duration,
    )

    try:
        redis = await create_pool(RedisSettings.from_dsn(REDIS_URL))
    except Exception as exc:
        logger.error("Unable to connect to Redis: %s", exc)
        raise HTTPException(status_code=503, detail="redis unavailable") from exc

    try:
        await _require_worker_health(
            redis,
            VIDEO_QUEUE_NAME,
            "video",
        )
        job = await redis.enqueue_job(
            "process_video",
            video_id,
            _queue_name=VIDEO_QUEUE_NAME,
        )
    finally:
        await redis.close()

    if job is None:
        raise HTTPException(status_code=500, detail="enqueue failed")

    now = datetime.utcnow()
    updated = db.videos.find_one_and_update(
        {"video_id": video_id},
        {
            "$set": {
                "status": "pending",
                "job_id": job.job_id,
                "video_size": None,
                "output_file_location": None,
                "error_reason": None,
                "modification_time": now,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="video not found")

    logger.info("Enqueued video %s as job %s", video_id, job.job_id)
    return {
        "video": _serialize(updated),
        "job_id": job.job_id,
    }


@app.post("/videos/{video_id}/enqueue")
async def enqueue_video(video_id: str) -> JSONResponse:
    db = get_db()
    result = await _enqueue_video_render(db=db, video_id=video_id)
    payload = {
        "message": "video pending",
        "video_id": video_id,
        "job_id": result["job_id"],
        "status": "pending",
        "video": result["video"],
    }
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content=jsonable_encoder(payload),
    )


@app.post("/videos/{video_id}/retry")
async def retry_video(video_id: str) -> JSONResponse:
    db = get_db()
    result = await _enqueue_video_render(
        db=db,
        video_id=video_id,
        require_failed=True,
    )
    payload = {
        "message": "video retry pending",
        "video_id": video_id,
        "job_id": result["job_id"],
        "status": "pending",
        "video": result["video"],
    }
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content=jsonable_encoder(payload),
    )


@app.post("/enque_posts")
async def enqueue_posts() -> JSONResponse:
    try:
        redis = await create_pool(RedisSettings.from_dsn(REDIS_URL))
    except Exception as exc:
        logger.error("Unable to connect to Redis: %s", exc)
        raise HTTPException(status_code=503, detail="redis unavailable") from exc

    try:
        await _require_worker_health(
            redis,
            POST_QUEUE_NAME,
            "post",
        )
        job = await redis.enqueue_job(
            "process_posts",
            _queue_name=POST_QUEUE_NAME,
        )
    finally:
        await redis.close()

    if job is None:
        raise HTTPException(status_code=500, detail="enqueue failed")

    logger.info("Enqueued post worker as job %s", job.job_id)
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "message": "post worker queued",
            "job_id": job.job_id,
            "status": "queued",
        },
    )


@app.post("/voice-clones/enqueue", response_model=VoiceCloneEnqueueResponse)
async def enqueue_voice_clone(payload: VoiceCloneEnqueueRequest) -> JSONResponse:
    db = get_db()
    now = datetime.utcnow()
    voice_clone_job_id = uuid4().hex

    ref_audio_path = payload.ref_audio_path.strip()
    ref_text = payload.ref_text.strip()
    if not ref_audio_path:
        raise HTTPException(status_code=400, detail="ref_audio_path is required")
    if not ref_text:
        raise HTTPException(status_code=400, detail="ref_text is required")

    path = Path(ref_audio_path)
    if not path.exists():
        raise HTTPException(status_code=400, detail="ref_audio_path not found")
    if path.suffix.lower() != ".wav":
        raise HTTPException(status_code=400, detail="ref_audio_path must be a .wav file")

    doc = VoiceCloneJobModel(
        job_id=voice_clone_job_id,
        ref_audio_path=ref_audio_path,
        ref_text=ref_text,
        status="queued",
        progress=0.0,
        result_path=None,
        error_reason=None,
        created_at=now,
        started_at=None,
        completed_at=None,
        updated_at=now,
    ).to_bson()

    try:
        db[VOICE_CLONE_JOB_COLLECTION].insert_one(doc)
    except DuplicateKeyError as exc:
        logger.error("Duplicate job_id on voice clone insert: %s", exc)
        raise HTTPException(status_code=409, detail="job_id already exists") from exc

    try:
        redis = await create_pool(RedisSettings.from_dsn(REDIS_URL))
    except Exception as exc:
        db[VOICE_CLONE_JOB_COLLECTION].update_one(
            {"job_id": voice_clone_job_id},
            {
                "$set": {
                    "status": "failed",
                    "error_reason": "redis unavailable",
                    "updated_at": datetime.utcnow(),
                }
            },
        )
        logger.error("Unable to connect to Redis: %s", exc)
        raise HTTPException(status_code=503, detail="redis unavailable") from exc

    try:
        await _require_worker_health(
            redis,
            VOICE_CLONE_QUEUE_NAME,
            "voice clone",
        )
        job = await redis.enqueue_job(
            "process_voice_clone_job",
            voice_clone_job_id,
            _queue_name=VOICE_CLONE_QUEUE_NAME,
        )
    except HTTPException:
        db[VOICE_CLONE_JOB_COLLECTION].update_one(
            {"job_id": voice_clone_job_id},
            {
                "$set": {
                    "status": "failed",
                    "error_reason": "voice clone worker unavailable",
                    "updated_at": datetime.utcnow(),
                }
            },
        )
        raise
    except Exception as exc:
        db[VOICE_CLONE_JOB_COLLECTION].update_one(
            {"job_id": voice_clone_job_id},
            {
                "$set": {
                    "status": "failed",
                    "error_reason": "enqueue failed",
                    "updated_at": datetime.utcnow(),
                }
            },
        )
        logger.error("Failed to enqueue voice clone job: %s", exc)
        raise HTTPException(status_code=500, detail="enqueue failed") from exc
    finally:
        await redis.close()

    if job is None:
        db[VOICE_CLONE_JOB_COLLECTION].update_one(
            {"job_id": voice_clone_job_id},
            {
                "$set": {
                    "status": "failed",
                    "error_reason": "enqueue failed",
                    "updated_at": datetime.utcnow(),
                }
            },
        )
        raise HTTPException(status_code=500, detail="enqueue failed")

    logger.info(
        "Enqueued voice clone job %s as arq job %s",
        voice_clone_job_id,
        job.job_id,
    )
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "message": "voice clone job queued",
            "voice_clone_job_id": voice_clone_job_id,
            "status": "queued",
        },
    )


@app.get("/voice-clones")
def list_voice_clones(
    response: Response, page: int = 1, page_size: int = 10
) -> List[Dict[str, Any]]:
    if page < 1 or page_size < 1:
        raise HTTPException(
            status_code=400, detail="page and page_size must be >= 1"
        )

    db = get_db()
    total_count = db[VOICE_CLONE_JOB_COLLECTION].count_documents({})
    response.headers["X-Total-Count"] = str(total_count)
    skip = (page - 1) * page_size
    cursor = (
        db[VOICE_CLONE_JOB_COLLECTION]
        .find({}, {"_id": 0})
        .sort("updated_at", -1)
        .skip(skip)
        .limit(page_size)
    )
    return [dict(doc) for doc in cursor]


@app.get("/voice-clones/{voice_clone_job_id}")
def get_voice_clone(voice_clone_job_id: str) -> Dict[str, Any]:
    db = get_db()
    doc = db[VOICE_CLONE_JOB_COLLECTION].find_one(
        {"job_id": voice_clone_job_id},
        {"_id": 0},
    )
    if doc is None:
        raise HTTPException(status_code=404, detail="voice clone job not found")
    return dict(doc)


@app.get("/voice-clones/{voice_clone_job_id}/download")
def download_voice_clone(voice_clone_job_id: str) -> FileResponse:
    db = get_db()
    doc = db[VOICE_CLONE_JOB_COLLECTION].find_one(
        {"job_id": voice_clone_job_id},
        {"_id": 0},
    )
    if doc is None:
        raise HTTPException(status_code=404, detail="voice clone job not found")
    if doc.get("status") != "completed":
        raise HTTPException(status_code=409, detail="voice clone is not completed yet")

    result_path = str(doc.get("result_path") or "").strip()
    if not result_path:
        raise HTTPException(status_code=404, detail="output file not available")

    output_path = Path(result_path)
    if not output_path.exists():
        raise HTTPException(status_code=404, detail="output file not found")

    return FileResponse(
        path=output_path,
        media_type="audio/wav",
        filename=f"{voice_clone_job_id}.wav",
    )


@app.get("/custom-voices")
def list_custom_voices() -> List[Dict[str, Any]]:
    db = get_db()
    cursor = (
        db[CUSTOM_VOICES_COLLECTION]
        .find({}, {"_id": 0})
        .sort("updated_at", -1)
    )
    return [dict(doc) for doc in cursor]


@app.get("/custom-voices/status/{request_id}", response_model=CustomVoiceStatusResponse)
def get_custom_voice_status(request_id: str) -> Dict[str, Any]:
    normalized_request_id = request_id.strip()
    if not normalized_request_id:
        raise HTTPException(status_code=400, detail="request_id is required")

    db = get_db()
    voice_doc = db[CUSTOM_VOICES_COLLECTION].find_one(
        {"request_id": normalized_request_id},
        {"_id": 0, "request_id": 1},
    )
    if voice_doc is not None:
        return {
            "request_id": normalized_request_id,
            "status": "completed",
            "custom_voice_available": True,
            "error_code": None,
            "error_message": None,
        }

    prompt_doc = db[SOUND_DESIGN_PROMPT_COLLECTION].find_one(
        {"request_id": normalized_request_id},
        {"_id": 0, "status": 1, "error_code": 1, "error_message": 1},
        sort=[("updated_at", -1)],
    )
    if prompt_doc is None:
        return {
            "request_id": normalized_request_id,
            "status": "not_found",
            "custom_voice_available": False,
            "error_code": "REQUEST_NOT_FOUND",
            "error_message": "request_id not found",
        }

    prompt_status = str(prompt_doc.get("status") or "").strip().lower()
    if prompt_status == "failed":
        return {
            "request_id": normalized_request_id,
            "status": "failed",
            "custom_voice_available": False,
            "error_code": prompt_doc.get("error_code"),
            "error_message": prompt_doc.get("error_message"),
        }

    return {
        "request_id": normalized_request_id,
        "status": "in_progress",
        "custom_voice_available": False,
        "error_code": None,
        "error_message": None,
    }


@app.get("/custom-voices/{request_id}")
def get_custom_voice(request_id: str) -> Dict[str, Any]:
    normalized_request_id = request_id.strip()
    if not normalized_request_id:
        raise HTTPException(status_code=400, detail="request_id is required")

    db = get_db()
    voice_doc = db[CUSTOM_VOICES_COLLECTION].find_one(
        {"request_id": normalized_request_id},
        {"_id": 0},
    )
    if voice_doc is None:
        raise HTTPException(status_code=404, detail="custom voice not found")

    prompt_doc = db[SOUND_DESIGN_PROMPT_COLLECTION].find_one(
        {"request_id": normalized_request_id},
        {"_id": 0},
        sort=[("updated_at", -1)],
    )

    return {
        "custom_voice": dict(voice_doc),
        "sound_design_prompt": dict(prompt_doc) if prompt_doc is not None else None,
    }


@app.get("/custom-voices/{request_id}/audio")
def stream_custom_voice_audio(request_id: str) -> FileResponse:
    normalized_request_id = request_id.strip()
    if not normalized_request_id:
        raise HTTPException(status_code=400, detail="request_id is required")

    db = get_db()
    voice_doc = db[CUSTOM_VOICES_COLLECTION].find_one(
        {"request_id": normalized_request_id},
        {"_id": 0, "output_file_location": 1},
    )
    if voice_doc is None:
        raise HTTPException(status_code=404, detail="custom voice not found")

    output_file_location = str(voice_doc.get("output_file_location") or "").strip()
    if not output_file_location:
        raise HTTPException(status_code=404, detail="output file not available")

    output_path = Path(output_file_location)
    if not output_path.exists():
        raise HTTPException(status_code=404, detail="output file not found")

    media_type = "audio/mpeg" if output_path.suffix.lower() == ".mp3" else "audio/wav"
    return FileResponse(
        path=output_path,
        media_type=media_type,
        filename=output_path.name,
    )


@app.post("/video-parts", response_model=VideoPartSchema)
def create_video_part(payload: VideoPartCreate) -> Dict[str, Any]:
    db = get_db()
    now = datetime.utcnow()
    duration_seconds = _probe_duration_seconds(payload.file_location)
    _validate_times(payload.start_time, payload.end_time, duration_seconds)
    file_duration = _format_hms(duration_seconds)
    video_parts_id = payload.video_parts_id or uuid4().hex

    doc = {
        "video_parts_id": video_parts_id,
        "video_id": payload.video_id,
        "file_part_name": payload.file_part_name,
        "part_number": payload.part_number,
        "file_location": payload.file_location,
        "file_duration": file_duration,
        "start_time": payload.start_time,
        "end_time": payload.end_time,
        "video_size": file_duration,
        "total_duration": duration_seconds,
        "selected_duration": payload.selected_duration,
        "modification_time": now,
        "active": True if payload.active is None else payload.active,
        "creation_time": now,
    }

    db.video_parts.insert_one(doc)
    logger.info("Created video part %s", payload.video_parts_id)
    return _serialize(doc)


@app.get("/video-parts", response_model=List[VideoPartSchema])
def list_video_parts() -> List[Dict[str, Any]]:
    db = get_db()
    docs = [_serialize(doc) for doc in db.video_parts.find({})]
    return docs


@app.get("/video-parts/{video_parts_id}", response_model=VideoPartSchema)
def get_video_part(video_parts_id: int) -> Dict[str, Any]:
    db = get_db()
    doc = db.video_parts.find_one({"video_parts_id": video_parts_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="video part not found")
    return _serialize(doc)


@app.patch("/video-parts/{video_parts_id}", response_model=VideoPartSchema)
def update_video_part(
    video_parts_id: int, payload: VideoPartUpdate
) -> Dict[str, Any]:
    db = get_db()
    existing = db.video_parts.find_one({"video_parts_id": video_parts_id})
    if existing is None:
        raise HTTPException(status_code=404, detail="video part not found")
    update = payload.dict(exclude_unset=True)
    merged = {**existing, **update}
    duration_seconds = _probe_duration_seconds(merged.get("file_location", ""))
    _validate_times(merged.get("start_time", ""), merged.get("end_time", ""), duration_seconds)
    update["file_duration"] = _format_hms(duration_seconds)
    update["video_size"] = _format_hms(duration_seconds)
    update["total_duration"] = duration_seconds
    update["modification_time"] = datetime.utcnow()

    doc = db.video_parts.find_one_and_update(
        {"video_parts_id": video_parts_id},
        {"$set": update},
        return_document=ReturnDocument.AFTER,
    )

    logger.info("Updated video part %s", video_parts_id)
    return _serialize(doc)


@app.delete("/video-parts/{video_parts_id}", response_model=VideoPartSchema)
def delete_video_part(video_parts_id: int) -> Dict[str, Any]:
    db = get_db()
    doc = db.video_parts.find_one_and_delete({"video_parts_id": video_parts_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="video part not found")

    logger.info("Deleted video part %s", video_parts_id)
    return _serialize(doc)


@app.post("/call_api", response_model=CallApiResponse)
async def call_api(payload: CallApiRequest) -> JSONResponse:
    ai_type = payload.ai_type
    if ai_type not in AI_TYPE_PROMPT_MAP:
        allowed = ", ".join(AI_TYPES)
        raise HTTPException(
            status_code=400, detail=f"Invalid ai_type. Allowed: {allowed}"
        )

    required_fields = AI_TYPE_REQUIRED_FIELDS.get(ai_type, [])
    missing = [
        field
        for field in required_fields
        if field not in payload.input or str(payload.input[field]).strip() == ""
    ]
    if missing:
        missing_list = ", ".join(missing)
        raise HTTPException(
            status_code=400,
            detail=f"Missing required input fields for {ai_type}: {missing_list}",
        )

    try:
        redis = await create_pool(RedisSettings.from_dsn(REDIS_URL))
    except Exception as exc:
        logger.error("Unable to connect to Redis: %s", exc)
        raise HTTPException(status_code=503, detail="redis unavailable") from exc

    try:
        await _require_worker_health(
            redis,
            AI_QUEUE_NAME,
            "ai",
        )
        job = await redis.enqueue_job(
            "process_ai_task",
            ai_type,
            payload.input,
            _queue_name=AI_QUEUE_NAME,
        )
    finally:
        await redis.close()

    if job is None:
        raise HTTPException(status_code=500, detail="enqueue failed")

    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "message": "ai job queued",
            "ai_type": ai_type,
            "job_id": job.job_id,
            "status": "queued",
        },
    )


@app.post("/wizards", response_model=Step1WizardResponse)
def create_wizard(payload: Step1WizardCreate) -> Dict[str, Any]:
    db = get_db()
    research_period = _validate_wizard_dates_or_400(
        payload.start_date,
        payload.end_date,
    )
    language = payload.language or DEFAULT_WIZARD_LANGUAGE
    if language != DEFAULT_WIZARD_LANGUAGE:
        raise HTTPException(
            status_code=400,
            detail="Only English is supported for Step 1 at this time",
        )

    trend_limit = (
        payload.trend_limit
        if payload.trend_limit is not None
        else DEFAULT_TREND_LIMIT
    )
    if trend_limit < 1:
        raise HTTPException(
            status_code=400,
            detail=f"trend_limit must be greater than or equal to {MIN_TREND_COUNT}",
        )
    if trend_limit < MIN_TREND_COUNT:
        raise HTTPException(
            status_code=400,
            detail=f"trend_limit must be greater than or equal to {MIN_TREND_COUNT}",
        )

    model = Step1WizardModel(
        niche=payload.niche,
        research_period=research_period,
        language=language,
        platforms_analyzed=[DEFAULT_WIZARD_PLATFORM],
        trend_limit=trend_limit,
        status=WIZARD_STATUS_DRAFT,
        research_result_json=None,
        debug_raw_response=None,
        debug_validation_errors=None,
    )
    doc = model.to_bson()
    result = db[WIZARD_STEP_1_COLLECTION].insert_one(doc)
    doc["_id"] = result.inserted_id
    return _serialize_with_id(doc)


@app.post("/wizards/{wizard_id}/step-1", response_model=Step1WizardResponse)
def run_wizard_step_1(wizard_id: str) -> Dict[str, Any]:
    db = get_db()
    oid = _parse_object_id(wizard_id)
    now = _wizard_now_str()
    doc = db[WIZARD_STEP_1_COLLECTION].find_one_and_update(
        {"_id": oid},
        {
            "$set": {
                "status": WIZARD_STATUS_RUNNING,
                "updated_at": now,
                "completed_at": None,
                "failed_at": None,
                "research_result_json": None,
                "debug_raw_response": None,
                "debug_validation_errors": None,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if doc is None:
        raise HTTPException(status_code=404, detail="wizard not found")

    try:
        service = Step1IdeaService(model="gpt-4o")
        research_result = service.run(doc)
    except Step1ResearchValidationError as exc:
        failure_time = _wizard_now_str()
        db[WIZARD_STEP_1_COLLECTION].find_one_and_update(
            {"_id": oid},
            {
                "$set": {
                    "status": WIZARD_STATUS_FAILED,
                    "updated_at": failure_time,
                    "failed_at": failure_time,
                    "completed_at": None,
                    "research_result_json": None,
                    "debug_raw_response": exc.raw_response,
                    "debug_validation_errors": exc.errors,
                }
            },
        )
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Step 1 research validation failed",
                "errors": exc.errors,
            },
        ) from exc
    except Exception as exc:
        failure_time = _wizard_now_str()
        error_payload = [
            {
                "loc": ["service"],
                "msg": str(exc),
                "type": "runtime_error.step_1",
            }
        ]
        db[WIZARD_STEP_1_COLLECTION].find_one_and_update(
            {"_id": oid},
            {
                "$set": {
                    "status": WIZARD_STATUS_FAILED,
                    "updated_at": failure_time,
                    "failed_at": failure_time,
                    "completed_at": None,
                    "research_result_json": None,
                    "debug_raw_response": None,
                    "debug_validation_errors": error_payload,
                }
            },
        )
        raise HTTPException(
            status_code=500,
            detail="Step 1 research generation failed",
        ) from exc

    completed_time = _wizard_now_str()
    saved = db[WIZARD_STEP_1_COLLECTION].find_one_and_update(
        {"_id": oid},
        {
            "$set": {
                "status": WIZARD_STATUS_COMPLETED,
                "updated_at": completed_time,
                "completed_at": completed_time,
                "failed_at": None,
                "research_result_json": research_result,
                "debug_raw_response": None,
                "debug_validation_errors": None,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if saved is None:
        raise HTTPException(status_code=404, detail="wizard not found")
    return _serialize_with_id(saved)


@app.get("/wizards/{wizard_id}", response_model=Step1WizardResponse)
def get_wizard(wizard_id: str) -> Dict[str, Any]:
    db = get_db()
    oid = _parse_object_id(wizard_id)
    doc = db[WIZARD_STEP_1_COLLECTION].find_one({"_id": oid})
    if doc is None:
        raise HTTPException(status_code=404, detail="wizard not found")
    return _serialize_with_id(doc)


@app.post("/wizards/{wizard_id}/step-2", response_model=Step2WizardResponse)
def run_wizard_step_2(
    wizard_id: str,
    payload: Step2WizardCreate,
) -> Dict[str, Any]:
    db = get_db()
    oid = _parse_object_id(wizard_id)
    wizard_doc = db[WIZARD_STEP_1_COLLECTION].find_one({"_id": oid})
    if wizard_doc is None:
        raise HTTPException(status_code=404, detail="wizard not found")
    if (
        wizard_doc.get("status") != WIZARD_STATUS_COMPLETED
        or not wizard_doc.get("research_result_json")
    ):
        raise HTTPException(
            status_code=400,
            detail="Step 1 must be completed before Step 2 can run",
        )

    trend_names = [
        item.get("trend_name", "")
        for item in wizard_doc.get("research_result_json", {}).get("trends", [])
        if isinstance(item, dict)
    ]
    if payload.trend_name not in trend_names:
        raise HTTPException(
            status_code=400,
            detail="trend_name must match a trend from Step 1 research",
        )

    maximum_results = _validate_step_2_max_results_or_400(payload.maximum_results)
    now = _wizard_now_str()
    step_2_doc = db[STEP_2_COLLECTION].find_one_and_update(
        {"wizard_id": wizard_id},
        {
            "$set": {
                "wizard_id": wizard_id,
                "niche": wizard_doc.get("niche", ""),
                "trend_name": payload.trend_name,
                "video_title": payload.video_title,
                "video_concept": payload.video_concept,
                "maximum_results": maximum_results,
                "status": STEP_2_STATUS_PROCESSING,
                "research_result_json": None,
                "debug_raw_response": None,
                "debug_validation_errors": None,
                "updated_at": now,
                "completed_at": None,
                "failed_at": None,
            },
            "$setOnInsert": {
                "created_at": now,
            },
        },
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    if step_2_doc is None:
        raise HTTPException(status_code=500, detail="Step 2 record could not be created")

    try:
        service = Step2VideoSearchService(model="gpt-4o")
        research_result = service.run(wizard_doc, step_2_doc)
    except Step2VideoSearchValidationError as exc:
        failure_time = _wizard_now_str()
        db[STEP_2_COLLECTION].find_one_and_update(
            {"wizard_id": wizard_id},
            {
                "$set": {
                    "status": STEP_2_STATUS_FAILED,
                    "updated_at": failure_time,
                    "failed_at": failure_time,
                    "completed_at": None,
                    "research_result_json": None,
                    "debug_raw_response": exc.raw_response,
                    "debug_validation_errors": exc.errors,
                }
            },
        )
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Step 2 video search validation failed",
                "errors": exc.errors,
            },
        ) from exc
    except Exception as exc:
        failure_time = _wizard_now_str()
        error_payload = [
            {
                "loc": ["service"],
                "msg": str(exc),
                "type": "runtime_error.step_2",
            }
        ]
        db[STEP_2_COLLECTION].find_one_and_update(
            {"wizard_id": wizard_id},
            {
                "$set": {
                    "status": STEP_2_STATUS_FAILED,
                    "updated_at": failure_time,
                    "failed_at": failure_time,
                    "completed_at": None,
                    "research_result_json": None,
                    "debug_raw_response": None,
                    "debug_validation_errors": error_payload,
                }
            },
        )
        raise HTTPException(
            status_code=500,
            detail="Step 2 video search generation failed",
        ) from exc

    warnings = research_result.get("warnings", [])
    has_unverified_license = any(
        not item.get("license", {}).get("license_verified", False)
        for item in research_result.get("videos", [])
        if isinstance(item, dict)
    )
    completed_status = (
        STEP_2_STATUS_COMPLETED_WITH_WARNINGS
        if warnings or has_unverified_license
        else STEP_2_STATUS_COMPLETED
    )

    completed_time = _wizard_now_str()
    saved = db[STEP_2_COLLECTION].find_one_and_update(
        {"wizard_id": wizard_id},
        {
            "$set": {
                "status": completed_status,
                "updated_at": completed_time,
                "completed_at": completed_time,
                "failed_at": None,
                "research_result_json": research_result,
                "debug_raw_response": None,
                "debug_validation_errors": None,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if saved is None:
        raise HTTPException(status_code=404, detail="step 2 record not found")
    return _serialize_with_id(saved)


@app.get("/wizards/{wizard_id}/step-2", response_model=Step2WizardResponse)
def get_wizard_step_2(wizard_id: str) -> Dict[str, Any]:
    db = get_db()
    _parse_object_id(wizard_id)
    doc = db[STEP_2_COLLECTION].find_one({"wizard_id": wizard_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="step 2 record not found")
    return _serialize_with_id(doc)


@app.post("/wizards/{wizard_id}/step-3", response_model=AudioSearchWizardResponse)
def run_wizard_audio_search(
    wizard_id: str,
    payload: AudioSearchWizardCreate,
) -> Dict[str, Any]:
    db = get_db()
    oid = _parse_object_id(wizard_id)
    wizard_doc = db[WIZARD_STEP_1_COLLECTION].find_one({"_id": oid})
    if wizard_doc is None:
        raise HTTPException(status_code=404, detail="wizard not found")
    if (
        wizard_doc.get("status") != WIZARD_STATUS_COMPLETED
        or not wizard_doc.get("research_result_json")
    ):
        raise HTTPException(
            status_code=400,
            detail="Step 1 must be completed before Step 3 audio search can run",
        )

    if payload.niche != wizard_doc.get("niche", ""):
        raise HTTPException(
            status_code=400,
            detail="niche must match the current wizard",
        )

    normalized_period = _validate_wizard_dates_or_400(
        payload.start_date,
        payload.end_date,
    )
    if normalized_period != wizard_doc.get("research_period", {}):
        raise HTTPException(
            status_code=400,
            detail="start_date and end_date must match the current wizard research period",
        )

    maximum_results = _validate_audio_search_max_results_or_400(payload.limit)
    now = _wizard_now_str()
    db[AUDIO_SEARCH_COLLECTION].delete_many({"wizard_id": wizard_id})

    audio_model = AudioSearchWizardModel(
        wizard_id=wizard_id,
        niche=payload.niche,
        research_period=normalized_period,
        maximum_results=maximum_results,
        status=AUDIO_SEARCH_STATUS_PROCESSING,
        created_at=now,
        updated_at=now,
    )
    insert_result = db[AUDIO_SEARCH_COLLECTION].insert_one(audio_model.to_bson())
    audio_doc = db[AUDIO_SEARCH_COLLECTION].find_one({"_id": insert_result.inserted_id})
    if audio_doc is None:
        raise HTTPException(
            status_code=500,
            detail="Audio search record could not be created",
        )

    try:
        service = Step3AudioSearchService(model="gpt-4o")
        research_result = service.run(wizard_doc, audio_doc)
    except Step3AudioSearchValidationError as exc:
        logger.error(
            "Step 3 audio search validation failed for wizard_id=%s: %s | errors=%s | raw_response=%s",
            wizard_id,
            str(exc),
            exc.errors,
            exc.raw_response,
        )
        failure_time = _wizard_now_str()
        db[AUDIO_SEARCH_COLLECTION].find_one_and_update(
            {"wizard_id": wizard_id},
            {
                "$set": {
                    "status": AUDIO_SEARCH_STATUS_FAILED,
                    "updated_at": failure_time,
                    "failed_at": failure_time,
                    "completed_at": None,
                    "research_result_json": None,
                    "debug_raw_response": exc.raw_response,
                    "debug_validation_errors": exc.errors,
                }
            },
        )
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Audio search validation failed",
                "errors": exc.errors,
            },
        ) from exc
    except Exception as exc:
        logger.exception(
            "Step 3 audio search generation failed for wizard_id=%s",
            wizard_id,
        )
        failure_time = _wizard_now_str()
        error_payload = [
            {
                "loc": ["service"],
                "msg": str(exc),
                "type": "runtime_error.audio_search",
            }
        ]
        db[AUDIO_SEARCH_COLLECTION].find_one_and_update(
            {"wizard_id": wizard_id},
            {
                "$set": {
                    "status": AUDIO_SEARCH_STATUS_FAILED,
                    "updated_at": failure_time,
                    "failed_at": failure_time,
                    "completed_at": None,
                    "research_result_json": None,
                    "debug_raw_response": None,
                    "debug_validation_errors": error_payload,
                }
            },
        )
        raise HTTPException(
            status_code=500,
            detail="Audio search generation failed",
        ) from exc

    completed_time = _wizard_now_str()
    saved = db[AUDIO_SEARCH_COLLECTION].find_one_and_update(
        {"wizard_id": wizard_id},
        {
            "$set": {
                "status": AUDIO_SEARCH_STATUS_COMPLETED,
                "updated_at": completed_time,
                "completed_at": completed_time,
                "failed_at": None,
                "research_result_json": research_result,
                "debug_raw_response": None,
                "debug_validation_errors": None,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if saved is None:
        raise HTTPException(status_code=404, detail="audio search record not found")
    return _serialize_with_id(saved)


@app.get("/wizards/{wizard_id}/step-3", response_model=AudioSearchWizardResponse)
def get_wizard_audio_search(wizard_id: str) -> Dict[str, Any]:
    db = get_db()
    _parse_object_id(wizard_id)
    doc = db[AUDIO_SEARCH_COLLECTION].find_one({"wizard_id": wizard_id})
    if doc is None:
        raise HTTPException(status_code=404, detail="audio search record not found")
    return _normalize_audio_search_doc_for_response(db, doc)


@app.post("/monthly-figures", response_model=RawPostsDataResponse)
def create_monthly_figures(payload: RawPostsDataCreate) -> Dict[str, Any]:
    db = get_db()
    model = RawPostsDataModel(
        code=payload.code,
        name=payload.name,
        country=payload.country,
        dob=payload.dob,
        excellence_field=payload.excellence_field,
        challenges_faced=payload.challenges_faced,
        quote_created=payload.quote_created if payload.quote_created is not None else False,
        posted=payload.posted if payload.posted is not None else False,
        quote_created_on=payload.quote_created_on,
        posted_on=payload.posted_on,
    )
    doc = model.to_bson()

    try:
        result = db[RAW_POSTS_COLLECTION].insert_one(doc)
    except DuplicateKeyError as exc:
        logger.error("Duplicate code on raw_posts_data insert: %s", exc)
        raise HTTPException(status_code=409, detail="code already exists") from exc

    doc["_id"] = result.inserted_id
    return _serialize_raw_post(doc)


@app.get("/monthly-figures", response_model=List[RawPostsDataResponse])
def list_monthly_figures(
    response: Response, page: int = 1, page_size: int = 20
) -> List[Dict[str, Any]]:
    if page < 1 or page_size < 1:
        raise HTTPException(
            status_code=400, detail="page and page_size must be >= 1"
        )

    db = get_db()
    total_count = db[RAW_POSTS_COLLECTION].count_documents({})
    response.headers["X-Total-Count"] = str(total_count)
    skip = (page - 1) * page_size
    cursor = db[RAW_POSTS_COLLECTION].find({}).skip(skip).limit(page_size)
    return [_serialize_raw_post(doc) for doc in cursor]


@app.get("/raw_posts", response_model=List[RawPostsDataResponse])
def list_raw_posts(
    response: Response,
    page: int = 1,
    page_size: int = 20,
    quote_created: Optional[bool] = None,
    posted: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    if page < 1 or page_size < 1:
        raise HTTPException(
            status_code=400, detail="page and page_size must be >= 1"
        )

    db = get_db()
    skip = (page - 1) * page_size
    query: Dict[str, Any] = {}
    if quote_created is not None:
        query["quote_created"] = quote_created
    if posted is not None:
        query["posted"] = posted

    total_count = db[RAW_POSTS_COLLECTION].count_documents(query)
    response.headers["X-Total-Count"] = str(total_count)
    cursor = db[RAW_POSTS_COLLECTION].find(query).skip(skip).limit(page_size)
    return [_serialize_raw_post(doc) for doc in cursor]


@app.get("/monthly-figures/{item_id}", response_model=RawPostsDataResponse)
def get_monthly_figure(item_id: str) -> Dict[str, Any]:
    db = get_db()
    oid = _parse_object_id(item_id)
    doc = db[RAW_POSTS_COLLECTION].find_one({"_id": oid})
    if doc is None:
        raise HTTPException(status_code=404, detail="monthly figure not found")
    return _serialize_raw_post(doc)


@app.get("/raw_posts/{code}", response_model=RawPostsDataResponse)
def get_raw_post(code: str) -> Dict[str, Any]:
    db = get_db()
    doc = db[RAW_POSTS_COLLECTION].find_one({"code": code})
    if doc is None:
        try:
            oid = _parse_object_id(code)
        except HTTPException as exc:
            raise HTTPException(
                status_code=404, detail="raw post not found"
            ) from exc
        doc = db[RAW_POSTS_COLLECTION].find_one({"_id": oid})
        if doc is None:
            raise HTTPException(status_code=404, detail="raw post not found")
    return _serialize_raw_post(doc)


@app.patch("/monthly-figures/{item_id}", response_model=RawPostsDataResponse)
def update_monthly_figure(
    item_id: str, payload: RawPostsDataUpdate
) -> Dict[str, Any]:
    db = get_db()
    oid = _parse_object_id(item_id)
    update = payload.dict(exclude_unset=True)
    if "updated_on" not in update:
        update["updated_on"] = _now_str()

    doc = db[RAW_POSTS_COLLECTION].find_one_and_update(
        {"_id": oid},
        {"$set": update},
        return_document=ReturnDocument.AFTER,
    )

    if doc is None:
        raise HTTPException(status_code=404, detail="monthly figure not found")

    return _serialize_raw_post(doc)


@app.delete("/monthly-figures/{item_id}", response_model=RawPostsDataResponse)
def delete_monthly_figure(item_id: str) -> Dict[str, Any]:
    db = get_db()
    oid = _parse_object_id(item_id)
    doc = db[RAW_POSTS_COLLECTION].find_one_and_delete({"_id": oid})
    if doc is None:
        raise HTTPException(status_code=404, detail="monthly figure not found")
    return _serialize_raw_post(doc)


def _get_codes_for_posted(db: Any, posted: bool) -> List[str]:
    cursor = db[RAW_POSTS_COLLECTION].find(
        {"posted": posted},
        {"code": 1},
    )
    return [doc["code"] for doc in cursor if doc.get("code")]


@app.get("/person-bio")
def list_person_bio(
    page: int = 1,
    page_size: int = 20,
    posted: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    if page < 1 or page_size < 1:
        raise HTTPException(
            status_code=400, detail="page and page_size must be >= 1"
        )

    db = get_db()
    skip = (page - 1) * page_size
    query: Dict[str, Any] = {}
    if posted is not None:
        codes = _get_codes_for_posted(db, posted)
        if not codes:
            return []
        query = {"code": {"$in": codes}}

    cursor = (
        db[PERSON_BIO_COLLECTION]
        .find(query)
        .sort("code", 1)
        .skip(skip)
        .limit(page_size)
    )
    return [_serialize_with_id(doc) for doc in cursor]


@app.get("/person-bio/{code}")
def get_person_bio(code: str) -> Dict[str, Any]:
    db = get_db()
    doc = db[PERSON_BIO_COLLECTION].find_one({"code": code})
    if doc is None:
        raise HTTPException(status_code=404, detail="person bio not found")
    return _serialize_with_id(doc)


@app.delete("/person-bio/{code}")
def delete_person_bio(code: str) -> Dict[str, Any]:
    db = get_db()
    doc = db[PERSON_BIO_COLLECTION].find_one_and_delete({"code": code})
    if doc is None:
        raise HTTPException(status_code=404, detail="person bio not found")
    return _serialize_with_id(doc)


@app.get("/quotes")
def list_quotes(
    page: int = 1,
    page_size: int = 20,
    posted: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    if page < 1 or page_size < 1:
        raise HTTPException(
            status_code=400, detail="page and page_size must be >= 1"
        )

    db = get_db()
    skip = (page - 1) * page_size
    query: Dict[str, Any] = {}
    if posted is not None:
        codes = _get_codes_for_posted(db, posted)
        if not codes:
            return []
        query = {"code": {"$in": codes}}

    cursor = (
        db[QUOTES_COLLECTION]
        .find(query)
        .sort("code", 1)
        .skip(skip)
        .limit(page_size)
    )
    return [_serialize_with_id(doc) for doc in cursor]


@app.get("/quotes/{code}")
def get_quotes(code: str) -> Dict[str, Any]:
    db = get_db()
    doc = db[QUOTES_COLLECTION].find_one({"code": code})
    if doc is None:
        raise HTTPException(status_code=404, detail="quotes not found")
    return _serialize_with_id(doc)


@app.delete("/quotes/{code}")
def delete_quotes(code: str) -> Dict[str, Any]:
    db = get_db()
    doc = db[QUOTES_COLLECTION].find_one_and_delete({"code": code})
    if doc is None:
        raise HTTPException(status_code=404, detail="quotes not found")
    return _serialize_with_id(doc)

@app.post('/wizard/generate', status_code=202)
async def generate_wizard_video(payload: WizardGenerate, idempotency_key: str = Header(..., alias='Idempotency-Key')) -> Dict[str, Any]:
    _reels().require("render")
    if payload.noise_reduction:
        _reels().require("noise_reduction")
    import hashlib
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,100}', idempotency_key):
        raise HTTPException(status_code=400, detail='Invalid idempotency key')
    db = get_db()
    snapshot = payload.model_dump() if hasattr(payload, 'model_dump') else payload.dict()
    fingerprint = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    existing = db.videos.find_one({'wizard_idempotency_key': idempotency_key, 'principal_id': INSTALLATION_PRINCIPAL.principal_id})
    if existing:
        if existing.get('wizard_fingerprint') != fingerprint:
            raise HTTPException(status_code=409, detail='Idempotency key already used for another configuration')
        return {'job_id': existing['video_id'], 'status': existing['status'], 'videos_url': f"/videos?job={existing['video_id']}"}
    asset, path = _get_wizard_asset(payload.asset_id)
    from backend.objects.audio_denoise.service import probe
    try:
        info = probe(path)
        streams = info.get('streams') or []
        duration = float((info.get('format') or {}).get('duration') or 0)
        if duration <= 0 or not any(item.get('codec_type') == 'video' for item in streams):
            raise ValueError('Source has no usable video stream')
        if payload.noise_reduction:
            from backend.objects.audio_denoise.service import validate_media
            try:
                validate_media(info)
            except ValueError as exc:
                raise ValueError(f'Noise reduction cannot use this video: {exc}') from exc
        for key in ('hookTitle', 'hookDescription', 'watermark'):
            item = snapshot[key]
            if not (0 <= item['start'] < item['end'] <= duration):
                raise ValueError(f'{key} timing must be within the video duration')
        if not snapshot['hookTitle']['text'].strip():
            raise ValueError('Hook text is required')
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    video_id = uuid4().hex
    now = datetime.utcnow()
    doc = {'video_id': video_id, 'principal_id': INSTALLATION_PRINCIPAL.principal_id, 'video_title': snapshot['hookTitle']['text'][:120], 'creation_time': now, 'modification_time': now, 'status': 'queued', 'stage': 'queued', 'wizard_job': True, 'wizard_config': snapshot, 'wizard_idempotency_key': idempotency_key, 'wizard_fingerprint': fingerprint, 'attempt_count': 0, 'output_file_location': None, 'error_reason': None}
    try:
        db.videos.insert_one(doc)
    except DuplicateKeyError:
        existing = db.videos.find_one({'wizard_idempotency_key': idempotency_key, 'principal_id': INSTALLATION_PRINCIPAL.principal_id})

        if existing and existing.get('wizard_fingerprint') == fingerprint:
            return {'job_id': existing['video_id'], 'status': existing['status'], 'videos_url': f"/videos?job={existing['video_id']}"}
        raise HTTPException(status_code=409, detail='Idempotency key conflict')
    try:
        redis = await create_pool(RedisSettings.from_dsn(REDIS_URL))
        try:
            await _require_worker_health(redis, VIDEO_QUEUE_NAME, 'video')
            job = await redis.enqueue_job('process_wizard_video', video_id, _queue_name=VIDEO_QUEUE_NAME)
            if job is None:
                raise RuntimeError('Queue rejected job')
        finally:
            await redis.close()
    except Exception as exc:
        db.videos.update_one({'video_id': video_id}, {'$set': {'status': 'failed', 'stage': 'enqueue_failed', 'error_reason': 'Queue unavailable. Please retry.', 'modification_time': datetime.utcnow()}})
        raise HTTPException(status_code=503, detail='Video queue unavailable') from exc
    return {'job_id': video_id, 'status': 'queued', 'videos_url': f'/videos?job={video_id}'}


@app.post('/wizard/jobs/{video_id}/retry', status_code=202)
async def retry_wizard_video(video_id: str) -> Dict[str, Any]:
    _reels().require("render")
    db = get_db()
    doc = db.videos.find_one_and_update({'video_id': video_id, 'wizard_job': True, 'status': 'failed'}, {'$set': {'status': 'queued', 'stage': 'queued', 'error_reason': None, 'modification_time': datetime.utcnow()}})
    if not doc:
        raise HTTPException(status_code=409, detail='Wizard job is not failed')
    try:
        redis = await create_pool(RedisSettings.from_dsn(REDIS_URL))
        try:
            job = await redis.enqueue_job('process_wizard_video', video_id, _queue_name=VIDEO_QUEUE_NAME)
            if job is None:
                raise RuntimeError('Queue rejected job')
        finally:
            await redis.close()
    except Exception as exc:
        db.videos.update_one({'video_id': video_id}, {'$set': {'status': 'failed', 'stage': 'enqueue_failed', 'error_reason': 'Queue unavailable. Please retry.'}})
        raise HTTPException(status_code=503, detail='Video queue unavailable') from exc
    return {'job_id': video_id, 'status': 'queued'}


@app.get('/videos/{video_id}/view')
def view_video(video_id: str) -> FileResponse:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "output is unavailable")
    db = get_db()
    doc = db.videos.find_one({'video_id': video_id})
    if not doc:
        raise HTTPException(status_code=404, detail='video not found')
    if doc.get('status') != 'completed':
        raise HTTPException(status_code=409, detail='video is not completed yet')
    path = _resolve_existing_media_path(str(doc.get('output_file_location') or ''))
    if not path.is_file():
        raise HTTPException(status_code=404, detail='output file not found')
    return FileResponse(path, media_type='video/mp4', headers={'Content-Disposition': 'inline'})


@app.get("/outputs/{filename}")
def legacy_output(filename: str) -> FileResponse:
    if DEMO_SITE:
        raise ReelError("UNSUPPORTED_CAPABILITY", "output is unavailable")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.mp4", filename):
        raise HTTPException(status_code=404, detail="output not found")
    root = Path(os.getenv("OUTPUT_FILES_LOCATION", "./outputs")).resolve()
    path = (root / filename).resolve()
    if path.parent != root or not path.is_file():
        raise HTTPException(status_code=404, detail="output not found")
    return FileResponse(path, media_type="video/mp4")
