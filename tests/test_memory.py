from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path

import pytest
import requests

from forge.config import Config
from forge.errors import CorruptDataError, LLMConnectionError, LLMHTTPError, LLMResponseError, ToolValidationError
from forge.llm.router import LLMRouter
from forge.memory.embeddings import OllamaEmbeddings
from forge.memory.facts import FactStore, SUMMARY_PREFIX
from forge.memory.search import INDEX_BATCH_SIZE, Memory, VectorRecord, VectorStore
from forge.planner.decomposer import Decomposer
from forge.planner.schema import Plan, PlanStatus, Step
from forge.service import PlanService
from forge.shield.classifier import Risk
from forge.shield.consent import ConsentManager
from forge.storage import read_json, write_json
from forge.tools.registry import build_registry
from forge.tools.types import ToolContext
from tests.fake_host import FakeHost, HTTPReply
from tests.test_shield import RecordingPrompt


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(data_dir=tmp_path / "data", llm_threads=2, max_replans=0)


def _reply(*vectors: list[float]) -> HTTPReply:
    return HTTPReply({"embeddings": list(vectors)})


def _memory(config: Config, host: FakeHost, *, model: str | None = None) -> Memory:
    provider = replace(OllamaEmbeddings.from_config(config), post=host.post)
    if model is not None:
        provider = replace(provider, model=model)
    return Memory(config, embeddings=provider)


def test_facts_preserve_legacy_values_and_record_provenance(config: Config) -> None:
    store = FactStore(config.memory_dir)
    write_json(store.path, {"language": "Python", "old_object": {"version": 1, "value": "legacy"}})
    legacy = store.all()
    assert legacy["language"].timestamp is None
    assert legacy["old_object"].value == {"version": 1, "value": "legacy"}
    saved = store.put("language", "Python", source_plan_id="plan_a", timestamp=100)
    assert saved.timestamp == 100 and saved.source_plan_id == "plan_a"
    assert store.put("language", "Python", source_plan_id="plan_a", timestamp=200) == saved
    assert FactStore(config.memory_dir).all()["language"] == saved
    assert read_json(store.path)["old_object"] == legacy["old_object"].value
    assert store.put("language", "Rust", source_plan_id="plan_b", timestamp=300).timestamp == 300


def test_fact_value_types_and_invalid_data(config: Config) -> None:
    store = FactStore(config.memory_dir)
    store.put("option", 1, timestamp=1)
    updated = store.put("option", True, timestamp=2)
    assert updated.value is True and updated.timestamp == 2
    store.put("empty", None)
    with pytest.raises(ToolValidationError, match="valid JSON"):
        store.put("bad", float("nan"))
    with pytest.raises(ToolValidationError, match="Memory key"):
        store.put("   ", "blank")
    write_json(store.path, {"broken": {"_forge_fact_version": 99, "value": "x"}})
    with pytest.raises(CorruptDataError, match="Invalid fact record"):
        store.all()


def test_concurrent_fact_and_vector_writes_keep_independent_entries(config: Config) -> None:
    facts = FactStore(config.memory_dir)
    vectors = VectorStore(config.memory_dir)

    def write(index: int) -> None:
        key = f"fact-{index}"
        fact = facts.put(key, index, source_plan_id="plan_concurrent")
        vectors.upsert([VectorRecord(key, fact.text, [1.0, float(index)], "model", "http://localhost")])

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(write, range(20)))
    saved_facts, saved_vectors = facts.all(), vectors.all()
    assert len(saved_facts) == len(saved_vectors) == 20
    assert all(saved_facts[key].text == vector.text for key, vector in saved_vectors.items())


def test_embedding_adapter_uses_selected_ollama_model_and_batch(config: Config) -> None:
    external = replace(config, llm_provider="openai_compat", ollama_url="http://localhost:11435")
    host = FakeHost(post_responses=[_reply([1, 0], [0, 1])])
    provider = _memory(external, host).embeddings
    assert provider.embed(["first", "second"], timeout=1) == [[1.0, 0.0], [0.0, 1.0]]
    request = host.post_requests[0]
    assert request.url == "http://localhost:11435/api/embed"
    assert request.payload["model"] == "nomic-embed-text"
    assert request.payload["input"] == ["first", "second"]
    assert request.payload["options"] == {"num_thread": 2}
    assert request.timeout == 1


@pytest.mark.parametrize("body", [
    {}, {"embeddings": []}, {"embeddings": [[0, 0]]},
    {"embeddings": [[True, 1]]}, {"embeddings": [["1", 2]]},
    {"embeddings": [[1], [2]]},
])
def test_invalid_embedding_responses_rejected(config: Config, body: dict) -> None:
    provider = _memory(config, FakeHost(post_responses=[HTTPReply(body)])).embeddings
    with pytest.raises(LLMResponseError):
        provider.embed(["one"])


def test_embedding_dimension_and_connection_errors_are_readable(config: Config) -> None:
    host = FakeHost(post_responses=[
        _reply([1], [1, 2]), HTTPReply({"error": "model not found"}, 404),
        requests.exceptions.Timeout("slow"), HTTPReply(raw='{"embeddings":[[1e400]]}'),
    ])
    provider = _memory(config, host).embeddings
    with pytest.raises(LLMResponseError, match="dimensions"):
        provider.embed(["one", "two"])
    with pytest.raises(LLMHTTPError, match="ollama pull nomic-embed-text"):
        provider.embed(["one"])
    with pytest.raises(LLMConnectionError, match="ollama serve"):
        provider.embed(["one"])
    with pytest.raises(LLMResponseError, match="non-finite"):
        provider.embed(["one"])


def test_search_ranks_cosine_persists_vectors_and_reuses_them(config: Config) -> None:
    host = FakeHost(post_responses=[_reply([10, 0]), _reply([1, 1]), _reply([-5, 0]), _reply([1, 0])])
    memory = _memory(config, host)
    memory.store("flask", "Flask API", source_plan_id="plan_a")
    memory.store("python", "Python development", source_plan_id="plan_b")
    memory.store("unrelated", "Something different")
    # Identical fact and provenance do not trigger another embedding request.
    memory.store("flask", "Flask API", source_plan_id="plan_a")
    reopened = _memory(config, host)
    results = reopened.search("web server", top_k=3)
    assert [hit.fact.key for hit in results.hits] == ["flask", "python"]
    assert results.hits[0].score == pytest.approx(1)
    assert results.hits[1].score == pytest.approx(2**-0.5)
    assert results.hits[0].fact.source_plan_id == "plan_a"
    assert all(hit.method == "semantic" for hit in results.hits)
    assert results.warning is None and len(host.post_requests) == 4
    persisted = read_json(memory.vectors.path)
    assert persisted[0]["meta"]["model"] == config.model_embed
    assert persisted[0]["id"] == "flask"


def test_changed_facts_and_model_dimensions_reindex(config: Config) -> None:
    host = FakeHost(post_responses=[_reply([1, 0]), _reply([0, 1]), _reply([0, 1])])
    memory = _memory(config, host)
    memory.store("language", "Python")
    # Simulate a write interrupted before indexing, leaving an older vector.
    memory.facts.put("language", "Rust")
    assert memory.search("Rust").hits[0].fact.value == "Rust"
    assert memory.vectors.all()["language"].text.endswith("Rust")
    replacement = FakeHost(post_responses=[_reply([1, 0, 0]), _reply([1, 0, 0])])
    changed = _memory(config, replacement, model="new-embedding-model")
    assert changed.search("language").hits[0].score == pytest.approx(1)
    new_record = changed.vectors.all()["language"]
    assert new_record.model == "new-embedding-model" and len(new_record.embedding) == 3


def test_same_model_dimension_change_reindexes(config: Config) -> None:
    host = FakeHost(post_responses=[_reply([1, 0]), _reply([1, 1, 0]), _reply([1, 1, 0])])
    memory = _memory(config, host)
    memory.store("language", "Python")
    assert memory.search("Python").hits[0].score == pytest.approx(1)
    assert len(memory.vectors.all()["language"].embedding) == 3


def test_unavailable_embeddings_preserve_facts_and_use_keyword_search(config: Config) -> None:
    host = FakeHost(post_responses=[
        requests.exceptions.ConnectionError("offline"), requests.exceptions.Timeout("slow"),
    ])
    memory = _memory(config, host)
    fact, warning = memory.store("framework", "Flask API", source_plan_id="plan_a")
    assert "Fact saved" in warning and memory.facts.all()["framework"] == fact
    assert memory.vectors.all() == {}
    results = memory.search("Flask")
    assert results.hits[0].method == "keyword"
    assert results.warning and "keyword" in results.warning
    assert results.hits[0].fact.source_plan_id == "plan_a"


def test_empty_memory_never_calls_ollama(config: Config) -> None:
    host = FakeHost()
    memory = _memory(config, host)
    assert memory.search("fresh workspace").hits == ()
    assert not host.post_requests
    with pytest.raises(ToolValidationError):
        memory.search(" ")
    with pytest.raises(ToolValidationError):
        memory.search("query", top_k=0)


def test_corrupt_index_is_preserved_and_keyword_fallback_works(config: Config) -> None:
    host = FakeHost()
    memory = _memory(config, host)
    memory.facts.put("language", "Python")
    broken = [{"id": "language", "text": "Python", "embedding": [0, 0], "meta": {}}]
    write_json(memory.vectors.path, broken)
    result = memory.search("Python")
    assert result.hits[0].method == "keyword"
    assert "Invalid saved embedding" in result.warning
    assert read_json(memory.vectors.path) == broken
    assert host.post_requests == []


def test_lazy_indexing_is_bounded_and_prioritizes_keyword_matches(config: Config) -> None:
    host = FakeHost(post_responses=[_reply([1, 0]), _reply(*([[1, 0]] * INDEX_BATCH_SIZE))])
    memory = _memory(config, host)
    for index in range(INDEX_BATCH_SIZE + 2):
        memory.facts.put(f"fact{index}", "unrelated", timestamp=float(index))
    memory.facts.put("important", "Firefox browser", timestamp=0)
    result = memory.search("Firefox", top_k=4)
    assert result.warning and len(memory.vectors.all()) == INDEX_BATCH_SIZE
    assert host.post_requests[1].payload["input"][0] == "important: Firefox browser"
    assert len(result.hits) == 4


def test_memory_tools_require_consent_and_return_provenance(config: Config, tmp_path: Path) -> None:
    registry = build_registry()
    host = FakeHost(post_responses=[_reply([1, 0]), _reply([1, 0])])
    memory = _memory(config, host)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    context = ToolContext(workspace, config, "plan_memory", memory=memory)
    denied = RecordingPrompt(False)
    consent = ConsentManager(config, yes=True, prompt=denied)
    assert registry.get("memory_store").risk is Risk.HIGH
    assert registry.get("memory_search").risk is Risk.LOW
    blocked = registry.dispatch("memory_store", {"key": "language", "value": {"name": "Python"}}, context, consent=consent)
    assert not blocked.ok and blocked.meta["code"] == "consent_denied"
    assert not host.post_requests
    accepted = RecordingPrompt(True)
    consent = ConsentManager(config, yes=True, prompt=accepted)
    stored = registry.dispatch("memory_store", {"key": "language", "value": {"name": "Python"}}, context, consent=consent)
    assert stored.ok and stored.meta["indexed"] is True
    assert stored.data["source_plan_id"] == "plan_memory"
    searched = registry.dispatch("memory_search", {"query": "Python", "top_k": 1}, context, consent=consent)
    assert searched.ok and searched.data[0]["value"] == {"name": "Python"}
    rejected = registry.dispatch("memory_store", {"key": "plan_summary:plan_other", "value": "Invented"}, context, consent=consent)
    assert not rejected.ok and rejected.meta["code"] == "invalid_arguments"
    assert [request.tool for request in accepted.requests] == ["memory_store"]
    with pytest.raises(ToolValidationError, match="reserved"):
        memory.store("plan_summary:plan_other", "Invented project")


def test_completed_plan_is_remembered_and_retrieved_in_next_goal(config: Config, tmp_path: Path) -> None:
    planner = FakeHost(completions=[
        json.dumps({"steps": [{"id": "s1", "title": "Create Flask API source", "tool": "write_file",
            "args": {"path": "app.py", "content": "print('API')\n"},
            "verify": {"kind": "file_exists", "path": "app.py"}}]}),
        json.dumps({"steps": [{"id": "s1", "title": "Inspect API", "tool": "status"}]}),
    ])
    embedder = FakeHost(post_responses=[_reply([1, 0]), _reply([1, 0])])
    service = PlanService(config, router=LLMRouter(planner, FakeHost()), memory=_memory(config, embedder))
    first = service.create("Build a Flask API", tmp_path / "first")
    done = service.run(first.id, yes=True)
    assert done.status is PlanStatus.DONE
    key = f"{SUMMARY_PREFIX}{done.id}"
    fact = service.memory.facts.all()[key]
    assert fact.source_plan_id == done.id and fact.timestamp == done.finished_at
    assert fact.value["completed_steps"] == ["Create Flask API source"]
    assert not embedder.post_requests  # Completion need not wait for the embedding model.
    second = service.create("Extend the Flask API", tmp_path / "second")
    prompt = json.loads(planner.completion_requests[-1].user)
    assert prompt["context"]["facts"][key] == second.context.facts[key] == fact.value
    assert service.memory.vectors.all()[key].id == key
    assert service.store.load(second.id).facts[key] == fact.value
    assert service.resume(done.id).status is PlanStatus.DONE
    assert service.memory.facts.all()[key] == fact


def test_reconcile_backfills_completed_plan_with_missing_summary(config: Config, tmp_path: Path) -> None:
    host = FakeHost()
    service = PlanService(config, router=LLMRouter(host, host), memory=_memory(config, host))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    ready = service.store.create(Plan(
        "plan_crash_gap", "Build API", workspace, [Step("s1", "Inspect", tool="status")],
        status=PlanStatus.READY,
    ))
    done = service.run(ready.id, yes=True)
    key = f"{SUMMARY_PREFIX}{done.id}"
    write_json(service.memory.facts.path, {})
    # Also leave an incomplete plan in the store.
    service.store.create(Plan(
        "plan_unfinished", "Unfinished", workspace, [Step("s1", "Inspect", tool="status")],
        status=PlanStatus.READY,
    ))
    service.memory.reconcile_completed(service.store)
    facts = service.memory.facts.all()
    assert set(facts) == {key}
    assert facts[key].timestamp == done.finished_at
    assert not host.post_requests


def test_current_context_overrides_retrieved_memory(config: Config, tmp_path: Path) -> None:
    host = FakeHost(post_responses=[_reply([1, 0]), _reply([1, 0])])
    memory = _memory(config, host)
    memory.store("language", "Python")
    planner = FakeHost(completions=[json.dumps({"steps": [{"id": "s1", "title": "Inspect", "tool": "status"}]})])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    plan = Decomposer(
        config, LLMRouter(planner, FakeHost()), build_registry(), memory=memory,
    ).decompose("Choose language", workspace, facts={"language": "Rust"})
    assert plan.context.facts["language"] == plan.facts["language"] == "Rust"
