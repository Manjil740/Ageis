"""Deterministic substitutes for external services used in the tests."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
import json as json_module

import requests

from forge.llm.base import DEFAULT_MAX_TOKENS
from forge.storage import JsonObject, JsonValue


@dataclass(slots=True)
class HostRequest:
    url: str
    timeout: float
    headers: dict[str, str]


@dataclass(slots=True)
class PostRequest:
    url: str
    payload: JsonObject
    timeout: float
    headers: dict[str, str]


@dataclass(slots=True)
class HTTPReply:
    body: JsonValue = None
    status_code: int = 200
    raw: str | None = None

    def as_response(self, url: str) -> requests.Response:
        response = requests.Response()
        response.status_code = self.status_code
        response.url = url
        response.encoding = "utf-8"
        response._content = (
            self.raw if self.raw is not None else json_module.dumps(self.body)
        ).encode("utf-8")
        return response


@dataclass(slots=True)
class CompletionRequest:
    system: str
    user: str
    json_mode: bool
    max_tokens: int


@dataclass(slots=True)
class FakeHost:
    """Serve scripted HTTP and LLM responses without opening a socket."""

    responses: dict[str, JsonObject | Exception] = field(default_factory=dict)
    requests: list[HostRequest] = field(default_factory=list)
    post_responses: list[HTTPReply | Exception] = field(default_factory=list)
    post_requests: list[PostRequest] = field(default_factory=list)
    completions: list[str | Exception] = field(default_factory=list)
    completion_requests: list[CompletionRequest] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)

    def write_text(self, path: str, content: str) -> None:
        self.files[path] = content

    def read_text(self, path: str) -> str:
        if path not in self.files:
            raise FileNotFoundError(path)
        return self.files[path]

    def get_json(
        self, url: str, timeout: float, headers: Mapping[str, str] | None = None
    ) -> JsonObject:
        self.requests.append(HostRequest(url, timeout, dict(headers or {})))
        if url not in self.responses:
            raise AssertionError(f"Unscripted HTTP request: {url}")
        result = self.responses[url]
        if isinstance(result, Exception):
            raise result
        return deepcopy(result)

    def post(
        self, url: str, *, json: JsonObject, headers: Mapping[str, str], timeout: float
    ) -> requests.Response:
        self.post_requests.append(PostRequest(url, deepcopy(json), timeout, dict(headers)))
        if not self.post_responses:
            raise AssertionError(f"Unscripted HTTP POST: {url}")
        result = self.post_responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result.as_response(url)

    def complete(
        self, system: str, user: str, json_mode: bool = False, max_tokens: int = DEFAULT_MAX_TOKENS
    ) -> str:
        self.completion_requests.append(CompletionRequest(system, user, json_mode, max_tokens))
        if not self.completions:
            raise AssertionError("Unscripted LLM completion")
        result = self.completions.pop(0)
        if isinstance(result, Exception):
            raise result
        return result
