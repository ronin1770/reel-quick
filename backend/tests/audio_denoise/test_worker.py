"""Dedicated job state transitions."""
import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from backend.workers.audio_denoise import process_audio_denoise


class WorkerTests(unittest.TestCase):
    def test_success_and_failure(self):
        collection = MagicMock()
        collection.find_one.return_value = {"job_id": "abc", "input_file_path": "/tmp/input.mp4", "engine": "ffmpeg", "noise_reduction": "standard"}
        with patch("backend.workers.audio_denoise.get_db", return_value={"audio_denoise_jobs": collection}):
            with patch("backend.workers.audio_denoise.asyncio.to_thread", new=AsyncMock(return_value={"output_filename": "done.mp4"})):
                self.assertTrue(asyncio.run(process_audio_denoise({}, "abc")))
            self.assertEqual(collection.update_one.call_args.args[1]["$set"]["status"], "completed")
            with patch("backend.workers.audio_denoise.asyncio.to_thread", new=AsyncMock(side_effect=RuntimeError("failure"))):
                self.assertFalse(asyncio.run(process_audio_denoise({}, "abc")))
            self.assertEqual(collection.update_one.call_args.args[1]["$set"]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
