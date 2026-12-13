"""Versioned Windows CPU/Vulkan speech models, independent of the legacy Qwen runtime."""
import math
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from ..paths import user_data_directory
from .errors import ProviderError
from .providers import OpenAIWhisper, clear_dialogue
from .qwen import download, managed_server


VERSION = "0.8.59"
RUNTIMES = {
    "cpu": "e1e5ecb3e3bf11abedc8480a55238b98b39b2b9cf9cc60916dd550e4108a27dd",
    "vulkan": "08c555326f17cef477829241e02f81687072869ec77db4f99964fef4daf93392",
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


def installed(model_id):
    path = weights(model_id)
    return (path.is_file() and path.stat().st_size == MODELS[model_id].size
            and all(executable(device).is_file() for device in RUNTIMES))


def install(model_id):
    root = directory()
    root.mkdir(parents=True, exist_ok=True)
    # Publish each complete runtime directory once. Switching devices then works offline.
    for device, digest in RUNTIMES.items():
        binary = executable(device)
        if binary.is_file():
            continue
        with TemporaryDirectory(dir=root) as temp:
            name = binary.parent.name
            archive = Path(temp) / f"{name}.zip"
            download(f"https://github.com/CrispStrobe/CrispASR/releases/download/v{VERSION}/{archive.name}",
                     archive, digest)
            with zipfile.ZipFile(archive) as package:
                package.extractall(temp)
            extracted = Path(temp) / name
            if not (extracted / binary.name).is_file():
                raise RuntimeError("Incomplete CrispASR runtime")
            try:
                extracted.rename(binary.parent)
            except FileExistsError:
                if not binary.is_file():
                    raise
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
        # v0.8.59 returns the literal "auto", which NLLB accepts as an ordinary token.
        source = (source or "").lower()
        if source not in self.source_languages:
            raise ProviderError("invalid_request")
        _, cues = super().recognize(wav, source)
        duration = (len(wav) - 44) / 32000  # canonical PCM from Segmenter
        result = []
        for cue in cues:
            if (not math.isfinite(cue.start) or not math.isfinite(cue.end)
                    or not 0 <= cue.start < min(cue.end, duration) or not clear_dialogue(cue.text)):
                raise ProviderError("processing_failed")
            result.append(replace(cue, end=min(cue.end, duration), source_language=source))
        return source, result
