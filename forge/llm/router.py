"""Route planning and lightweight tasks to their configured models."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from forge.config import Config
from forge.errors import ConfigError
from forge.llm.base import DEFAULT_MAX_TOKENS, HTTPPost, Provider, compatible_post, direct_post
from forge.llm.ollama import OllamaProvider
from forge.llm.openai_compat import OpenAICompatibleProvider


class TaskType(StrEnum):
    DECOMPOSE = "decompose"
    REPLAN = "replan"
    ARG_FILL = "arg_fill"
    VERIFY = "verify"
    THINK = "think"


@dataclass(frozen=True, slots=True)
class LLMRouter:
    plan: Provider
    fast: Provider

    def provider_for(self, task: TaskType | str) -> Provider:
        task_type = TaskType(task)
        return self.plan if task_type in {TaskType.DECOMPOSE, TaskType.REPLAN} else self.fast

    def complete(
        self,
        task: TaskType | str,
        system: str,
        user: str,
        json_mode: bool = False,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> str:
        return self.provider_for(task).complete(system, user, json_mode=json_mode, max_tokens=max_tokens)


def build_router(config: Config, *, post: HTTPPost | None = None) -> LLMRouter:
    timeout = config.llm_timeout or config.step_timeout
    def provider(model: str) -> Provider:
        if config.llm_provider == "ollama":
            return OllamaProvider(
                config.llm_url, model, timeout, post if post is not None else direct_post,
                context_tokens=config.llm_context_tokens, threads=config.llm_threads,
                keep_alive_seconds=config.llm_keep_alive_seconds,
            )
        if config.llm_provider == "openai_compat":
            return OpenAICompatibleProvider(
                config.llm_url, model, config.llm_api_key, timeout,
                post if post is not None else compatible_post,
            )
        raise ConfigError(f"Unsupported LLM provider: {config.llm_provider}")

    plan = provider(config.model_plan)
    fast = plan if config.model_fast == config.model_plan else provider(config.model_fast)
    return LLMRouter(plan, fast)
