# Audio denoise CPU verification, 2026-12-14

Status: issue open. These are local development-host measurements, not the requested 2-vCPU/2-GB and 4-vCPU/4-GB deployment gates.

## Fixture and method

Hardware: AMD Ryzen 7 7730U, 16 logical CPUs, 13 GiB host RAM. Each job configured for one CPU thread; no GPU was used. The 5.2-second local voice sample `docs/ff01812f36f34f58be696e4f74207761.wav` was repeated to 60 and 300 seconds, normalized, and mixed with deterministic white noise (NumPy seed 2026, standard deviation 0.035). The same MP4 fixtures (64x64 H.264 video, AAC audio) were processed by every engine at `standard`. A clean-speech fixture was processed separately to estimate speech alteration. FFmpeg decoded output to 24 kHz PCM for comparison with the clean reference. SI-SDR is a reference-based quality proxy, not a listening score. `/usr/bin/time -v` measured total process-tree CPU percentage and peak RSS. Every output had the expected 60- or 300-second audio duration. One job at a time was measured.

| Engine | Version | 60s engine / total (s) | 300s engine / total (s) | 60s / 300s engine RTF | Peak RSS | CPU | Noisy 60s / 300s SI-SDR (dB) | Clean 60s SI-SDR (dB) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| FFmpeg `afftdn` | installed FFmpeg filter | 0.181 / 0.505 | 0.678 / 1.577 | 0.003 / 0.002 | 54 MB | ~100% | 1.31 / 1.67 | 29.63 |
| Noisereduce | 3.0.3 | 0.427 / 0.710 | 2.024 / 2.874 | 0.007 / 0.007 | 176 MB | ~100% | 3.60 / 3.82 | 16.85 |
| RNNoise | pyrnnoise 0.4.6 | 3.136 / 3.588 | ~13.7 / ~15.3 | 0.052 / 0.046 | 71 MB | ~100% | 10.50 / 10.59 | 15.25 |
| DeepFilterNet | 0.5.6, DeepFilterNet3 | ~2.5 / ~2.9 warm | 12.821 / 14.252 | ~0.042 / 0.043 | 617 MB | ~100% | 11.71 / 11.85 | 22.23 |

The noisy input SI-SDR was 1.37 dB at 60 seconds and 1.29 dB at 300 seconds. Timings exclude Python startup except where indicated. DeepFilterNet cold model load was about 0.8–1.0 seconds; a second job in the same process reported 0.0 seconds of model load and 2.39 seconds of engine processing for 60 seconds. Noisereduce cold import cost was about 0.34 seconds. FFmpeg model load is not applicable. RNNoise binding initialization cost was about 0.1–0.2 seconds. DeepFilterNet's initial whole-file implementation used 3.3 GB peak RSS at 300 seconds; 20-second windowing reduced it to 617 MB. Window boundary listening checks remain outstanding.

## Model and deployment

DeepFilterNet3 artifact: upstream `models/DeepFilterNet3.zip` at commit `7b14b895fe7fc42cab72b4a4c1e49c982bd6404b`. ZIP SHA-256 `49c52edc8947ae1f9bf50d81530beaf3a2c3245aeaf34b6f31ff535cd22284d2`. Extracted `checkpoints/model_120.ckpt.best` SHA-256 `23b92884f63ccf54bb026014604625ab231657b6480df65db4095c4c171e6003`. The upstream README states all repository code and model weights are dual-licensed MIT or Apache-2.0. The verified CPU package pair is torch/torchaudio `2.2.2+cpu`; torchaudio 2.10 is incompatible with DeepFilterNet 0.5.6 (`ModuleNotFoundError: torchaudio.backend`). Model weights are provisioned outside the repository; no inference-time download occurs.

RNNoise testing used the model bundled in `pyrnnoise==0.4.6`; the upstream RNNoise model-weight redistribution license remains unclear in xiph/rnnoise issues 284 and 286. Do not redistribute a Docker image containing that wheel until licensing is resolved or a separately licensed model/binding is selected. Local CPU behavior is verified; deployment approval is pending.

## User manual video check, 2026-12-15

The user reports testing all four engines on actual video and judged DeepFilterNet3 to have the best subjective audio quality. The following DeepFilterNet3 CPU result was supplied by the user; CPU utilization and timings for the other three engines were not supplied with this measurement.

The user placed the original input and four processed outputs beside this report:

| Role | File |
|---|---|
| Original input | `test-1.mp4` |
| FFmpeg output | `test-1-ffmpeg.mp4` |
| Noisereduce output | `test-1-denoised-noisereduce.mp4` |
| RNNoise output | `test-1-rnnoise.mp4` |
| DeepFilterNet3 output | `test-1-deepfilternet.mp4` |

FFprobe reports H.264 video at 478 × 850 pixels and AAC audio in all five files. The original duration is 23.467133 seconds; each processed output is 23.468 seconds. The DeepFilterNet3 timing below corresponds to the user's manual test of this input.

| Input | Model load | Engine processing | Service processing | Wall clock | Engine RTF | Peak RSS | Device | Exit |
|---:|---:|---:|---:|---:|---:|---:|---|---:|
| 23.467 s | 1.157 s | 2.016 s | 2.415 s | 3.97 s | 0.086 | 895,992 KiB (875 MiB) | CPU | 0 |

This supports DeepFilterNet3 as the user's quality preference for the tested video. It does not replace the separate 2-vCPU/2-GB and 4-vCPU/4-GB deployment tests, traffic/changing-noise tests, or RNNoise redistribution review. FFmpeg remains the configured default until the default-engine decision is explicitly reviewed.

## Systemd HTTP flow, 2026-12-15

The user uploaded `test-1.mp4` through `POST /uploads`, submitted the returned absolute `file_location` to `POST /videos/audio/denoise`, received completed job `155a412c10a04649b068fe7fe0a11a86` from `GET /videos/audio/denoise/{job_id}`, and downloaded the result from `GET /videos/audio/denoise/{job_id}/download` to `~/Downloads/test-1-api-deepfilternet.mp4`. The job reports DeepFilterNet3 on CPU, model load 0.886 seconds, engine processing 1.949 seconds, and service processing 2.366 seconds for 23.467133 seconds of input. FFprobe confirms H.264 video at 478 × 850 pixels and AAC audio in the downloaded MP4, with duration 23.468 seconds. The uploaded file's SHA-256 equals the repository sample `test-1.mp4` (`e6255849dc81b14d890d54c827e2ef233c0b6f771ddf2540048aba7566892095`). This completes the manual end-to-end HTTP check for the DeepFilterNet3 configuration.
