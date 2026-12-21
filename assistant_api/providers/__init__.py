"""Provider contracts and explicit capability registry."""
from dataclasses import dataclass
from typing import Protocol, Callable

@dataclass(frozen=True)
class Completion:
    content: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    finish_reason: str | None
    refusal: str | None

@dataclass(frozen=True)
class Embedding:
    vector: list[float]
    tokens: int | None

class GenerationProvider(Protocol):
    def complete(self, *, model: str, messages: list[dict], temperature: float,
                 max_tokens: int, timeout: float, schema: dict | None = None,
                 schema_name: str | None = None) -> Completion: ...

class EmbeddingProvider(Protocol):
    def embed(self, *, text: str, model: str, timeout: float) -> Embedding: ...

class ProviderRegistry:
    def __init__(self):
        self._generation = {}
        self._embedding = {}

    def register(self, name: str, *, generation: Callable | None = None, embedding: Callable | None = None):
        if not name or (generation is None and embedding is None):
            raise ValueError('Invalid provider registration')
        if name in self._generation or name in self._embedding:
            raise ValueError('Duplicate provider')
        if generation is not None:
            self._generation[name] = generation
        if embedding is not None:
            self._embedding[name] = embedding

    def generation(self, name: str, **kwargs) -> GenerationProvider:
        return self._generation[name](**kwargs)

    def embedding(self, name: str, **kwargs) -> EmbeddingProvider:
        return self._embedding[name](**kwargs)

class ProviderUnavailable(Exception): pass

class ProviderStatus(Exception):
    def __init__(self, status_code):
        self.status_code = status_code
        super().__init__('Provider HTTP error')
