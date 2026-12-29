"""Ollama embeddings with strict, finite vector validation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
import math

from forge.config import Config
from forge.errors import LLMHTTPError, LLMResponseError
from forge.llm.base import HTTPPost, direct_post, request_json
from forge.storage import JsonObject, JsonValue


def validated_vector(value: JsonValue) -> list[float]:
    if not isinstance(value, list) or not value:
        raise LLMResponseError("Embedding must be a non-empty numeric array")
    try:
        if any(type(item) not in (int, float) or not math.isfinite(item) for item in value):
            raise LLMResponseError("Embedding contains a non-finite or non-numeric value")
        result = [float(item) for item in value]
    except (OverflowError, ValueError) as exc:
        raise LLMResponseError("Embedding contains a number outside the finite float range") from exc
    if not any(result):
        raise LLMResponseError("Embedding cannot be a zero vector")
    return result


@dataclass(frozen=True, slots=True)
class OllamaEmbeddings:
    base_url: str
    model: str
    timeout: float = 15.0
    post: HTTPPost = field(default=direct_post, repr=False)
    threads: int = 0
    keep_alive_seconds: int = 15

    @classmethod
    def from_config(cls, config: Config) -> OllamaEmbeddings:
        return cls(
            config.embedding_url, config.model_embed,
            timeout=min(15.0, float(config.llm_timeout or config.step_timeout)),
            threads=config.llm_threads, keep_alive_seconds=min(15, config.llm_keep_alive_seconds),
        )

    def embed(self, texts: Sequence[str], *, timeout: float | None = None) -> list[list[float]]:
        if isinstance(texts, str) or not texts or any(
            not isinstance(text, str) or not text.strip() for text in texts
        ):
            raise ValueError("Embedding input must contain non-empty strings")
        payload: JsonObject = {
            "model": self.model, "input": list(texts), "truncate": True,
            "keep_alive": self.keep_alive_seconds,
        }
        if self.threads:
            payload["options"] = {"num_thread": self.threads}
        try:
            response = request_json(
                self.post, f"{self.base_url.rstrip('/')}/api/embed", payload,
                headers={"Content-Type": "application/json"},
                timeout=self.timeout if timeout is None else min(self.timeout, timeout),
                provider_name="Ollama embeddings",
                connection_help=f"Start Ollama with ollama serve and run ollama pull {self.model}.",
            )
        except LLMHTTPError as exc:
            if exc.status_code == 404:
                raise LLMHTTPError(404, f"{exc}. Run ollama pull {self.model} and check Ollama's version.") from exc
            raise
        embeddings = response.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise LLMResponseError("Ollama returned the wrong number of embeddings")
        vectors = [validated_vector(vector) for vector in embeddings]
        if any(len(vector) != len(vectors[0]) for vector in vectors):
            raise LLMResponseError("Ollama returned inconsistent embedding dimensions")
        return vectors
