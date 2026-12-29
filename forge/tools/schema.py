"""Validation for the JSON Schema subset used by registered tools."""

from __future__ import annotations

from copy import deepcopy
import math
import re

from forge.errors import ToolValidationError
from forge.storage import JsonObject, JsonValue


def object_schema(
    properties: JsonObject | None = None, *, required: tuple[str, ...] = ()
) -> JsonObject:
    return {
        "type": "object",
        "properties": properties if properties is not None else {},
        "required": list(required),
        "additionalProperties": False,
    }


def _matches_type(value: JsonValue, kind: str) -> bool:
    if kind == "object":
        return isinstance(value, dict) and all(isinstance(key, str) for key in value)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return type(value) is int
    if kind == "number":
        return type(value) is int or (type(value) is float and math.isfinite(value))
    if kind == "boolean":
        return type(value) is bool
    if kind == "null":
        return value is None
    raise ToolValidationError(f"Unsupported schema type: {kind}")


_PLACEHOLDER = re.compile(r"\{\{[^{}]+\}\}")


def validate_value(
    value: JsonValue,
    schema: JsonObject,
    location: str = "args",
    *,
    allow_templates: bool = False,
    partial: bool = False,
) -> JsonValue:
    template = allow_templates and isinstance(value, str) and _PLACEHOLDER.search(value)
    if template and _PLACEHOLDER.fullmatch(value):
        # A whole placeholder can resolve to any JSON type at execution time.
        return value
    alternatives = schema.get("oneOf")
    if isinstance(alternatives, list):
        matches: list[JsonValue] = []
        for alternative in alternatives:
            if not isinstance(alternative, dict):
                raise ToolValidationError(f"{location}: invalid oneOf schema")
            try:
                matches.append(
                    validate_value(
                        value, alternative, location, allow_templates=allow_templates, partial=partial
                    )
                )
            except ToolValidationError:
                continue
        if len(matches) != 1:
            raise ToolValidationError(f"{location}: must match exactly one allowed schema")
        return matches[0]

    kind = schema.get("type")
    if not isinstance(kind, str) or not _matches_type(value, kind):
        raise ToolValidationError(f"{location}: expected {kind or 'a declared type'}")

    if template and kind == "string":
        # The rendered string will be checked against enum and length constraints at dispatch.
        return value
    allowed = schema.get("enum")
    if isinstance(allowed, list) and not any(
        type(value) is type(item) and value == item for item in allowed
    ):
        raise ToolValidationError(f"{location}: must be one of {allowed}")

    if isinstance(value, dict):
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, dict) or not isinstance(required, list):
            raise ToolValidationError(f"{location}: invalid object schema")
        if not partial:
            for key in required:
                if key not in value:
                    raise ToolValidationError(f"{location}.{key}: required argument is missing")
        result: JsonObject = {}
        for key, item in value.items():
            if key not in properties:
                if schema.get("additionalProperties") is False:
                    raise ToolValidationError(f"{location}.{key}: unknown argument")
                result[key] = deepcopy(item)
                continue
            property_schema = properties[key]
            if not isinstance(property_schema, dict):
                raise ToolValidationError(f"{location}.{key}: invalid property schema")
            result[key] = validate_value(
                item, property_schema, f"{location}.{key}", allow_templates=allow_templates, partial=partial
            )
        for key, property_schema in properties.items():
            if key not in result and isinstance(property_schema, dict) and "default" in property_schema:
                result[key] = validate_value(
                    deepcopy(property_schema["default"]), property_schema, f"{location}.{key}",
                    allow_templates=allow_templates, partial=partial,
                )
        return result

    if isinstance(value, list):
        minimum = schema.get("minItems")
        if type(minimum) is int and len(value) < minimum:
            raise ToolValidationError(f"{location}: requires at least {minimum} items")
        items = schema.get("items")
        if isinstance(items, dict):
            return [
                validate_value(
                    item, items, f"{location}[{i}]", allow_templates=allow_templates, partial=partial
                )
                for i, item in enumerate(value)
            ]
        return deepcopy(value)

    if isinstance(value, str):
        minimum = schema.get("minLength")
        if type(minimum) is int and len(value) < minimum:
            raise ToolValidationError(f"{location}: requires at least {minimum} characters")
        return value

    if type(value) in (int, float):
        for key in ("minimum", "exclusiveMinimum", "maximum"):
            limit = schema.get(key)
            if type(limit) not in (int, float):
                continue
            invalid = (
                (key == "minimum" and value < limit)
                or (key == "exclusiveMinimum" and value <= limit)
                or (key == "maximum" and value > limit)
            )
            if invalid:
                raise ToolValidationError(f"{location}: violates {key} {limit}")
    return value


def validate_arguments(
    arguments: JsonObject,
    schema: JsonObject,
    *,
    allow_templates: bool = False,
    partial: bool = False,
) -> JsonObject:
    validated = validate_value(arguments, schema, allow_templates=allow_templates, partial=partial)
    if not isinstance(validated, dict):
        raise ToolValidationError("Tool arguments must form a JSON object")
    return validated
