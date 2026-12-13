"""Managed local Qwen3-ASR using the Windows CrispASR runtime."""
import hashlib
import os
import socket
import subprocess
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener

from ..paths import user_data_directory


RUNTIME = "crispasr-windows-x86_64-vulkan"
RUNTIME_SHA = "a05f479cf27842d053b2ba416a537fc0fee830dade1fdd94c4f7688f3c7685ef"
RUNTIME_URL = f"https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.54/{RUNTIME}.zip"
ALIGNER = "qwen3-forced-aligner-0.6b-q4_k.gguf"
ALIGNER_URL = "https://huggingface.co/cstr/qwen3-forced-aligner-0.6b-GGUF/resolve/1ec5110/" + ALIGNER
MODELS = {
    "0.6b": "https://huggingface.co/cstr/qwen3-asr-0.6b-GGUF/resolve/58bd3202f835f46b24b17142cb503b0860c737a5/",
    "1.7b": "https://huggingface.co/cstr/qwen3-asr-1.7b-GGUF/resolve/dc93371563f728f1a791e3764d0989f881dec0d6/",
}
MODEL_FILES = {
    "0.6b": (631026336, "f63771c02dfa486d9399d41ab6ab8cd2d8ca24e077cd32130ea1f67f4fd8dade"),
    "1.7b": (1334415232, "1f1d26ee044f0f041b0a7bfcf6d560996103c951acbde6eb48ccb24e7edfc69c"),
}
ALIGNER_FILE = (529001216, "a7bb4cbeacc6414f11a5d23dc7661a51a941a71e6d559dc7b408b52473f2ae84")
LANGUAGE_MODEL = "ggml-tiny.bin"
LANGUAGE_MODEL_URL = ("https://huggingface.co/ggerganov/whisper.cpp/resolve/"
                      "5359861c739e955e79d9a303bcbc70fb988958b1/" + LANGUAGE_MODEL)
LANGUAGE_MODEL_FILE = (77691713, "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21")


def paths(root, size):
    root = Path(root) if root is not None else user_data_directory() / "qwen"
    return (root / RUNTIME / "crispasr.exe", root / f"qwen3-asr-{size}-q4_k.gguf", root / ALIGNER)


def installed(root, size):
    executable, model, aligner = paths(root, size)
    return (executable.is_file() and complete(model, MODEL_FILES[size]) and complete(aligner, ALIGNER_FILE)
            and complete(model.with_name(LANGUAGE_MODEL), LANGUAGE_MODEL_FILE))


def complete(path, spec):
    return path.is_file() and path.stat().st_size == spec[0]


def download_url(url):
    """Honor the same explicit HF mirror as the Hub client for model assets only."""
    endpoint = os.environ.get("HF_ENDPOINT", "").strip().rstrip("/")
    if not endpoint or not url.startswith("https://huggingface.co/"):
        return url
    parts = urlsplit(endpoint)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment):
        raise ValueError("HF_ENDPOINT must be an HTTPS base URL without credentials")
    return endpoint + url.removeprefix("https://huggingface.co")


def download(url, path, digest):
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        command = ["curl.exe", "-q", "-fL", "--proto", "=https", "--continue-at", "-",
                   "--output", str(temporary), download_url(url)]
        for attempt in range(3):
            try:
                subprocess.run(command, creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=900)
                break
            except subprocess.CalledProcessError as exc:
                if attempt == 2 or exc.returncode not in {6, 7, 18, 22, 28, 35, 52, 55, 56, 92}:
                    raise
                time.sleep(2 ** attempt)
        with temporary.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != digest:
                raise ValueError(f"Download checksum did not match for {path.name}")
        temporary.replace(path)


def install(root, size):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    executable, model, aligner = paths(root, size)
    if not executable.is_file():
        archive = root / f"{RUNTIME}.zip"
        download(RUNTIME_URL, archive, RUNTIME_SHA)
        with zipfile.ZipFile(archive) as packaged:
            packaged.extractall(root)
        archive.unlink()
    if not complete(model, MODEL_FILES[size]):
        download(MODELS[size] + model.name, model, MODEL_FILES[size][1])
    if not complete(aligner, ALIGNER_FILE):
        download(ALIGNER_URL, aligner, ALIGNER_FILE[1])
    language_model = root / LANGUAGE_MODEL
    if not complete(language_model, LANGUAGE_MODEL_FILE):
        download(LANGUAGE_MODEL_URL, language_model, LANGUAGE_MODEL_FILE[1])


def run(root, size):
    executable, model, aligner = paths(root, size)
    if not installed(root, size):
        raise RuntimeError("Install the selected Qwen3-ASR model in AheadSubs first")
    return managed_server(executable, [
        "--backend", "qwen3", "-m", str(model.resolve()), "-am", str(aligner.resolve()), "--force-aligner",
        # Without its LID model, CrispASR labels auto-language requests as English.
        "--lid-model", str(model.with_name(LANGUAGE_MODEL).resolve()),
    ])


@contextmanager
def managed_server(executable, arguments):
    executable = executable.resolve()
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
    server = subprocess.Popen([
        str(executable), "--server", "--host", "127.0.0.1", "--port", str(port),
        *arguments,
    ], cwd=executable.parent, creationflags=subprocess.CREATE_NO_WINDOW)
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    opener = build_opener(ProxyHandler({}))
    try:
        while time.monotonic() < deadline:
            if server.poll() is not None:
                raise RuntimeError(f"CrispASR failed to start (exit {server.returncode})")
            try:
                with opener.open(url + "/health", timeout=0.5):
                    break
            except OSError:
                time.sleep(0.25)
        else:
            raise RuntimeError("CrispASR startup timed out")
        yield url + "/v1"
    finally:
        if server.poll() is None:
            server.terminate()
            server.wait(timeout=10)
