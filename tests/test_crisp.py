import hashlib
import os
import subprocess
import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aheadsubs.__main__ import make_backends, parse_command, subtitle_profile, transcription_profile
from aheadsubs.inference import crisp, qwen
from aheadsubs.inference.audio import Segmentation, make_wav
from aheadsubs.inference.errors import ProviderError
from aheadsubs.inference.providers import Cue


def options(model="cohere-nano", *extra):
    return parse_command(["serve", "--asr", model, "--mt", "none", *extra])[1]


class ManagedInstallTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(crisp, "directory", return_value=self.root))
        self.enterContext(patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True))
        self.enterContext(patch.dict(crisp.MODELS, {k: replace(v, size=4) for k, v in crisp.MODELS.items()}))

    def fetch(self, url, path, digest):
        if path.suffix == ".gguf":
            self.assertRegex(url, r"/resolve/[a-f0-9]{40}/")
            path.write_bytes(b"GGUF")
        else:
            device = path.stem.rsplit("-", 1)[1]
            self.assertEqual(digest, crisp.RUNTIMES[device])
            with zipfile.ZipFile(path, "w") as archive:
                for name in ("crispasr.exe", "LICENSE", "THIRD_PARTY_NOTICES.txt", *crisp.RUNTIME_FILES[device]):
                    archive.writestr(f"{path.stem}/{name}", b"content")

    def test_shared_install_repair_and_reuse(self):
        with patch.object(crisp, "download", side_effect=self.fetch) as download:
            crisp.install("cohere-nano")
            crisp.install("cohere-nano")
            crisp.install("parakeet-ja")
            self.assertEqual(download.call_count, 4)
            self.assertTrue(crisp.installed("parakeet-ja"))
            self.assertFalse(crisp.installed("cohere-2"))
            crisp.executable("vulkan").with_name("ggml-vulkan.dll").unlink()
            self.assertFalse(crisp.installed("cohere-nano"))
            crisp.install("cohere-nano")
            self.assertTrue(crisp.installed("parakeet-ja"))
            self.assertEqual(download.call_count, 5)

    def test_incomplete_runtime_is_not_published(self):
        def incomplete(url, path, digest):
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(f"{path.stem}/crispasr.exe", b"content")

        with patch.object(crisp, "download", side_effect=incomplete), self.assertRaises(RuntimeError):
            crisp.install("cohere-nano")
        self.assertFalse(crisp.executable("cpu").exists())

    def test_explicit_mirror_resumes_verified_file_without_changing_runtime_urls(self):
        url = crisp.MODELS["cohere-nano"].url
        path = self.root / "nano.gguf"

        def interrupted(command, **kwargs):
            self.assertEqual(command[-1], url.replace("huggingface.co", "hf-mirror.com"))
            target = Path(command[command.index("--output") + 1])
            if not target.exists():
                target.write_bytes(b"GG")
                raise subprocess.CalledProcessError(18, command)
            self.assertEqual(command[command.index("--continue-at") + 1], "-")
            self.assertFalse(path.exists())
            with target.open("ab") as file:
                file.write(b"UF")

        with patch.dict(os.environ, HF_ENDPOINT="https://hf-mirror.com/"), patch.object(qwen.time, "sleep"), \
                patch.object(subprocess, "run", side_effect=interrupted):
            self.assertEqual(qwen.download_url(qwen.RUNTIME_URL), qwen.RUNTIME_URL)
            qwen.download(url, path, hashlib.sha256(b"GGUF").hexdigest())
            self.assertEqual(path.read_bytes(), b"GGUF")
        for invalid in ("http://example.org", "https://user:secret@example.org", "https://example.org/?token"):
            with patch.dict(os.environ, HF_ENDPOINT=invalid), self.assertRaises(ValueError):
                qwen.download_url(url)

    def test_process_flags_and_cleanup_on_cancel(self):
        with patch.object(crisp, "installed", return_value=True), patch.object(qwen, "build_opener"), \
                patch.object(subprocess, "Popen") as spawn:
            child = spawn.return_value
            child.poll.return_value = None
            with self.assertRaises(KeyboardInterrupt), crisp.run(options("cohere-2", "--cohere-mode", "verbatim")) as url:
                self.assertRegex(url, r"^http://127\.0\.0\.1:\d+/v1$")
                command = spawn.call_args.args[0]
                self.assertIn("--no-gpu", command)
                self.assertIn("verbatim", command)
                raise KeyboardInterrupt
            child.terminate.assert_called_once()
            child.wait.assert_called_once_with(timeout=10)
            with crisp.run(options("parakeet-ja", "--crisp-device", "vulkan")):
                command = spawn.call_args.args[0]
                self.assertNotIn("--no-gpu", command)
                self.assertNotIn("--transcript-mode", command)
                self.assertIn("ja", command)

    def test_process_startup_timeout_and_early_exit(self):
        with patch.object(crisp, "installed", return_value=True), patch.object(subprocess, "Popen") as spawn:
            child = spawn.return_value
            child.poll.return_value = None
            with patch.object(qwen.time, "monotonic", side_effect=[0, 61]), \
                    self.assertRaisesRegex(RuntimeError, "timed out"), crisp.run(options()):
                self.fail("unexpected startup")
            child.terminate.assert_called_once()
            child.poll.return_value = child.returncode = 2
            with self.assertRaisesRegex(RuntimeError, "exit 2"), crisp.run(options()):
                self.fail("unexpected startup")
            child.terminate.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows desktop")
    def test_uninstall_preserves_other_weights_and_active_model(self):
        from aheadsubs.desktop import assets

        with patch.object(crisp, "download", side_effect=self.fetch), patch.object(assets, "DATA", self.root), \
                patch.object(assets, "service_health", return_value={"local_models": ["cohere-nano"]}):
            for model in ("cohere-nano", "parakeet-ja"):
                assets.install_model(assets.MODELS[model])
            with self.assertRaises(assets.ModelRemovalError):
                assets.uninstall_model("cohere-nano", assets.MODELS["cohere-nano"])
            assets.uninstall_model("parakeet-ja", assets.MODELS["parakeet-ja"])
            self.assertFalse(crisp.installed("parakeet-ja"))
            self.assertTrue(crisp.installed("cohere-nano"))


class ManagedRecognitionTest(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.request = self.client.audio.transcriptions.create
        self.recognizer = crisp.CrispRecognizer(self.client, "cohere-nano")
        self.wav = make_wav(b"\x01\x00" * 16000)

    def test_digital_silence_cannot_produce_parakeet_captions_with_vad_off(self):
        recognizer = crisp.CrispRecognizer(self.client, "parakeet-ja")
        self.request.return_value = SimpleNamespace(language="ja", segments=[Cue(0, 2, "幻聴")])
        self.assertEqual(recognizer.recognize(make_wav(bytes(96000)), "ja"), ("ja", []))
        self.request.assert_not_called()
        self.assertEqual(recognizer.recognize(make_wav(bytes(95998) + b"\x01\x00"), "ja")[1][0].text, "幻聴")

    def test_explicit_language_overrides_auto_and_retains_short_repetitions(self):
        self.request.return_value = SimpleNamespace(language="auto", segments=[Cue(.1, 1.02, "はいはい")])
        lang, cues = self.recognizer.recognize(self.wav, "JA")
        self.assertEqual((lang, cues), ("ja", [Cue(.1, 1, "はいはい", source_language="ja")]))
        self.assertEqual(self.request.call_args.kwargs["language"], "ja")
        self.request.return_value = SimpleNamespace(language="auto", segments=[], text="")
        self.assertEqual(self.recognizer.recognize(self.wav, "zh"), ("zh", []))

    def test_invalid_source_does_not_send_audio(self):
        for model, source in (("cohere-nano", None), ("cohere-2", "auto"), ("cohere-2", "ru"),
                              ("parakeet-ja", "zh")):
            with self.subTest(model=model, source=source), self.assertRaises(ProviderError):
                crisp.CrispRecognizer(self.client, model).recognize(self.wav, source)
        self.request.assert_not_called()

    def test_bad_output_is_not_silence(self):
        for segments in ([], [Cue(-1, .8, "x")], [Cue(.1, .1, "x")], [Cue(.1, float("inf"), "x")],
                         [Cue(float("nan"), .8, "x")], [Cue(1.1, 1.2, "x")], [Cue(.2, 99, "x")],
                         [Cue(0, .9, "反復" * 12)]):
            self.request.return_value = SimpleNamespace(language="auto", segments=segments, text="speech")
            with self.subTest(segments=segments), self.assertRaises(ProviderError) as exc:
                self.recognizer.recognize(self.wav, "ja")
            self.assertEqual(exc.exception.kind, "processing_failed")
        self.request.side_effect = TimeoutError("private content")
        with self.assertRaises(ProviderError) as exc:
            self.recognizer.recognize(self.wav, "ja")
        self.assertEqual(exc.exception.kind, "request_timeout")
        self.assertNotIn("private", str(exc.exception))

    def test_managed_backend_rejects_remote_endpoints_and_ignores_credentials(self):
        args = options()
        with patch("aheadsubs.__main__.openai_client") as create:
            args.asr_url = "https://example.org/v1"
            with self.assertRaises(ValueError):
                make_backends(args, {})
            create.assert_not_called()
            args.asr_url = "http://127.0.0.1:32123/v1"
            recognizer, _, _ = make_backends(args, {})
            create.assert_called_once_with(endpoint=args.asr_url, api_key="local", managed=True)
            self.assertIsInstance(recognizer, crisp.CrispRecognizer)

    def test_cache_profiles_track_output_settings_without_ports(self):
        timing = Segmentation()
        for profile in (lambda a: subtitle_profile(a, timing, None), lambda a: transcription_profile(a, timing)):
            args = options()
            initial = profile(args)
            args.asr_url = "http://127.0.0.1:32123/v1"
            self.assertEqual(profile(args), initial)
            self.assertIn(crisp.MODELS[args.asr].sha256, initial)
            for other in (options("cohere-2"), options("cohere-nano", "--cohere-mode", "verbatim"),
                          options("cohere-nano", "--crisp-device", "vulkan")):
                self.assertNotEqual(initial, profile(other))
            self.assertEqual(profile(options("parakeet-ja")), profile(options("parakeet-ja", "--cohere-mode", "verbatim")))
