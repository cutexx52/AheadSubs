"""Versioned Windows CPU/Vulkan speech models, independent of the legacy Qwen runtime."""
from dataclasses import dataclass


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
