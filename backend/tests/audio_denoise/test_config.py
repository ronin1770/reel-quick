"""Configuration validation and lazy import checks."""
import os
import subprocess
import sys
import unittest


class ConfigTests(unittest.TestCase):
    def test_invalid_engine_and_limits(self):
        for values in ({"AUDIO_DENOISE_ENGINE": "invalid"}, {"AUDIO_DENOISE_CPU_THREADS": "0"}, {"AUDIO_DENOISE_MAX_CONCURRENT_JOBS": "0"}, {"AUDIO_DENOISE_TIMEOUT_SECONDS": "0"}):
            result = subprocess.run([sys.executable, "-c", "import config"], env={**os.environ, **values}, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)

    def test_ffmpeg_selection_does_not_import_optional_engines(self):
        script = "import sys; from backend.objects.audio_denoise.factory import get_engine; get_engine('ffmpeg'); assert not any(x in sys.modules for x in ('noisereduce', 'pyrnnoise', 'df'))"
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
