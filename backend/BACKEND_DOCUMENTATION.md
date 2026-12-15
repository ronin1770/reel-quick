# Backend Documentation (PDF-Ready)

This document summarizes the backend implementation for the Instagram Reel creation project. It is written to be PDF-friendly (clear headings, short sections, and compact lists).

## Backend technology

- **Python 3.10+**: primary backend language and video-processing logic.
- **FastAPI**: REST API framework in `backend/main.py`.
- **Uvicorn**: ASGI server used to run FastAPI.
- **MongoDB (pymongo)**: persistence for videos and video parts.
- **Redis + ARQ**: background job queue for video processing.
- **FFmpeg / FFprobe**: system binaries for media inspection and concatenation.
- **MoviePy**: Python-level video trimming and processing in `backend/objects/video_automation.py`.

## Why we selected this technology (rationale)

- **Python** enables fast iteration and strong ecosystem support for media tooling.
- **FastAPI** provides validation (Pydantic), async-friendly endpoints, and built-in OpenAPI docs.
- **MongoDB** offers a flexible document model for video and video-part metadata.
- **Redis + ARQ** keep long-running processing off the web request thread.
- **FFmpeg/FFprobe** are the most reliable, widely supported CLI tools for media inspection and muxing.
- **MoviePy** offers a Python-native API for clip trimming and effects while still using FFmpeg under the hood.

## Key prerequisites (system + services)

- **Python 3.10+**
- **FFmpeg** (must include `ffprobe` and support `libx264`)
- **MongoDB** server running (default `mongodb://localhost:27017`)
- **Redis** server running (default `redis://localhost:6379/0`)
- Sufficient disk space for uploads, temp segments, and output files.
- Environment variables (see below) set in `.env`.

### Required/expected environment variables

- `MONGODB_URI` – MongoDB connection string.
- `REDIS_URL` – Redis connection string.
- `LOG_LOCATION` – log file path for the backend logger.
- `LOG_API_KEY` – secret required by `/api/logs` and `/api/logs/stream` through the `X-Log-API-Key` header.
- `UPLOAD_FILES_LOCATION` – filesystem path where uploads are stored (used by `/uploads`).
- `OUTPUT_FILES_LOCATION` – filesystem path for final output files.
- `INPUT_FILES_LOCATION` – base input directory used by `VideoAutomation`.

Note: `sample.env` currently uses `VIDEO_LOCATION`, but the code expects `INPUT_FILES_LOCATION` in `config.py`. Align these values to avoid missing input paths.

## Key PyPI libraries

- `fastapi` – API framework.
- `uvicorn` – ASGI server.
- `pymongo` – MongoDB driver.
- `arq` – Redis-based background job queue.
- `python-dotenv` – `.env` loading.
- `python-multipart` – upload handling for `/uploads`.
- `moviepy` – video trimming, effects, and export.
- `pydantic` – request/response models (installed via FastAPI).
- `typing-extensions` – used for `Annotated` in models (transitive dependency, but imported directly).

## Requirements.txt status

`requirements.txt` includes the core dependencies:
`pymongo`, `fastapi`, `python-multipart`, `uvicorn`, `python-dotenv`, `arq`, `moviepy`.

Additional libraries are used indirectly or imported directly:
- `pydantic` (FastAPI dependency)
- `typing-extensions` (imported in `video_part_model.py`)
- `redis` (Redis Streams transport for structured application logs)

If you want explicit, stable installs, consider adding `pydantic` and `typing-extensions` to `requirements.txt`.

## API calls not listed in the root README

The root `README.md` already documents CRUD for `/videos` and `/video-parts` plus `/videos/{id}/enqueue`. The backend also exposes:

- `POST /uploads`
  - Accepts multipart form file upload (`file` field).
  - Rejects non-video `Content-Type`.
  - Returns `file_name`, `stored_name`, and absolute `file_location`.

FastAPI also provides automatic documentation endpoints:
- `GET /docs` (Swagger UI)
- `GET /redoc` (ReDoc)
- `GET /openapi.json` (OpenAPI schema)

## PDF generation (optional)

If you want to export this file to PDF, you can use `pandoc` locally:

```bash
pandoc backend/BACKEND_DOCUMENTATION.md -o backend/BACKEND_DOCUMENTATION.pdf
```

## Uploaded-video audio denoising

`POST /videos/audio/denoise` accepts `{"input_file_path":"<exact absolute file_location from /uploads>","noise_reduction":"standard"}` and returns HTTP 202 with a `job_id`. Poll `GET /videos/audio/denoise/{job_id}`; once completed, retrieve `GET /videos/audio/denoise/{job_id}/download`. This is independent of the wizard. The output is a separate MP4 with copied compatible video and AAC audio from the first usable audio track. Other audio tracks are omitted. Supported presets are `light`, `standard`, `strong` for FFmpeg and noisereduce; RNNoise and DeepFilterNet accept `standard` only.

`sample.env` documents `AUDIO_DENOISE_ENABLED`, `AUDIO_DENOISE_ENGINE`, `AUDIO_DENOISE_CPU_THREADS`, `AUDIO_DENOISE_MAX_CONCURRENT_JOBS`, and `AUDIO_DENOISE_TIMEOUT_SECONDS`. The default is FFmpeg. The Docker core image includes only FFmpeg support. Optional dependency lists are `docker/requirements.denoise.{noisereduce,rnnoise,deepfilternet}.txt`; install one in a derived image or environment, then set the matching engine. The service never falls back to a different engine. RNNoise uses the model included by its binding. DeepFilterNet requires a preprovisioned model directory, `AUDIO_DENOISE_MODEL_DIR`, and the SHA-256 of its checkpoint file in `AUDIO_DENOISE_MODEL_SHA256`. Provision it before worker startup; runtime inference does not download model files. DeepFilterNet3 weights in the upstream repository are dual-licensed MIT or Apache-2.0. RNNoise binding weights have unresolved redistribution terms; do not distribute a derived image containing them until resolved.

The default deployment runs one denoise worker replica. `AUDIO_DENOISE_MAX_CONCURRENT_JOBS` limits each worker replica, not the whole cluster. Keep it at one for neural model state reuse. Native thread use is limited where supported. A single job's temporary files are isolated under the output directory and the final MP4 is moved into place atomically. The operation accepts mono and stereo audio; neural engines use 48 kHz PCM. DeepFilterNet processes 20-second windows to bound memory; review boundaries for audible artifacts. FFmpeg's `afftdn` targets steady noise and can affect clean speech; review a sample before using strong reduction.

### Verification status

All four engines processed CPU audio in isolated test environments. See `docs/audio_denoise/benchmark-2026-12-14.md` for the 60-second and five-minute measurements, model checksum, quality metrics, and remaining deployment gates.

### DeepFilterNet3 offline model provisioning

For the verified release, obtain upstream `models/DeepFilterNet3.zip` from Git commit `7b14b895fe7fc42cab72b4a4c1e49c982bd6404b` during deployment preparation. Verify ZIP SHA-256 `49c52edc8947ae1f9bf50d81530beaf3a2c3245aeaf34b6f31ff535cd22284d2`, extract it outside the application source tree, then set `AUDIO_DENOISE_MODEL_DIR` to its `DeepFilterNet3` directory and `AUDIO_DENOISE_MODEL_SHA256=23b92884f63ccf54bb026014604625ab231657b6480df65db4095c4c171e6003` for `checkpoints/model_120.ckpt.best`. The service verifies the checkpoint checksum before loading it. The upstream project states repository model weights are dual-licensed under MIT or Apache-2.0; retain the chosen license notice when distributing them. The verified Python stack is DeepFilterNet 0.5.6 with torch and torchaudio 2.2.2+cpu. Do not use torchaudio 2.10 with that DeepFilterNet release.

The systemd unit files in `systemd_scripts/` use `rq_env`, the CPU-only environment tested with Torch and torchaudio 2.2.2+cpu. The root `requirements.txt` pins that PyTorch stack and the shared DeepFilterNet packages (`deepfilternet`, `deepfilterlib`, `numpy`, `soundfile`). DeepFilterNet 0.5.6 imports an old torchaudio type location, so the DeepFilterNet engine provides a narrow import adapter for newer torchaudio releases. `docker/deepfilternet-verified-requirements.txt` records the separate CPU-only benchmark environment and shares the core DeepFilterNet and PyTorch pins with the root requirements.

### Manual test with systemd and the HTTP API

Run these commands from the repository root. The service files under `systemd_scripts/` point to `rq_env`. Set `AUDIO_DENOISE_ENGINE=ffmpeg` in `.env` for the FFmpeg test. For DeepFilterNet3, set these three `.env` values instead:

```dotenv
AUDIO_DENOISE_ENGINE=deepfilternet
AUDIO_DENOISE_MODEL_DIR=/home/ronin1770/reel-quick-models/DeepFilterNet3
AUDIO_DENOISE_MODEL_SHA256=23b92884f63ccf54bb026014604625ab231657b6480df65db4095c4c171e6003
```

After changing `.env`, restart both the API and worker. On first installation, copy the unit files and reload systemd:

```bash
cd /usr/local/development/reel-quick
sudo install -m 0644 systemd_scripts/reel-quick-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart reel-quick-backend reel-quick-audio-denoise-worker
systemctl status reel-quick-backend reel-quick-audio-denoise-worker --no-pager
```

Upload a local test video, enqueue the job, and keep the returned identifiers in the same shell:

```bash
INPUT_VIDEO=/tmp/test-1.mp4
UPLOAD_JSON=$(curl -fsS -F "file=@${INPUT_VIDEO};type=video/mp4" http://localhost:8000/uploads)
FILE_LOCATION=$(printf '%s' "$UPLOAD_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["file_location"])')
JOB_JSON=$(curl -fsS -X POST http://localhost:8000/videos/audio/denoise \
  -H 'Content-Type: application/json' \
  -d "{\"input_file_path\":\"$FILE_LOCATION\",\"noise_reduction\":\"standard\"}")
JOB_ID=$(printf '%s' "$JOB_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')
printf 'Upload: %s\nJob: %s\n' "$FILE_LOCATION" "$JOB_ID"
```

Poll until completion or failure, then download and inspect the result:

```bash
while :; do
  STATUS_JSON=$(curl -fsS "http://localhost:8000/videos/audio/denoise/$JOB_ID")
  printf '%s\n' "$STATUS_JSON"
  JOB_STATUS=$(printf '%s' "$STATUS_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])')
  case "$JOB_STATUS" in completed|failed) break ;; esac
  sleep 1
done
if [ "$JOB_STATUS" = completed ]; then
  curl -fL "http://localhost:8000/videos/audio/denoise/$JOB_ID/download" -o /tmp/test-1-api-denoised.mp4
  ffprobe -v error -show_entries stream=codec_type,codec_name,width,height \
    -show_entries format=duration -of json /tmp/test-1-api-denoised.mp4
fi
```

The completed status includes the actual `engine`, `model_version` where applicable, processing times, and output filename. For a failure, inspect `journalctl -u reel-quick-audio-denoise-worker -n 100 --no-pager`.

### Direct service test without the API

This command tests the reusable service against a file under `/tmp`; it does not enqueue a job or exercise the upload API:

```bash
mkdir -p /tmp/reel-quick-denoise-output
export AUDIO_DENOISE_MODEL_DIR=/home/ronin1770/reel-quick-models/DeepFilterNet3
export AUDIO_DENOISE_MODEL_SHA256=23b92884f63ccf54bb026014604625ab231657b6480df65db4095c4c171e6003
rq_env/bin/python - <<'PY'
from backend.objects.audio_denoise.service import process_video

result = process_video(
    "/tmp/test-1.mp4",
    upload_root="/tmp",
    output_root="/tmp/reel-quick-denoise-output",
    engine_name="deepfilternet",  # or "ffmpeg", "noisereduce", "rnnoise"
    preset="standard",
)
print(result)
PY
```

The two `export` lines are needed for DeepFilterNet3 direct testing. Direct service calls read environment variables and do not load `.env` themselves. Run automated tests with `rq_env/bin/python -m unittest discover -s backend/tests/audio_denoise -v`.
