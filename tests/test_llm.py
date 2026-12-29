from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests

from forge.config import Config
from forge.errors import (
    JSONModeError,
    LLMConnectionError,
    LLMHTTPError,
    LLMResponseError,
    ResponseValidationError,
)
from forge.llm.jsonmode import complete_json, complete_validated_json, parse_json
from forge.llm.ollama import OllamaProvider
from forge.llm.openai_compat import OpenAICompatibleProvider
from forge.llm.router import TaskType, build_router
from forge.storage import JsonValue
from tests.fake_host import FakeHost, HTTPReply


def test_ollama_request_and_json_mode() -> None:
    host = FakeHost(post_responses=[HTTPReply({"message": {"content": '{"ok":true}'}})])
    provider = OllamaProvider("http://localhost:11434/", "local-model", timeout=17, post=host.post)
    assert provider.complete("system", "user", json_mode=True, max_tokens=500) == '{"ok":true}'
    request = host.post_requests[0]
    assert request.url == "http://localhost:11434/api/chat"
    assert request.timeout == 17
    assert request.payload == {
        "model": "local-model",
        "messages": [{"role": "system", "content": "system"}, {"role": "user", "content": "user"}],
        "stream": False, "format": "json", "options": {"num_predict": 500},
    }
    assert "Authorization" not in request.headers


def test_ollama_non_json_completion() -> None:
    host = FakeHost(post_responses=[HTTPReply({"message": {"content": "plain response"}})])
    provider = OllamaProvider("http://localhost:11434", "model", post=host.post)
    assert provider.complete("s", "u") == "plain response"
    assert "format" not in host.post_requests[0].payload


@pytest.mark.parametrize(
    "error", [requests.exceptions.ConnectionError("refused"), requests.exceptions.Timeout("timeout")]
)
def test_ollama_connection_error_has_exact_recovery(error: Exception) -> None:
    host = FakeHost(post_responses=[error])
    provider = OllamaProvider("http://localhost:11434", "qwen2.5:7b-instruct", post=host.post)
    with pytest.raises(LLMConnectionError) as exc:
        provider.complete("s", "u")
    assert "ollama serve" in str(exc.value)
    assert "ollama pull qwen2.5:7b-instruct" in str(exc.value)


def test_ollama_missing_model() -> None:
    host = FakeHost(post_responses=[HTTPReply({"error": "model not found"}, status_code=404)])
    provider = OllamaProvider("http://localhost:11434", "missing", post=host.post)
    with pytest.raises(LLMHTTPError, match="ollama pull missing") as exc:
        provider.complete("s", "u")
    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    "reply",
    [
        HTTPReply(raw="not JSON"),
        HTTPReply([]),
        HTTPReply({"message": {"content": None}}),
        HTTPReply({"response": "wrong endpoint"}),
    ],
)
def test_ollama_invalid_response(reply: HTTPReply) -> None:
    host = FakeHost(post_responses=[reply])
    with pytest.raises(LLMResponseError):
        OllamaProvider("http://localhost:11434", "model", post=host.post).complete("s", "u")


@pytest.mark.parametrize("api_key", ["", "test-key"])
def test_openai_compatible_request(api_key: str) -> None:
    host = FakeHost(
        post_responses=[HTTPReply({"choices": [{"message": {"content": '{"answer":1}'}}]})]
    )
    provider = OpenAICompatibleProvider("http://localhost:8080/v1/", "model", api_key, post=host.post)
    assert provider.complete("s", "u", json_mode=True, max_tokens=123) == '{"answer":1}'
    request = host.post_requests[0]
    assert request.url == "http://localhost:8080/v1/chat/completions"
    assert request.payload == {
        "model": "model",
        "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
        "stream": False, "max_tokens": 123, "response_format": {"type": "json_object"},
    }
    assert request.headers.get("Authorization") == (f"Bearer {api_key}" if api_key else None)
    if api_key:
        assert api_key not in repr(provider)


def test_openai_compatible_auth_failure() -> None:
    host = FakeHost(post_responses=[HTTPReply({"error": {"message": "bad key"}}, status_code=401)])
    provider = OpenAICompatibleProvider("https://example.invalid/v1", "model", "bad", post=host.post)
    with pytest.raises(LLMHTTPError, match="FORGE_LLM_API_KEY"):
        provider.complete("s", "u")


def test_openai_invalid_completion() -> None:
    host = FakeHost(post_responses=[HTTPReply({"choices": []})])
    with pytest.raises(LLMResponseError):
        OpenAICompatibleProvider("https://example.invalid/v1", "model", post=host.post).complete("s", "u")


def test_router_selects_model_per_task(tmp_path: Path) -> None:
    host = FakeHost(
        post_responses=[HTTPReply({"message": {"content": "ok"}}) for _ in range(5)]
    )
    router = build_router(Config(model_plan="large", model_fast="small", data_dir=tmp_path), post=host.post)
    for task in (TaskType.DECOMPOSE, TaskType.REPLAN, TaskType.ARG_FILL, TaskType.VERIFY, TaskType.THINK):
        assert router.complete(task, "s", "u") == "ok"
    assert [request.payload["model"] for request in host.post_requests] == [
        "large", "large", "small", "small", "small"
    ]


def test_router_reuses_equal_models() -> None:
    router = build_router(Config(model_plan="same", model_fast="same"))
    assert router.provider_for(TaskType.DECOMPOSE) is router.provider_for(TaskType.ARG_FILL)


def test_router_applies_lightweight_ollama_runtime_limits() -> None:
    host = FakeHost(post_responses=[HTTPReply({"message": {"content": "ok"}})])
    config = Config(llm_context_tokens=4096, llm_timeout=240, llm_threads=3, llm_keep_alive_seconds=30)
    router = build_router(config, post=host.post)
    assert router.complete(TaskType.ARG_FILL, "s", "u", max_tokens=32) == "ok"
    request = host.post_requests[0]
    assert request.timeout == 240
    assert request.payload["options"] == {"num_predict": 32, "num_ctx": 4096, "num_thread": 3}
    assert request.payload["keep_alive"] == 30


def test_router_builds_optional_compatible_provider() -> None:
    host = FakeHost(post_responses=[HTTPReply({"choices": [{"message": {"content": "ok"}}]})])
    config = Config(
        llm_provider="openai_compat", llm_url="http://localhost:8080/v1",
        model_fast="fast", llm_api_key="key", step_timeout=31,
    )
    router = build_router(config, post=host.post)
    assert router.complete("verify", "s", "u") == "ok"
    assert host.post_requests[0].payload["model"] == "fast"
    assert host.post_requests[0].timeout == 31


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"x": 1}', {"x": 1}),
        (" \ufeff {\"x\": [true, null]} ", {"x": [True, None]}),
        ("Here is the result:\n{\"x\": \"braces } and [ in string\"}\nDone.", {"x": "braces } and [ in string"}),
        ("Here you go:\n\u0060\u0060\u0060json\n{\"x\": 1}\n\u0060\u0060\u0060\n", {"x": 1}),
        ("Output: [1, {\"x\": 2}]", [1, {"x": 2}]),
    ],
)
def test_json_extraction(text: str, expected: JsonValue) -> None:
    assert parse_json(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "no JSON",
        '{"x": {"valid": 1}',
        '{"x":1,"x":2}',
        '{"x":NaN}',
        '{"x":1e999}',
        '{"x":1}}',
        '{"x":1} {"y":2}',
        'First {"x":1}. Second {"y":2}.',
        "\u0060\u0060\u0060json\n{\"x\":1}\n\u0060\u0060\u0060\n\u0060\u0060\u0060json\n{\"y\":2}\n\u0060\u0060\u0060",
        "\u0060\u0060\u0060json\n{\"x\":1}\n\u0060\u0060\u0060\n{\"y\":2}",
    ],
)
def test_json_rejects_malformed_or_ambiguous_output(text: str) -> None:
    with pytest.raises(JSONModeError):
        parse_json(text)


def test_json_repair_then_final_retry() -> None:
    host = FakeHost(completions=["not JSON", '{"broken":', '{"ok":true}'])
    assert complete_json(host, "s", "original task", max_tokens=321) == {"ok": True}
    first, second, third = host.completion_requests
    assert first.user == "original task"
    assert "Validation error:" in second.user
    assert "Repair the previous output" in second.user
    assert "Return ONLY valid JSON" in third.user
    assert all(request.json_mode and request.max_tokens == 321 for request in host.completion_requests)


def test_schema_validation_uses_same_three_attempt_budget() -> None:
    host = FakeHost(completions=['{"count":"wrong"}', '{"count":5}'])

    def validate(value: JsonValue) -> int:
        if not isinstance(value, dict) or type(value.get("count")) is not int:
            raise ResponseValidationError("count must be an integer")
        return value["count"]

    assert complete_validated_json(host, "s", "u", validate) == 5
    assert "count must be an integer" in host.completion_requests[1].user


def test_json_attempts_exhausted() -> None:
    host = FakeHost(completions=["a", "b", "c", '{"should_not_run":true}'])
    with pytest.raises(JSONModeError, match="after 3 attempts"):
        complete_json(host, "s", "u")
    assert len(host.completion_requests) == 3
    assert len(host.completions) == 1


def test_connection_errors_are_not_json_retried() -> None:
    host = FakeHost(completions=[LLMConnectionError("offline"), json.dumps({"ok": True})])
    with pytest.raises(LLMConnectionError, match="offline"):
        complete_json(host, "s", "u")
    assert len(host.completion_requests) == 1
