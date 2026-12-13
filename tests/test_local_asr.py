import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aheadsubs.inference import qwen


class LocalAsrInstallTest(unittest.TestCase):
    def test_unexpected_download_cannot_replace_existing_weights(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "model.gguf"
            model.write_bytes(b"original")

            def fetch(command, **kwargs):
                Path(command[command.index("--output") + 1]).write_bytes(b"changed")

            with patch.object(qwen.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                    patch.object(qwen.subprocess, "run", side_effect=fetch), self.assertRaises(ValueError):
                qwen.download("https://example.org/model", model, qwen.MODEL_FILES["0.6b"][1])
            self.assertEqual(model.read_bytes(), b"original")

    def test_lightweight_install_downloads_an_immutable_checkpoint_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable, model, aligner = qwen.paths(root, "0.6b")
            executable.parent.mkdir()
            executable.touch()
            aligner.touch()
            (root / qwen.LANGUAGE_MODEL).touch()

            def fetch(url, path, digest):
                self.assertRegex(url, r"/resolve/[0-9a-f]{40}/qwen3-asr-0\.6b-q4_k\.gguf$")
                self.assertEqual(digest, qwen.MODEL_FILES["0.6b"][1])
                path.write_bytes(b"x")

            with patch.dict(qwen.MODEL_FILES, {"0.6b": (1, qwen.MODEL_FILES["0.6b"][1])}), \
                    patch.object(qwen, "ALIGNER_FILE", (0, "")), patch.object(qwen, "LANGUAGE_MODEL_FILE", (0, "")), \
                    patch.object(qwen, "download", side_effect=fetch) as download:
                qwen.install(root, "0.6b")
                qwen.install(root, "0.6b")
                self.assertTrue(qwen.installed(root, "0.6b"))
                self.assertEqual(download.call_count, 1)
                self.assertEqual(model.read_bytes(), b"x")
