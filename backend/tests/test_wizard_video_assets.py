"""Wizard asset upload and stream contract tests."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import HTTPException, UploadFile
from backend.main import create_wizard_video_asset, get_wizard_video_asset, stream_wizard_video_asset


class AssetTests(unittest.TestCase):
    def test_upload_lookup_and_stream(self):
        with tempfile.TemporaryDirectory() as directory:
            collection = MagicMock()
            db = {"wizard_video_assets": collection}
            file = UploadFile(filename="clip.mp4", file=io.BytesIO(b"video bytes"), headers={"content-type": "video/mp4"})
            with patch("backend.main.UPLOAD_FILES_LOCATION", directory), patch("backend.main.get_db", return_value=db):
                result = create_wizard_video_asset(file)
                self.assertNotIn("file_location", result)
                self.assertEqual(result["size"], 11)
                self.assertRegex(result["asset_id"], r"^[0-9a-f]{32}$")
                doc = collection.insert_one.call_args.args[0]
                collection.find_one.return_value = doc
                self.assertEqual(get_wizard_video_asset(result["asset_id"])["preview_url"], result["preview_url"])
                response = stream_wizard_video_asset(result["asset_id"])
                self.assertEqual(Path(response.path).read_bytes(), b"video bytes")
                self.assertEqual(response.headers["accept-ranges"], "bytes")
                with self.assertRaises(HTTPException):
                    stream_wizard_video_asset("../clip.mp4")

    def test_rejects_oversize_and_removes_partial_file(self):
        with tempfile.TemporaryDirectory() as directory:
            file = UploadFile(filename="clip.mp4", file=io.BytesIO(b"12345"), headers={"content-type": "video/mp4"})
            with patch("backend.main.UPLOAD_FILES_LOCATION", directory), patch("backend.main.WIZARD_UPLOAD_MAX_BYTES", 4):
                with self.assertRaises(HTTPException) as raised:
                    create_wizard_video_asset(file)
            self.assertEqual(raised.exception.status_code, 413)
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
