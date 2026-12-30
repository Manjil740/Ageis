"""Durable facts with timestamps and provenance, including legacy JSON values."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import time
from typing import TYPE_CHECKING

from forge.errors import CorruptDataError, ToolValidationError
from forge.storage import JsonObject, JsonValue, ensure_json, update_json

if TYPE_CHECKING:
    from forge.planner.schema import Plan


FACT_VERSION = 1
SUMMARY_PREFIX = "plan_summary:"
MAX_EMBED_TEXT = 4000


def _canonical(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def validate_fact_key(key: str, *, allow_summary: bool = False) -> None:
    if not isinstance(key, str) or not key.strip() or len(key) > 256:
        raise ToolValidationError("Memory key must contain between 1 and 256 characters")
    if not allow_summary and key.startswith(SUMMARY_PREFIX):
        raise ToolValidationError("Plan summary keys are reserved for verified completed plans")


@dataclass(frozen=True, slots=True)
class Fact:
    key: str
    value: JsonValue
    timestamp: float | None
    source_plan_id: str | None

    @property
    def text(self) -> str:
        value = self.value if isinstance(self.value, str) else _canonical(self.value)
        return f"{self.key}: {value}"[:MAX_EMBED_TEXT]

    def to_dict(self) -> JsonObject:
        return {
            "key": self.key, "value": self.value, "timestamp": self.timestamp,
            "source_plan_id": self.source_plan_id,
        }

    def to_record(self) -> JsonObject:
        return {
            "_forge_fact_version": FACT_VERSION, "value": self.value,
            "timestamp": self.timestamp, "source_plan_id": self.source_plan_id,
        }

    @classmethod
    def from_record(cls, key: str, record: JsonValue) -> Fact:
        # Phase 0 initialized a plain key/value object. Preserve those values
        # and leave their unknown timestamp and provenance unset.
        if not isinstance(record, dict) or "_forge_fact_version" not in record:
            try:
                _canonical(record)
            except (ValueError, TypeError, OverflowError, RecursionError) as exc:
                raise CorruptDataError(f"Invalid JSON value for fact {key!r}") from exc
            return cls(key, record, None, None)
        timestamp = record.get("timestamp")
        source = record.get("source_plan_id")
        try:
            valid_time = timestamp is None or (
                type(timestamp) in (int, float) and math.isfinite(timestamp) and timestamp >= 0
            )
            _canonical(record.get("value"))
        except (ValueError, TypeError, OverflowError, RecursionError) as exc:
            raise CorruptDataError(f"Invalid fact record for {key!r}") from exc
        if (
            type(record["_forge_fact_version"]) is not int
            or record["_forge_fact_version"] != FACT_VERSION
            or set(record) != {"_forge_fact_version", "value", "timestamp", "source_plan_id"}
            or not valid_time
            or source is not None and (not isinstance(source, str) or not source)
        ):
            raise CorruptDataError(f"Invalid fact record for {key!r}")
        return cls(key, record["value"], float(timestamp) if timestamp is not None else None, source)


class FactStore:
    def __init__(self, directory: Path) -> None:
        self.path = directory / "facts.json"

    def all(self) -> dict[str, Fact]:
        raw = ensure_json(self.path, {})
        if not isinstance(raw, dict):
            raise CorruptDataError(f"{self.path} must contain a JSON object")
        return {key: Fact.from_record(key, value) for key, value in raw.items()}

    def put(
        self, key: str, value: JsonValue, *, source_plan_id: str | None = None,
        timestamp: float | None = None,
    ) -> Fact:
        validate_fact_key(key, allow_summary=True)
        fact = Fact(key, value, time.time() if timestamp is None else timestamp, source_plan_id)
        # Validate before writing; serialized values must be genuine JSON.
        try:
            _canonical(value)
        except (ValueError, TypeError, OverflowError, RecursionError) as exc:
            raise ToolValidationError(f"Memory value must be valid JSON: {exc}") from exc
        Fact.from_record(key, fact.to_record())
        ensure_json(self.path, {})

        def upsert(raw: JsonValue) -> JsonObject:
            if not isinstance(raw, dict):
                raise CorruptDataError(f"{self.path} must contain a JSON object")
            if key in raw:
                previous = Fact.from_record(key, raw[key])
                if (
                    previous.timestamp is not None and previous.source_plan_id == fact.source_plan_id
                    and _canonical(previous.value) == _canonical(fact.value)
                ):
                    return raw
            raw[key] = fact.to_record()
            return raw

        updated = update_json(self.path, upsert)
        return Fact.from_record(key, updated[key])

    def forget(self, key: str) -> None:
        validate_fact_key(key)
        ensure_json(self.path, {})

        def remove(raw: JsonValue) -> JsonObject:
            if not isinstance(raw, dict):
                raise CorruptDataError(f"{self.path} must contain a JSON object")
            raw.pop(key, None)
            return raw

        update_json(self.path, remove)

    def remember_plan(self, plan: Plan) -> Fact | None:
        from forge.planner.schema import PlanStatus, StepStatus

        if plan.status is not PlanStatus.DONE:
            return None
        completed = [step for step in plan.steps if step.status is StepStatus.DONE]
        summary: JsonObject = {
            "goal": plan.goal[:1200],
            "workspace": str(plan.workspace),
            "completed_count": len(completed),
            "total_steps": len(plan.steps),
            "completed_steps": [step.title[:180] for step in completed[:12]],
        }
        return self.put(
            f"{SUMMARY_PREFIX}{plan.id}", summary, source_plan_id=plan.id,
            timestamp=plan.finished_at,
        )

