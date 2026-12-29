"""Ollama's local chat completion adapter."""

from __future__ import annotations

from dataclasses import dataclass, field

from forge.errors import LLMHTTPError, LLMResponseError
from forge.llm.base import DEFAULT_MAX_TOKENS, HTTPPost, direct_post, request_json, validate_completion_request
from forge.storage import JsonObject


@dataclass(frozen=True, slots=True)
class OllamaProvider:
    base_url: str
    model: str
    timeout: float = 120.0
    post: HTTPPost = field(default=direct_post, repr=False)
    context_tokens: int | None = None
    threads: int = 0
    keep_alive_seconds: int | None = None
    response_schema: JsonObject | None = None

    def complete(
        self,
        system: str,
        user: str,
        json_mode: bool = False,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> str:
        validate_completion_request(system, user, max_tokens)
        options: JsonObject = {"num_predict": max_tokens}
        if self.context_tokens is not None:
            options["num_ctx"] = self.context_tokens
        if self.threads > 0:
            options["num_thread"] = self.threads
        payload: JsonObject = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "options": options,
        }
        if json_mode:
            payload["format"] = self.response_schema if self.response_schema is not None else "json"
        if self.keep_alive_seconds is not None:
            payload["keep_alive"] = self.keep_alive_seconds
        try:
            response = request_json(
                self.post,
                f"{self.base_url.rstrip('/')}/api/chat",
                payload,
                headers={"Content-Type": "application/json"},
                timeout=self.timeout,
                provider_name="Ollama",
                connection_help=f"Start Ollama with ollama serve and run ollama pull {self.model}.",
                timeout_help=(
                    f"Confirm ollama serve is running and ollama pull {self.model} completed. "
                    "If the CPU is slow, raise FORGE_LLM_TIMEOUT or select the tiny setup profile."
                ),
            )
        except LLMHTTPError as exc:
            if exc.status_code == 404:
                raise LLMHTTPError(
                    exc.status_code, f"{exc}. Check the endpoint and run ollama pull {self.model}."
                ) from exc
            raise

        message = response.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise LLMResponseError("Ollama response is missing message.content text")
        return content
