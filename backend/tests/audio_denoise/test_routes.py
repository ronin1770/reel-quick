"""Additive denoise API contract tests."""
from pathlib import Path
import asyncio
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from backend.main import AudioDenoiseRequest, enqueue_audio_denoise, get_audio_denoise_job, download_audio_denoise_job


class RouteTests(unittest.TestCase):
    def test_enqueue_status_download(self):
        with tempfile.TemporaryDirectory() as directory:
            upload = Path(directory) / "uploads"
            output = Path(directory) / "outputs"
            upload.mkdir(); output.mkdir()
            source = upload / "input.mp4"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=5:duration=1", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-c:a", "aac", "-shortest", str(source)], check=True)
            collection = MagicMock()
            db = {"audio_denoise_jobs": collection}
            queue = MagicMock()
            queue.enqueue_job = AsyncMock(return_value=MagicMock(job_id="arq123"))
            queue.close = AsyncMock()
            with patch("backend.main.UPLOAD_FILES_LOCATION", str(upload)), patch("backend.main.get_db", return_value=db), patch("backend.main.create_pool", new=AsyncMock(return_value=queue)):
                response = asyncio.run(enqueue_audio_denoise(AudioDenoiseRequest(input_file_path=str(source))))
                self.assertEqual(response["status"], "queued")
                job_id = response["job_id"]
                self.assertEqual(collection.insert_one.call_args.args[0]["engine"], "ffmpeg")
                complete = {"job_id": job_id, "status": "completed", "output_filename": "result.mp4"}
                (output / "result.mp4").write_bytes(b"video")
                collection.find_one.return_value = complete
                self.assertEqual(get_audio_denoise_job(job_id)["status"], "completed")
                with patch.dict("os.environ", {"OUTPUT_FILES_LOCATION": str(output)}):
                    download = download_audio_denoise_job(job_id)
                self.assertEqual(Path(download.path), output / "result.mp4")


if __name__ == "__main__":
    unittest.main()
