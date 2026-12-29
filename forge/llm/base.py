"""Provider and HTTP transport contracts."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol

import requests

from forge.errors import LLMConnectionError, LLMHTTPError, LLMResponseError
from forge.storage import JsonObject


DEFAULT_MAX_TOKENS = 4096


class Provider(Protocol):
    def complete(
        self,
        system: str,
        user: str,
        json_mode: bool = False,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> str: ...


class HTTPPost(Protocol):
    def __call__(
        self, url: str, *, json: JsonObject, headers: Mapping[str, str], timeout: float
    ) -> requests.Response: ...


def direct_post(
    url: str, *, json: JsonObject, headers: Mapping[str, str], timeout: float
) -> requests.Response:
    """Use a direct connection for Ollama, independent of proxy environment variables."""
    with requests.Session() as session:
        session.trust_env = False
        return session.post(url, json=json, headers=dict(headers), timeout=timeout, allow_redirects=False)


def compatible_post(
    url: str, *, json: JsonObject, headers: Mapping[str, str], timeout: float
) -> requests.Response:
    return requests.post(url, json=json, headers=dict(headers), timeout=timeout, allow_redirects=False)


def _error_detail(response: requests.Response) -> str:
    try:
        value = response.json()
        if isinstance(value, dict):
            error = value.get("error")
            if isinstance(error, dict):
                error = error.get("message")
            if isinstance(error, str) and error.strip():
                return error.strip()[:1000]
    except ValueError:
        pass
    detail = response.text.strip()
    return detail[:1000] if detail else str(response.reason or "Request failed")


def request_json(
    post: HTTPPost,
    url: str,
    payload: JsonObject,
    *,
    headers: Mapping[str, str],
    timeout: float,
    provider_name: str,
    connection_help: str,
    timeout_help: str | None = None,
) -> JsonObject:
    def redact(message: str) -> str:
        authorization = headers.get("Authorization", "")
        secret = authorization.removeprefix("Bearer ")
        return message.replace(secret, "[redacted]") if secret else message

    try:
        response = post(url, json=payload, headers=headers, timeout=timeout)
    except requests.exceptions.Timeout as exc:
        raise LLMConnectionError(
            f"{provider_name} timed out after {timeout:g}s at {url}. {timeout_help or connection_help}"
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise LLMConnectionError(
            f"Cannot reach {provider_name} at {url}: {redact(str(exc))}. {connection_help}"
        ) from exc

    if not 200 <= response.status_code < 300:
        raise LLMHTTPError(
            response.status_code,
            f"{provider_name} returned HTTP {response.status_code}: {redact(_error_detail(response))}",
        )
    try:
        value = response.json()
    except ValueError as exc:
        raise LLMResponseError(f"{provider_name} returned invalid HTTP JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise LLMResponseError(f"{provider_name} response must be a JSON object")
    return value


def validate_completion_request(system: str, user: str, max_tokens: int) -> None:
    if not isinstance(system, str) or not isinstance(user, str):
        raise ValueError("System and user messages must be strings")
    if type(max_tokens) is not int or max_tokens < 1:
        raise ValueError("max_tokens must be a positive integer")
