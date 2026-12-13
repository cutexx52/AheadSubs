"""Versioned Windows CPU/Vulkan speech models, independent of the legacy Qwen runtime."""
import math
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from ..paths import user_data_directory
from .errors import ProviderError, provider_error
from .providers import OpenAIWhisper, clear_dialogue
from .qwen import download, managed_server


VERSION = "0.8.59"
RUNTIMES = {
    "cpu": "e1e5ecb3e3bf11abedc8480a55238b98b39b2b9cf9cc60916dd550e4108a27dd",
    "vulkan": "08c555326f17cef477829241e02f81687072869ec77db4f99964fef4daf93392",
}
RUNTIME_FILES = {
    "cpu": ("openblas.dll",),
    "vulkan": ("crispasr.dll", "ggml-base.dll", "ggml-cpu.dll", "ggml-vulkan.dll", "ggml.dll", "whisper.dll"),
}
COHERE_LANGUAGES = frozenset("ar de el en es fr it ja ko nl pl pt vi zh".split())


@dataclass(frozen=True)
class Model:
    name: str
    backend: str
    revision: str
    filename: str
    size: int
    sha256: str

    @property
    def url(self):
        return f"https://huggingface.co/cstr/{self.name}-GGUF/resolve/{self.revision}/{self.filename}"


MODELS = {
    "cohere-nano": Model(
        "cohere-transcribe-2.0-nano", "cohere_v2", "e6ea048e799a67d0d41085ccb48d72f34a6aaecb",
        "cohere-transcribe-2-nano-q8_0.gguf", 504498240,
        "190d17c4cc5eb57cea55d4b8dae41ec1c033c6f7e8a7bd1efcd526d0cc4e9037"),
    "cohere-2": Model(
        "cohere-transcribe-2.0", "cohere_v2", "22225efed010d41d55c7b6e188111088fab07be4",
        "cohere-transcribe-2-q8_0.gguf", 2313732064,
        "4f9e7fa9b5af1f4f993d6984f2218ffa38502a8578dc821f99aecefbea561820"),
    "parakeet-ja": Model(
        "parakeet-tdt-0.6b-ja", "parakeet", "d9e3ba65a6579796389ea89e5939509ed257f972",
        "parakeet-tdt-0.6b-ja-q8_0.gguf", 673554880,
        "5a61e6c7d956c3c72a76fafcd798cac0c9ea66d0e29b3910cd04865a1e42cc17"),
}


def languages(model_id):
    return {"ja"} if model_id == "parakeet-ja" else COHERE_LANGUAGES


def profile(args):
    model = MODELS[args.asr]
    return [VERSION, model.sha256, args.crisp_device, "explicit-language-v1",
            args.cohere_mode if model.backend == "cohere_v2" else "tdt"]


def directory():
    return user_data_directory() / "crispasr" / VERSION


def weights(model_id):
    return directory() / MODELS[model_id].filename


def executable(device):
    return directory() / f"crispasr-windows-x86_64-{device}" / "crispasr.exe"


def runtime_ready(device, folder):
    return all((folder / name).is_file() for name in
               ("crispasr.exe", "LICENSE", "THIRD_PARTY_NOTICES.txt", *RUNTIME_FILES[device]))


def installed(model_id):
    path = weights(model_id)
    return (path.is_file() and path.stat().st_size == MODELS[model_id].size
            and all(runtime_ready(device, executable(device).parent) for device in RUNTIMES))


def install(model_id):
    root = directory()
    root.mkdir(parents=True, exist_ok=True)
    # Publish each complete runtime directory once. Switching devices then works offline.
    for device, digest in RUNTIMES.items():
        binary = executable(device)
        if runtime_ready(device, binary.parent):
            continue
        with TemporaryDirectory(dir=root) as temp:
            name = binary.parent.name
            archive = Path(temp) / f"{name}.zip"
            download(f"https://github.com/CrispStrobe/CrispASR/releases/download/v{VERSION}/{archive.name}",
                     archive, digest)
            with zipfile.ZipFile(archive) as package:
                package.extractall(temp)
            extracted = Path(temp) / name
            if not runtime_ready(device, extracted):
                raise RuntimeError("Incomplete CrispASR runtime")
            try:
                extracted.rename(binary.parent)
            except OSError:
                if not binary.parent.is_dir():
                    raise
                # An older installation may be missing a DLL or notice. Leave in-use files alone.
                for item in extracted.iterdir():
                    target = binary.parent / item.name
                    if item.is_file() and not target.exists():
                        item.replace(target)
    if not installed(model_id):
        model = MODELS[model_id]
        download(model.url, weights(model_id), model.sha256)


def run(args):
    model = MODELS[args.asr]
    if not installed(args.asr):
        raise RuntimeError(f"Install {model.name} in AheadSubs first")
    options = ["--backend", model.backend, "-m", str(weights(args.asr).resolve())]
    if args.crisp_device == "cpu":
        options.append("--no-gpu")
    if model.backend == "cohere_v2":
        options.extend(["--transcript-mode", args.cohere_mode])
    else:
        options.extend(["--language", "ja"])
    return managed_server(executable(args.crisp_device), options)


class CrispRecognizer(OpenAIWhisper):
    def __init__(self, client, model_id):
        super().__init__(client, MODELS[model_id].name)
        self.source_languages = languages(model_id)

    def recognize(self, wav, source):
        # v0.8.59 can return the literal "auto" instead of a detected language.
        source = (source or "").lower()
        if source not in self.source_languages:
            raise ProviderError("invalid_request")
        # With VAD off Parakeet can emit words for digital silence. Segmenter emits
        # mono 16 kHz PCM16 with a 44-byte header. Never threshold quiet speech.
        size = len(wav) - 44
        if size >= 0 and wav.count(0, 44) == size:
            return source, []
        try:
            _, cues = super().recognize(wav, source)
        except Exception as exc:
            raise provider_error(exc) from exc
        duration = size / 32000
        result = []
        for cue in cues:
            # Allow a short final frame to extend past the last sample, never a distant end.
            if (not math.isfinite(cue.start) or not math.isfinite(cue.end)
                    or not 0 <= cue.start < min(cue.end, duration) or cue.end > duration + .25
                    or not clear_dialogue(cue.text)):
                raise ProviderError("processing_failed")
            result.append(replace(cue, end=min(cue.end, duration), source_language=source))
        return source, result
