"""Frame based RNNoise inference at 48 kHz."""
from pathlib import Path
from importlib.metadata import version
import time

from backend.objects.audio_denoise.base import DenoiseEngine


class RNNoiseEngine(DenoiseEngine):
    name = "rnnoise"
    supported_presets = frozenset({"standard"})
    model_version = "bundled-with-pyrnnoise"

    def __init__(self) -> None:
        from pyrnnoise import RNNoise  # noqa: F401
        self.version = version("pyrnnoise")

    def process(self, source: Path, target: Path, preset: str, *, timeout: int, threads: int) -> None:
        import numpy as np
        import soundfile as sf
        from pyrnnoise import RNNoise
        deadline = time.monotonic() + timeout
        with sf.SoundFile(source) as reader:
            if reader.samplerate != 48000:
                raise ValueError("RNNoise requires 48 kHz input")
            states = [RNNoise(sample_rate=48000) for _ in range(reader.channels)]
            for state in states:
                state.channels = 1
            with sf.SoundFile(target, "w", samplerate=48000, channels=reader.channels, subtype="PCM_16") as writer:
                # The binding introduces two frames (20 ms) of delay.
                delay_remaining = 960
                written = 0
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Audio denoising timed out")
                    frame = reader.read(480, dtype="int16", always_2d=True)
                    if not len(frame):
                        break
                    count = len(frame)
                    if count < 480:
                        frame = np.pad(frame, ((0, 480-count), (0, 0)))
                    output = np.stack([states[c].denoise_frame(frame[:, c][None, :])[1].reshape(-1) for c in range(reader.channels)], axis=1)
                    output = output[:count]
                    skipped = min(delay_remaining, len(output))
                    delay_remaining -= skipped
                    output = output[skipped:]
                    writer.write(output)
                    written += len(output)
                if written < reader.frames:
                    writer.write(np.zeros((reader.frames - written, reader.channels), dtype=np.int16))
