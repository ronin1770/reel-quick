"""Run separately inside each optional engine's isolated environment."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

import numpy as np
import soundfile as sf

from backend.objects.audio_denoise.factory import get_engine


class EngineIntegrationTests(unittest.TestCase):
    def _run_engine(self, name: str, module: str):
        if importlib.util.find_spec(module) is None:
            self.skipTest(f"{name} is not installed")
        if name == "deepfilternet" and not os.getenv("AUDIO_DENOISE_MODEL_DIR"):
            self.skipTest("DeepFilterNet model not provisioned")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sample_rate = 48000
            t = np.arange(sample_rate, dtype=np.float32) / sample_rate
            samples = 0.1 * np.sin(2 * np.pi * 180 * t) + 0.03 * np.random.default_rng(7).normal(size=len(t))
            sf.write(root / "input.wav", samples, sample_rate)
            engine = get_engine(name)
            engine.process(root / "input.wav", root / "output.wav", "standard", timeout=30, threads=1)
            result, rate = sf.read(root / "output.wav")
            self.assertEqual(rate, sample_rate)
            self.assertEqual(len(result), len(samples))
            self.assertGreater(float(np.mean(np.abs(result))), 0)
            self.assertGreater(float(np.mean(np.abs(result - samples))), 0.001)

    def test_noisereduce(self):
        self._run_engine("noisereduce", "noisereduce")

    def test_rnnoise(self):
        self._run_engine("rnnoise", "pyrnnoise")

    def test_deepfilternet(self):
        self._run_engine("deepfilternet", "df")


if __name__ == "__main__":
    unittest.main()
