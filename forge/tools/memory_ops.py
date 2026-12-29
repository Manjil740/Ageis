"""Shielded access to Forge's durable fact store and local search."""

from __future__ import annotations

from forge.memory.facts import validate_fact_key
from forge.memory.search import DEFAULT_TOP_K, MAX_TOP_K, Memory
from forge.shield.classifier import Risk
from forge.storage import JsonObject
from forge.tools.schema import object_schema
from forge.tools.types import ToolContext, ToolResult, ToolSpec


def _memory(context: ToolContext) -> Memory:
    if context.memory is not None:
        return context.memory
    if context.plan_service is not None:
        return context.plan_service.memory
    return Memory(context.config)


def _prepare_store(context: ToolContext, args: JsonObject) -> JsonObject:
    validate_fact_key(str(args["key"]))
    return args


def memory_store(context: ToolContext, args: JsonObject) -> ToolResult:
    memory = _memory(context)
    timeout = context.remaining_wall_seconds() if context.remaining_wall_seconds is not None else None
    fact, warning = memory.store(
        str(args["key"]), args["value"], source_plan_id=context.plan_id, timeout=timeout,
    )
    return ToolResult.success(
        fact.to_dict(), meta={"indexed": warning is None, "warning": warning},
    )


def memory_search(context: ToolContext, args: JsonObject) -> ToolResult:
    memory = _memory(context)
    timeout = context.remaining_wall_seconds() if context.remaining_wall_seconds is not None else None
    results = memory.search(str(args["query"]), top_k=int(args["top_k"]), timeout=timeout)
    return ToolResult.success(
        [hit.to_dict() for hit in results.hits], meta={"warning": results.warning},
    )


_JSON_VALUE: JsonObject = {
    "oneOf": [{"type": kind} for kind in ("string", "number", "boolean", "null", "object", "array")]
}
_TEXT: JsonObject = {"type": "string", "minLength": 1}

TOOLS = (
    ToolSpec(
        "memory_store", "Store or update a durable fact shared across plans.",
        object_schema({"key": _TEXT, "value": _JSON_VALUE}, required=("key", "value")),
        Risk.HIGH, memory_store, prepare=_prepare_store,
    ),
    ToolSpec(
        "memory_search", "Retrieve the most relevant remembered facts with their provenance.",
        object_schema(
            {"query": _TEXT, "top_k": {"type": "integer", "minimum": 1,
                                        "maximum": MAX_TOP_K, "default": DEFAULT_TOP_K}},
            required=("query",),
        ),
        Risk.LOW, memory_search,
    ),
)
