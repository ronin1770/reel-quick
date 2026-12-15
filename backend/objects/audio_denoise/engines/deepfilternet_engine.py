"""Offline DeepFilterNet3 CPU inference."""
from pathlib import Path
from importlib.metadata import version
import os
import hashlib
import time
import sys
import types

from backend.objects.audio_denoise.base import DenoiseEngine


class DeepFilterNetEngine(DenoiseEngine):
    name = "deepfilternet"
    supported_presets = frozenset({"standard"})

    def __init__(self) -> None:
        os.environ["CUDA_VISIBLE_DEVICES"] = ""
        import torch
        import torchaudio
        # DeepFilterNet 0.5.6 imports this type annotation from an older
        # torchaudio location. Recent torchaudio removed that module; the
        # denoise path uses soundfile for actual audio I/O.
        try:
            import torchaudio.backend.common  # type: ignore[import-not-found]
        except ModuleNotFoundError:
            backend_module = types.ModuleType("torchaudio.backend")
            common_module = types.ModuleType("torchaudio.backend.common")
            common_module.AudioMetaData = getattr(torchaudio, "AudioMetaData", object)
            backend_module.common = common_module
            sys.modules["torchaudio.backend"] = backend_module
            sys.modules["torchaudio.backend.common"] = common_module
        from df.enhance import init_df
        model_dir = Path(os.getenv("AUDIO_DENOISE_MODEL_DIR", ""))
        if not model_dir.is_dir() or not (model_dir / "config.ini").is_file():
            raise RuntimeError("AUDIO_DENOISE_MODEL_DIR must contain an offline DeepFilterNet model")
        expected = os.getenv("AUDIO_DENOISE_MODEL_SHA256", "")
        checkpoint = next((p for p in sorted((model_dir / "checkpoints").glob("*.ckpt*")) if p.is_file()), None)
        if checkpoint is None or len(expected) != 64:
            raise RuntimeError("DeepFilterNet checkpoint and AUDIO_DENOISE_MODEL_SHA256 are required")
        hasher = hashlib.sha256()
        with checkpoint.open("rb") as model_file:
            for block in iter(lambda: model_file.read(1024 * 1024), b""):
                hasher.update(block)
        digest = hasher.hexdigest()
        if digest.lower() != expected.lower():
            raise RuntimeError("DeepFilterNet model checksum mismatch")
        torch.set_num_threads(int(os.getenv("AUDIO_DENOISE_CPU_THREADS", "1")))
        self.model, self.state, self.model_version = init_df(str(model_dir), log_file=None)
        self.model.to("cpu")
        self.version = version("deepfilternet")

    def process(self, source: Path, target: Path, preset: str, *, timeout: int, threads: int) -> None:
        import soundfile as sf
        import torch
        from df.enhance import enhance
        deadline = time.monotonic() + timeout
        # The model is reused, while 20-second windows bound feature-tensor memory.
        with sf.SoundFile(source) as reader:
            if reader.samplerate != 48000:
                raise ValueError("DeepFilterNet input sample rate differs from provisioned model")
            with sf.SoundFile(target, "w", samplerate=reader.samplerate, channels=reader.channels, subtype="PCM_16") as writer:
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Audio denoising timed out")
                    audio = reader.read(reader.samplerate * 20, dtype="float32", always_2d=True)
                    if not len(audio):
                        break
                    filtered = enhance(self.model, self.state, torch.from_numpy(audio.T), pad=True)
                    writer.write(filtered.cpu().numpy().T[:len(audio)])
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Audio denoising timed out")
