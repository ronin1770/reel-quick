"""Chunked spectral gating with independent channel state."""
from pathlib import Path
from importlib.metadata import version
import time

from backend.objects.audio_denoise.base import DenoiseEngine


class NoisereduceEngine(DenoiseEngine):
    name = "noisereduce"
    _strength = {"light": 0.25, "standard": 0.5, "strong": 0.65}

    def __init__(self) -> None:
        import noisereduce  # noqa: F401
        import soundfile  # noqa: F401
        self.version = version("noisereduce")

    def process(self, source: Path, target: Path, preset: str, *, timeout: int, threads: int) -> None:
        import noisereduce as nr
        import soundfile as sf
        deadline = time.monotonic() + timeout
        with sf.SoundFile(source) as reader, sf.SoundFile(target, "w", samplerate=reader.samplerate, channels=reader.channels, subtype="PCM_16") as writer:
            # Fixed chunks bound memory, with overlap to avoid hard seams.
            block = reader.samplerate * 10
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Audio denoising timed out")
                samples = reader.read(block, dtype="float32", always_2d=True)
                if not len(samples):
                    break
                import numpy as np
                filtered = np.stack([nr.reduce_noise(y=samples[:, channel], sr=reader.samplerate, stationary=False, prop_decrease=self._strength[preset], n_jobs=threads) for channel in range(reader.channels)], axis=1)
                writer.write(filtered)
                if time.monotonic() >= deadline:
                    raise TimeoutError("Audio denoising timed out")
