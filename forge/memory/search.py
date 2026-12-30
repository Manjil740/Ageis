"""JSON vector index and NumPy cosine retrieval over authoritative facts."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import re
import time
from typing import TYPE_CHECKING

import numpy as np

from forge.config import Config
from forge.errors import CorruptDataError, LLMConnectionError, LLMError, LLMResponseError, StorageError, ToolValidationError
from forge.memory.embeddings import OllamaEmbeddings, validated_vector
from forge.memory.facts import Fact, FactStore, MAX_EMBED_TEXT, SUMMARY_PREFIX, validate_fact_key
from forge.storage import JsonObject, JsonValue, ensure_json, update_json

if TYPE_CHECKING:
    from forge.planner.store import PlanStore


DEFAULT_TOP_K = 5
MAX_TOP_K = 20
INDEX_BATCH_SIZE = 16
_STOPWORDS = {"a", "an", "and", "for", "in", "is", "it", "of", "on", "the", "to", "with"}
_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class VectorRecord:
    id: str
    text: str
    embedding: list[float]
    model: str | None
    endpoint: str | None

    @classmethod
    def from_dict(cls, raw: JsonValue) -> VectorRecord:
        if not isinstance(raw, dict):
            raise CorruptDataError("Vector entry must be a JSON object")
        key, text, meta = raw.get("id"), raw.get("text"), raw.get("meta", {})
        if not isinstance(key, str) or not key or not isinstance(text, str) or not isinstance(meta, dict):
            raise CorruptDataError("Vector entry must contain id, text and metadata")
        model, endpoint = meta.get("model"), meta.get("endpoint")
        if (
            model is not None and not isinstance(model, str)
            or endpoint is not None and not isinstance(endpoint, str)
        ):
            raise CorruptDataError(f"Invalid embedding metadata for {key!r}")
        try:
            vector = validated_vector(raw.get("embedding"))
        except LLMResponseError as exc:
            raise CorruptDataError(f"Invalid saved embedding for {key!r}: {exc}") from exc
        return cls(key, text, vector, model, endpoint)

    @classmethod
    def for_fact(cls, fact: Fact, vector: list[float], provider: OllamaEmbeddings) -> VectorRecord:
        return cls(fact.key, fact.text, vector, provider.model, provider.base_url.rstrip("/"))

    def matches(self, fact: Fact, provider: OllamaEmbeddings, dimension: int) -> bool:
        return (
            self.text == fact.text and self.model == provider.model
            and self.endpoint == provider.base_url.rstrip("/") and len(self.embedding) == dimension
        )

    def to_dict(self) -> JsonObject:
        return {
            "id": self.id, "text": self.text, "embedding": list(self.embedding),
            "meta": {"model": self.model, "endpoint": self.endpoint},
        }


class VectorStore:
    def __init__(self, directory: Path) -> None:
        self.path = directory / "vectors.json"

    def _parse(self, raw: JsonValue) -> dict[str, VectorRecord]:
        if not isinstance(raw, list):
            raise CorruptDataError(f"{self.path} must contain a JSON array")
        records: dict[str, VectorRecord] = {}
        for entry in raw:
            record = VectorRecord.from_dict(entry)
            if record.id in records:
                raise CorruptDataError(f"Duplicate vector ID {record.id!r} in {self.path}")
            records[record.id] = record
        return records

    def all(self) -> dict[str, VectorRecord]:
        return self._parse(ensure_json(self.path, []))

    def forget(self, key: str) -> None:
        ensure_json(self.path, [])

        def remove(raw: JsonValue) -> JsonValue:
            records = self._parse(raw)
            records.pop(key, None)
            return [record.to_dict() for record in records.values()]

        update_json(self.path, remove)

    def upsert(self, records: list[VectorRecord]) -> None:
        if not records:
            return
        ensure_json(self.path, [])

        def merge(raw: JsonValue) -> JsonValue:
            existing = self._parse(raw)
            existing.update({record.id: record for record in records})
            return [record.to_dict() for record in existing.values()]

        update_json(self.path, merge)


@dataclass(frozen=True, slots=True)
class MemoryHit:
    fact: Fact
    score: float
    method: str

    def to_dict(self) -> JsonObject:
        return {**self.fact.to_dict(), "score": self.score, "method": self.method}


@dataclass(frozen=True, slots=True)
class MemoryResults:
    hits: tuple[MemoryHit, ...] = ()
    warning: str | None = None


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold())) - _STOPWORDS


def _keyword_score(query: set[str], fact: Fact) -> float:
    return len(query & _tokens(fact.text)) / len(query) if query else 0.0


def _rank(hits: list[MemoryHit]) -> list[MemoryHit]:
    return sorted(hits, key=lambda hit: (-hit.score, -(hit.fact.timestamp or 0), hit.fact.key))


def _cosine_scores(query: list[float], vectors: list[list[float]]) -> list[float]:
    if not vectors:
        return []
    matrix = np.asarray(vectors, dtype=np.float64)
    target = np.asarray(query, dtype=np.float64)
    # Scale before taking norms so even very large finite values remain stable.
    matrix /= np.max(np.abs(matrix), axis=1, keepdims=True)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    target /= np.max(np.abs(target))
    target /= np.linalg.norm(target)
    return np.clip(matrix @ target, -1.0, 1.0).tolist()


class Memory:
    def __init__(self, config: Config, *, embeddings: OllamaEmbeddings | None = None) -> None:
        self.facts = FactStore(config.memory_dir)
        self.vectors = VectorStore(config.memory_dir)
        self.embeddings = embeddings if embeddings is not None else OllamaEmbeddings.from_config(config)

    def reconcile_completed(self, store: PlanStore) -> None:
        """Backfill old plans and repair a crash between completion and memory persistence."""
        from forge.planner.schema import PlanStatus

        known = self.facts.all()
        for path in store.directory.glob("*.json"):
            existing = known.get(f"{SUMMARY_PREFIX}{path.stem}")
            if existing is not None and existing.source_plan_id == path.stem:
                continue
            try:
                plan = store.load(path.stem)
            except StorageError as exc:
                _logger.warning("Could not recover memory for %s: %s", path.stem, exc)
                continue
            if plan.status is PlanStatus.DONE:
                self.facts.remember_plan(plan)

    def _deadline(self, timeout: float | None) -> float:
        budget = self.embeddings.timeout if timeout is None else min(self.embeddings.timeout, timeout)
        return time.monotonic() + budget

    def _embed(self, texts: list[str], deadline: float) -> list[list[float]]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LLMConnectionError("Memory embedding time budget exhausted")
        return self.embeddings.embed(texts, timeout=remaining)

    def store(
        self, key: str, value: JsonValue, *, source_plan_id: str | None = None,
        timeout: float | None = None,
    ) -> tuple[Fact, str | None]:
        validate_fact_key(key)
        fact = self.facts.put(key, value, source_plan_id=source_plan_id)
        try:
            previous = self.vectors.all().get(fact.key)
            if previous is not None and previous.matches(fact, self.embeddings, len(previous.embedding)):
                return fact, None
            vector = self._embed([fact.text], self._deadline(timeout))[0]
            self.vectors.upsert([VectorRecord.for_fact(fact, vector, self.embeddings)])
        except (LLMError, StorageError) as exc:
            # Authoritative facts survive even if the derived index is unavailable.
            return fact, f"Fact saved; vector indexing will be retried on search. {exc}"
        return fact, None

    def search(
        self, query: str, *, top_k: int = DEFAULT_TOP_K, timeout: float | None = None,
    ) -> MemoryResults:
        if not isinstance(query, str) or not query.strip():
            raise ToolValidationError("Memory query must be a non-empty string")
        if type(top_k) is not int or not 1 <= top_k <= MAX_TOP_K:
            raise ToolValidationError(f"Memory top_k must be between 1 and {MAX_TOP_K}")
        facts = self.facts.all()
        if not facts:
            return MemoryResults()
        query = query[:MAX_EMBED_TEXT]
        tokens = _tokens(query)
        keywords = {
            key: MemoryHit(fact, _keyword_score(tokens, fact), "keyword")
            for key, fact in facts.items()
        }

        def keyword_hits(exclude: set[str]) -> list[MemoryHit]:
            return _rank([hit for key, hit in keywords.items() if key not in exclude and hit.score > 0])

        deadline = self._deadline(timeout)
        try:
            records = self.vectors.all()
            query_vector = self._embed([query], deadline)[0]
        except (StorageError, LLMError) as exc:
            return MemoryResults(tuple(keyword_hits(set())[:top_k]), f"Using keyword memory search: {exc}")

        dimension = len(query_vector)
        ready = {
            key: record for key, record in records.items()
            if key in facts and record.matches(facts[key], self.embeddings, dimension)
        }
        missing = sorted(
            (fact for key, fact in facts.items() if key not in ready),
            key=lambda fact: (-keywords[fact.key].score, -(fact.timestamp or 0), fact.key),
        )
        warning = None
        batch = missing[:INDEX_BATCH_SIZE]
        if batch:
            try:
                vectors = self._embed([fact.text for fact in batch], deadline)
                if any(len(vector) != dimension for vector in vectors):
                    raise LLMResponseError("Fact embeddings do not match the query dimension")
                new_records = [
                    VectorRecord.for_fact(fact, vector, self.embeddings)
                    for fact, vector in zip(batch, vectors, strict=True)
                ]
                self.vectors.upsert(new_records)
                ready.update({record.id: record for record in new_records})
            except (StorageError, LLMError) as exc:
                warning = f"Some facts could not be indexed: {exc}"
        if warning is None and len(ready) < len(facts):
            warning = "Some facts are still awaiting vector indexing; using keyword matches for those facts."

        keys = list(ready)
        similarities = _cosine_scores(query_vector, [ready[key].embedding for key in keys])
        semantic = _rank([
            MemoryHit(facts[key], score, "semantic")
            for key, score in zip(keys, similarities, strict=True) if score > 0
        ])
        hits = semantic + keyword_hits(set(ready))
        return MemoryResults(tuple(hits[:top_k]), warning)
