"""Character-bounded plan results and durable, complete step output."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

from forge.config import Config
from forge.errors import CorruptDataError, StorageError
from forge.planner.schema import validate_plan_id
from forge.storage import JsonObject, JsonValue, ensure_json, read_json, update_json
from forge.tools.types import ToolResult


TRUNCATED = "[truncated]"


def json_size(value: JsonValue) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False))


def _short_text(value: str, limit: int) -> JsonValue:
    if limit < 2:
        return 0
    marker = TRUNCATED[: max(0, limit - 2)]
    low, high = 0, len(value)
    while low < high:
        middle = (low + high + 1) // 2
        if json_size(value[:middle] + marker) <= limit:
            low = middle
        else:
            high = middle - 1
    return value[:low] + marker


def _trim_object(value: JsonObject, limit: int) -> JsonValue:
    marker = "_truncated"
    while marker in value:
        marker += "_"
    result: JsonObject = {marker: TRUNCATED}
    if json_size(result) > limit:
        return _short_text("", limit)

    items = sorted(value.items(), key=lambda pair: json_size(pair[1]))
    for index, (key, item) in enumerate(items):
        available = limit - json_size(result) - json_size(key) - 2
        if available < 1:
            continue
        remaining = len(items) - index
        budget = min(available, max(1, available // remaining))
        if json_size(item) <= available and json_size(item) <= max(32, budget):
            candidate = deepcopy(item)
        else:
            candidate = trim_result(item, budget)
        if json_size(candidate) <= available:
            result[key] = candidate
    return result


def _trim_array(value: list[JsonValue], limit: int) -> JsonValue:
    result: list[JsonValue] = [TRUNCATED]
    if json_size(result) > limit:
        return _short_text("", limit)
    for item in value:
        available = limit - json_size(result) - 1
        if available < 1:
            break
        if json_size(item) <= available:
            result.insert(-1, deepcopy(item))
        else:
            candidate = trim_result(item, available)
            if json_size(candidate) <= available:
                result.insert(-1, candidate)
            break
    return result


def trim_result(value: JsonValue, limit: int) -> JsonValue:
    """Keep small structured fields and truncate large values within the JSON character cap."""
    if limit < 1:
        raise ValueError("Result character limit must be positive")
    if json_size(value) <= limit:
        return deepcopy(value)
    if isinstance(value, dict):
        return _trim_object(value, limit)
    if isinstance(value, list):
        return _trim_array(value, limit)
    if isinstance(value, str):
        return _short_text(value, limit)
    return _short_text("", limit)


class StepLogs:
    """Each step has an atomic JSON output journal in its requested .txt file."""

    def __init__(self, config: Config) -> None:
        self.directory = config.logs_dir

    def path_for(self, plan_id: str, step_id: str) -> Path:
        validate_plan_id(plan_id)
        validate_plan_id(step_id)
        path = self.directory / plan_id / f"{step_id}.txt"
        if path.is_symlink() or path.parent.is_symlink():
            raise StorageError(f"Step output cannot be stored through a symlink: {path}")
        return path

    @staticmethod
    def _records(value: JsonValue) -> list[JsonObject]:
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            raise CorruptDataError("Step output journal must be an array of objects")
        return list(value)

    def write(
        self,
        plan_id: str,
        step_id: str,
        attempt_id: str,
        invocation_id: str,
        role: str,
        tool: str,
        result: ToolResult,
        timestamp: float,
    ) -> None:
        path = self.path_for(plan_id, step_id)
        record: JsonObject = {
            "t": timestamp, "attempt_id": attempt_id, "invocation_id": invocation_id,
            "role": role, "tool": tool, "result": result.to_dict(),
        }
        ensure_json(path, [])

        def append(value: JsonValue) -> JsonValue:
            records = self._records(value)
            for existing in records:
                if existing.get("invocation_id") == invocation_id:
                    if any(existing.get(key) != record[key] for key in ("attempt_id", "role", "tool", "result")):
                        raise CorruptDataError(f"Conflicting output for invocation {invocation_id}")
                    return records
            records.append(record)
            return records

        update_json(path, append)

    def find(self, plan_id: str, step_id: str, invocation_id: str) -> ToolResult | None:
        path = self.path_for(plan_id, step_id)
        if not path.exists():
            return None
        for record in reversed(self._records(read_json(path))):
            if record.get("invocation_id") != invocation_id:
                continue
            data = record.get("result")
            if not isinstance(data, dict) or type(data.get("ok")) is not bool:
                raise CorruptDataError(f"Invalid tool result for invocation {invocation_id}")
            error = data.get("error")
            meta = data.get("meta")
            if (error is not None and not isinstance(error, str)) or not isinstance(meta, dict):
                raise CorruptDataError(f"Invalid tool error or metadata for invocation {invocation_id}")
            return ToolResult(data["ok"], data.get("data"), error, meta)
        return None
