"""Render JSON arguments from the current plan state."""

from __future__ import annotations

from copy import deepcopy
import json
import re

from forge.errors import TemplateError
from forge.planner.schema import Plan
from forge.storage import JsonObject, JsonValue


_PLACEHOLDER = re.compile(r"(\\)?\{\{\s*([^{}]+?)\s*\}\}")


def lookup(value: JsonValue, path: str) -> JsonValue:
    """Resolve a dotted object key or numeric array index without attribute access."""
    current = value
    for part in path.strip().split("."):
        if not part:
            raise TemplateError(f"Invalid empty segment in {path!r}")
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdecimal() and int(part) < len(current):
            current = current[int(part)]
        else:
            raise TemplateError(f"Missing template key {path!r} at {part!r}")
    return current


def template_context(plan: Plan, *, result_overrides: JsonObject | None = None) -> JsonObject:
    overrides = result_overrides if result_overrides is not None else {}
    return {
        "workspace": str(plan.workspace),
        "goal": plan.goal,
        "facts": plan.facts,
        "steps": {
            step.id: {"result": overrides.get(step.id, step.result)}
            for step in plan.steps
        },
    }


def _interpolate(value: JsonValue) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _render(value: JsonValue, context: JsonObject) -> JsonValue:
    if isinstance(value, str):
        whole = _PLACEHOLDER.fullmatch(value)
        if whole is not None and whole.group(1) is None:
            return deepcopy(lookup(context, whole.group(2).strip()))

        def replace(match: re.Match[str]) -> str:
            if match.group(1) is not None:
                return match.group(0)[1:]
            return _interpolate(lookup(context, match.group(2).strip()))

        return _PLACEHOLDER.sub(replace, value)
    if isinstance(value, list):
        return [_render(item, context) for item in value]
    if isinstance(value, dict):
        return {key: _render(item, context) for key, item in value.items()}
    return value


def render_templates(
    value: JsonValue, plan: Plan, *, result_overrides: JsonObject | None = None
) -> JsonValue:
    return _render(value, template_context(plan, result_overrides=result_overrides))
