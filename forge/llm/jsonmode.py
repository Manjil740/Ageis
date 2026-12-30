"""Strict JSON extraction and bounded model-assisted repair."""

from __future__ import annotations

from collections.abc import Callable
import json
import math
import re
from typing import NoReturn, TypeVar

from forge.errors import JSONModeError, ResponseValidationError
from forge.llm.base import DEFAULT_MAX_TOKENS, Provider
from forge.storage import JsonObject, JsonValue


MAX_JSON_ATTEMPTS = 3
_FEEDBACK_CHARS = 12000
_FENCE = re.compile(r"^[ \t]*\x60{3}(?:json)?[ \t]*\r?\n(.*?)^[ \t]*\x60{3}[ \t]*$", re.I | re.M | re.S)
T = TypeVar("T")


def _reject_constant(value: str) -> NoReturn:
    raise ValueError(f"Invalid JSON constant: {value}")


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"JSON number is out of range: {value}")
    return result


def _unique_object(pairs: list[tuple[str, JsonValue]]) -> JsonObject:
    result: JsonObject = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


_DECODER = json.JSONDecoder(
    parse_constant=_reject_constant,
    parse_float=_finite_float,
    object_pairs_hook=_unique_object,
)


def _decode_document(text: str) -> JsonValue:
    try:
        return _DECODER.decode(text)
    except (ValueError, RecursionError) as exc:
        raise JSONModeError(f"Invalid JSON: {exc}") from exc


def _has_container(text: str) -> bool:
    for match in re.finditer(r"[\[{]", text):
        try:
            _DECODER.raw_decode(text, match.start())
        except (ValueError, RecursionError):
            continue
        return True
    return False


def parse_json(text: str) -> JsonValue:
    """Extract one outer JSON document from a model response.

    A malformed outer object is never repaired by selecting one of its nested objects.
    """
    if not isinstance(text, str):
        raise JSONModeError("The model response is not text")
    cleaned = text.strip().removeprefix("\ufeff").strip()
    if not cleaned:
        raise JSONModeError("The model returned an empty response")
    try:
        return _decode_document(cleaned)
    except JSONModeError as full_error:
        fences = [] if cleaned.startswith(("{", "[")) else list(_FENCE.finditer(cleaned))
        if len(fences) > 1:
            raise JSONModeError("The response contains multiple fenced JSON documents")
        if fences:
            fence = fences[0]
            if _has_container(cleaned[: fence.start()]) or _has_container(cleaned[fence.end() :]):
                raise JSONModeError("The response contains more than one JSON document")
            return _decode_document(fence.group(1).strip())

        opening = re.search(r"[\[{]", cleaned)
        if opening is None:
            raise full_error
        try:
            value, end = _DECODER.raw_decode(cleaned, opening.start())
        except (ValueError, RecursionError) as exc:
            raise JSONModeError(f"Invalid outer JSON: {exc}") from exc

        trailing = cleaned[end:].strip()
        if trailing.startswith(("{", "[", "}", "]")):
            raise JSONModeError("Extra JSON or unmatched delimiters follow the outer document")
        if _has_container(trailing):
            raise JSONModeError("The response contains more than one JSON document")
        return value


def _feedback_prompt(original: str, response: str, error: str, *, final: bool) -> str:
    previous = response[:_FEEDBACK_CHARS]
    if len(response) > _FEEDBACK_CHARS:
        previous += "\n[previous response truncated]"
    instruction = (
        "Return ONLY valid JSON satisfying the original request and its schema."
        if final
        else "Repair the previous output using the validation error below."
    )
    return (
        f"{original}\n\n{instruction}\n"
        f"Validation error: {error[:2000]}\n"
        f"Previous output:\n{previous}\n"
        "Do not include Markdown, explanations, or multiple documents."
    )


def complete_validated_json(
    provider: Provider,
    system: str,
    user: str,
    validator: Callable[[JsonValue], T],
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    attempts: int = MAX_JSON_ATTEMPTS,
) -> T:
    """Give syntax and schema errors one shared, bounded completion budget."""
    if not 1 <= attempts <= MAX_JSON_ATTEMPTS:
        raise ValueError("Invalid JSON completion attempt limit")
    system_prompt = system + "\nReturn only one valid JSON document, with no Markdown or prose."
    current = user
    last_error: JSONModeError | ResponseValidationError | None = None
    for attempt in range(attempts):
        response = provider.complete(system_prompt, current, json_mode=True, max_tokens=max_tokens)
        try:
            return validator(parse_json(response))
        except (JSONModeError, ResponseValidationError) as exc:
            last_error = exc
            if attempt + 1 < attempts:
                current = _feedback_prompt(user, str(response), str(exc), final=attempt == attempts - 2)
    raise JSONModeError(
        f"Model output failed validation after {attempts} attempts: {last_error}"
    ) from last_error


def complete_json(
    provider: Provider,
    system: str,
    user: str,
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> JsonValue:
    return complete_validated_json(provider, system, user, lambda value: value, max_tokens=max_tokens)
