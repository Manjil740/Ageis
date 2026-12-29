"""Optional OpenAI-compatible chat completion adapter."""

from __future__ import annotations

from dataclasses import dataclass, field

from forge.errors import LLMHTTPError, LLMResponseError
from forge.llm.base import DEFAULT_MAX_TOKENS, HTTPPost, compatible_post, request_json, validate_completion_request
from forge.storage import JsonObject


@dataclass(frozen=True, slots=True)
class OpenAICompatibleProvider:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)
    timeout: float = 120.0
    post: HTTPPost = field(default=compatible_post, repr=False)

    def complete(
        self,
        system: str,
        user: str,
        json_mode: bool = False,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> str:
        validate_completion_request(system, user, max_tokens)
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: JsonObject = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            response = request_json(
                self.post,
                f"{self.base_url.rstrip('/')}/chat/completions",
                payload,
                headers=headers,
                timeout=self.timeout,
                provider_name="OpenAI-compatible provider",
                connection_help="Check FORGE_LLM_URL and the provider service.",
            )
        except LLMHTTPError as exc:
            if exc.status_code in {401, 403}:
                raise LLMHTTPError(
                    exc.status_code, f"{exc}. Check FORGE_LLM_API_KEY and model access."
                ) from exc
            raise
        choices = response.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMResponseError("OpenAI-compatible response is missing choices[0]")
        message = choices[0].get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise LLMResponseError("OpenAI-compatible response is missing choices[0].message.content text")
        return content
