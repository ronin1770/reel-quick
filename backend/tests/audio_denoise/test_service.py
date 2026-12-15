"""Focused media and path tests using the installed FFmpeg."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from concurrent.futures import ThreadPoolExecutor

from backend.objects.audio_denoise.service import DenoiseError, process_video, resolve_upload, validate_media
from backend.objects.audio_denoise.factory import get_engine


class AudioDenoiseServiceTests(unittest.TestCase):
    def test_engine_dispatch_and_presets(self):
        self.assertEqual(get_engine("ffmpeg").name, "ffmpeg")
        with self.assertRaises(ValueError):
            get_engine("unknown")
        self.assertEqual({"standard"}, set(__import__("backend.objects.audio_denoise.engines.rnnoise_engine", fromlist=["RNNoiseEngine"]).RNNoiseEngine.supported_presets))

    def test_optional_engine_dependency_fails_clearly(self):
        import importlib.util
        for name, module in (("noisereduce", "noisereduce"), ("rnnoise", "pyrnnoise"), ("deepfilternet", "df")):
            if importlib.util.find_spec(module) is None:
                with self.assertRaises((ImportError, ModuleNotFoundError)):
                    get_engine(name)

    def test_upload_root_rejects_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "uploads"
            root.mkdir()
            valid = root / "video.mp4"
            valid.write_bytes(b"data")
            self.assertEqual(resolve_upload(str(valid), str(root)), valid)
            with self.assertRaises(DenoiseError):
                resolve_upload(str(root / ".." / "outside.mp4"), str(root))
            outside = Path(directory) / "outside.mp4"
            outside.write_bytes(b"data")
            (root / "link.mp4").symlink_to(outside)
            with self.assertRaises(DenoiseError):
                resolve_upload(str(root / "link.mp4"), str(root))

    def test_no_audio_rejected(self):
        with self.assertRaisesRegex(DenoiseError, "audio"):
            validate_media({"streams": [{"codec_type": "video", "codec_name": "h264"}], "format": {"duration": "1"}})

    def test_ffmpeg_output_and_source_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "uploads"
            root.mkdir()
            output = Path(directory) / "outputs"
            source = root / "sample.mp4"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=24:duration=2", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(source)], check=True)
            before = hashlib.sha256(source.read_bytes()).digest()
            result = process_video(str(source), upload_root=str(root), output_root=str(output), engine_name="ffmpeg", job_id="test123")
            self.assertTrue(Path(result["output_file_path"]).is_file())
            self.assertEqual(before, hashlib.sha256(source.read_bytes()).digest())
            self.assertEqual(result["engine"], "ffmpeg")
            second = process_video(str(source), upload_root=str(root), output_root=str(output), engine_name="ffmpeg")
            self.assertNotEqual(result["output_filename"], second["output_filename"])
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = [pool.submit(process_video, str(source), upload_root=str(root), output_root=str(output), engine_name="ffmpeg") for _ in range(2)]
                outputs = [job.result()["output_filename"] for job in jobs]
            self.assertEqual(len(set(outputs)), 2)

    def test_timeout_cleans_temporary_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "uploads"; root.mkdir()
            output = Path(directory) / "outputs"; output.mkdir()
            source = root / "sample.mp4"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=5:duration=1", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(source)], check=True)
            engine = MagicMock()
            engine.supported_presets = {"standard"}
            engine.process.side_effect = TimeoutError("timed out")
            with patch("backend.objects.audio_denoise.service.get_engine", return_value=engine):
                with self.assertRaisesRegex(DenoiseError, "timed out"):
                    process_video(str(source), upload_root=str(root), output_root=str(output), engine_name="ffmpeg")
            self.assertEqual(list(output.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
