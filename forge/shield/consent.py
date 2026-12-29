"""Human approval and durable per-plan medium-risk allowlists."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import re
from threading import RLock
import unicodedata

from forge.config import Config
from forge.errors import CorruptDataError, PolicyViolationError
from forge.i18n import tr
from forge.shield.classifier import Risk
from forge.storage import JsonObject, JsonValue, ensure_json, update_json


@dataclass(frozen=True, slots=True)
class ConsentRequest:
    plan_id: str | None
    tool: str
    risk: Risk
    arguments: JsonObject
    preview: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "risk", Risk(self.risk))


ConsentPrompt = Callable[[ConsentRequest], bool]
_PLAN_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _terminal_text(text: str) -> str:
    return "".join(
        character.encode("unicode_escape").decode("ascii")
        if unicodedata.category(character) in {"Cc", "Cf"} and character not in "\n\t"
        else character
        for character in text
    )


def console_prompt(request: ConsentRequest, *, read: Callable[[str], str] | None = None, language: str = "en") -> bool:
    scope = f" (plan {request.plan_id})" if request.plan_id else ""
    if language == "en":
        print(f"\nForge requests {request.risk.value}-risk approval: {request.tool}{scope}")
    else:
        print(f"\n{tr(language, 'Permission required')} — {request.risk.value}: {request.tool}{scope}")
    print(_terminal_text(json.dumps(request.arguments, ensure_ascii=False, indent=2)))
    if request.preview:
        print(_terminal_text(tr(language, request.preview)))
    try:
        reader = read if read is not None else input
        prompt = "Allow this action? [y/N] " if language == "en" else tr(language, "Allow") + "? [y/N] "
        return reader(prompt).strip().casefold() in {"y", "yes", "हो", "हुन्छ", "हाँ", "हा", "是", "sí", "si", "oui", "sì"}
    except (EOFError, KeyboardInterrupt, OSError):
        return False


class ConsentManager:
    def __init__(
        self,
        config: Config,
        *,
        yes: bool = False,
        prompt: ConsentPrompt = console_prompt,
    ) -> None:
        self._data_dir = config.data_dir
        self._auto_approve_low = config.auto_approve_low
        self._yes = yes
        self._prompt = prompt
        self._lock = RLock()

    def _approval_path(self, plan_id: str) -> Path:
        if not _PLAN_ID.fullmatch(plan_id):
            raise PolicyViolationError(f"Invalid plan ID for consent storage: {plan_id!r}")
        return self._data_dir / "approvals" / f"{plan_id}.json"

    @staticmethod
    def _approval_tools(value: JsonValue, plan_id: str) -> list[str]:
        if not isinstance(value, dict):
            raise CorruptDataError("Consent store must contain a JSON object")
        tools = value.get("medium_tools")
        if (
            type(value.get("version")) is not int
            or value["version"] != 1
            or value.get("plan_id") != plan_id
            or not isinstance(tools, list)
            or not all(isinstance(tool, str) for tool in tools)
        ):
            raise CorruptDataError(f"Invalid consent store for plan {plan_id}")
        return list(tools)

    def _remember(self, path: Path, plan_id: str, tool: str) -> None:
        def add_approval(value: JsonValue) -> JsonObject:
            tools = self._approval_tools(value, plan_id)
            if tool not in tools:
                tools.append(tool)
            return {"version": 1, "plan_id": plan_id, "medium_tools": tools}

        update_json(path, add_approval)

    def authorize(self, request: ConsentRequest) -> bool:
        with self._lock:
            if request.risk is Risk.HIGH:
                return self._prompt(request) is True
            if request.risk is Risk.LOW:
                return self._yes or self._auto_approve_low or self._prompt(request) is True

            path: Path | None = None
            if request.plan_id is not None:
                path = self._approval_path(request.plan_id)
                value = ensure_json(
                    path, {"version": 1, "plan_id": request.plan_id, "medium_tools": []}
                )
                if request.tool in self._approval_tools(value, request.plan_id):
                    return True

            approved = self._yes or self._prompt(request) is True
            if approved and path is not None and request.plan_id is not None:
                self._remember(path, request.plan_id, request.tool)
            return approved
