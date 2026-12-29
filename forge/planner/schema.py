"""Typed plans, verifier contracts and DAG validation."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path, PureWindowsPath
import math
import platform
import re
import secrets
import time
from typing import TypeVar

from forge.errors import PlanValidationError, ToolValidationError
from forge.shield.classifier import Risk
from forge.storage import JsonObject, JsonValue
from forge.tools.registry import ToolRegistry


PLAN_VERSION = 1
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_STEP_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_TEMPLATE = re.compile(r"(?<!\\)\{\{\s*([^{}]+?)\s*\}\}")


class PlanStatus(StrEnum):
    DRAFT = "draft"
    READY = "ready"
    RUNNING = "running"
    PAUSED = "paused"
    DONE = "done"
    FAILED = "failed"
    ABORTED = "aborted"


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


class StepKind(StrEnum):
    TOOL = "tool"
    THINK = "think"


class VerifyKind(StrEnum):
    FILE_EXISTS = "file_exists"
    CONTAINS = "contains"
    NOT_CONTAINS = "not_contains"
    TOOL = "tool"
    EXIT_ZERO = "exit_zero"


E = TypeVar("E", bound=StrEnum)


def _object(value: JsonValue, location: str) -> JsonObject:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise PlanValidationError(f"{location} must be a JSON object")
    return value


def _fields(value: JsonObject, allowed: set[str], location: str) -> None:
    unknown = set(value) - allowed
    if unknown:
        raise PlanValidationError(f"{location} has unknown fields: {', '.join(sorted(unknown))}")


def _text(value: JsonValue, location: str, *, nonempty: bool = True) -> str:
    if not isinstance(value, str) or (nonempty and not value.strip()):
        requirement = "a non-empty string" if nonempty else "a string"
        raise PlanValidationError(f"{location} must be {requirement}")
    return value


def _nullable_text(value: JsonValue, location: str) -> str | None:
    return None if value is None else _text(value, location, nonempty=False)


def _boolean(value: JsonValue, location: str) -> bool:
    if type(value) is not bool:
        raise PlanValidationError(f"{location} must be a boolean")
    return value


def _integer(value: JsonValue, location: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise PlanValidationError(f"{location} must be an integer >= {minimum}")
    return value


def _timestamp(value: JsonValue, location: str, *, nullable: bool = True) -> float | None:
    if value is None and nullable:
        return None
    if type(value) not in (int, float):
        raise PlanValidationError(f"{location} must be a non-negative Unix timestamp")
    try:
        number = float(value)
    except OverflowError as exc:
        raise PlanValidationError(f"{location} is out of range") from exc
    if not math.isfinite(number) or number < 0:
        raise PlanValidationError(f"{location} must be a finite, non-negative Unix timestamp")
    return number


def _enum(kind: type[E], value: JsonValue, location: str) -> E:
    if isinstance(value, str):
        try:
            return kind(value)
        except ValueError:
            pass
    raise PlanValidationError(f"{location} must be one of {', '.join(item.value for item in kind)}")


def _string_list(value: JsonValue, location: str) -> list[str]:
    if not isinstance(value, list):
        raise PlanValidationError(f"{location} must be an array")
    return [_text(item, f"{location}[{index}]") for index, item in enumerate(value)]


def _json_copy(value: JsonValue, location: str) -> JsonValue:
    if value is None or type(value) in (bool, int) or isinstance(value, str):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    if isinstance(value, list):
        return [_json_copy(item, f"{location}[{index}]") for index, item in enumerate(value)]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: _json_copy(item, f"{location}.{key}") for key, item in value.items()}
    raise PlanValidationError(f"{location} contains a non-JSON value")


def _json_object(value: JsonValue, location: str) -> JsonObject:
    obj = _object(value, location)
    return {key: _json_copy(item, f"{location}.{key}") for key, item in obj.items()}


def validate_plan_id(value: str) -> str:
    if not _SAFE_ID.fullmatch(value) or PureWindowsPath(f"{value}.json").is_reserved():
        raise PlanValidationError(f"Invalid plan ID: {value!r}")
    return value


def new_plan_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"plan_{stamp}_{secrets.token_hex(3)}"


@dataclass(slots=True)
class ToolAssertion:
    path: str = "ok"
    equals: JsonValue = True

    @classmethod
    def from_dict(cls, value: JsonValue, location: str) -> ToolAssertion:
        data = _object(value, location)
        _fields(data, {"path", "equals"}, location)
        if "equals" not in data:
            raise PlanValidationError(f"{location}.equals is required")
        return cls(
            _text(data.get("path"), f"{location}.path"),
            _json_copy(data["equals"], f"{location}.equals"),
        )

    def to_dict(self) -> JsonObject:
        return {"path": self.path, "equals": deepcopy(self.equals)}


@dataclass(slots=True)
class Verification:
    kind: VerifyKind
    path: str | None = None
    text: str | None = None
    tool: str | None = None
    args: JsonObject = field(default_factory=dict)
    assertion: ToolAssertion | None = None

    def __post_init__(self) -> None:
        self.kind = _enum(VerifyKind, self.kind, "verify.kind")
        if isinstance(self.assertion, dict):
            self.assertion = ToolAssertion.from_dict(self.assertion, "verify.assert")

    @classmethod
    def from_dict(cls, value: JsonValue, location: str = "verify") -> Verification:
        data = _object(value, location)
        kind = _enum(VerifyKind, data.get("kind"), f"{location}.kind")
        if kind is VerifyKind.EXIT_ZERO:
            _fields(data, {"kind"}, location)
            return cls(kind)
        if kind is VerifyKind.FILE_EXISTS:
            _fields(data, {"kind", "path"}, location)
            return cls(kind, path=_text(data.get("path"), f"{location}.path"))
        if kind in {VerifyKind.CONTAINS, VerifyKind.NOT_CONTAINS}:
            _fields(data, {"kind", "path", "text"}, location)
            return cls(
                kind,
                path=_text(data.get("path"), f"{location}.path"),
                text=_text(data.get("text"), f"{location}.text"),
            )
        _fields(data, {"kind", "tool", "args", "assert"}, location)
        assertion = (
            ToolAssertion.from_dict(data["assert"], f"{location}.assert")
            if "assert" in data else ToolAssertion()
        )
        return cls(
            kind,
            tool=_text(data.get("tool"), f"{location}.tool"),
            args=_json_object(data.get("args", {}), f"{location}.args"),
            assertion=assertion,
        )

    def to_dict(self) -> JsonObject:
        data: JsonObject = {"kind": str(self.kind)}
        if self.kind in {VerifyKind.FILE_EXISTS, VerifyKind.CONTAINS, VerifyKind.NOT_CONTAINS}:
            data["path"] = self.path
        if self.kind in {VerifyKind.CONTAINS, VerifyKind.NOT_CONTAINS}:
            data["text"] = self.text
        if self.kind is VerifyKind.TOOL:
            data["tool"] = self.tool
            data["args"] = deepcopy(self.args)
            data["assert"] = (self.assertion or ToolAssertion()).to_dict()
        return data


STEP_FIELDS = {
    "id", "title", "detail", "kind", "tool", "args", "deferred", "depends_on", "verify",
    "risk", "max_attempts", "attempts", "status", "result", "error", "started_at", "finished_at",
}


@dataclass(slots=True)
class Step:
    id: str
    title: str
    detail: str = ""
    kind: StepKind = StepKind.TOOL
    tool: str | None = None
    args: JsonObject = field(default_factory=dict)
    deferred: bool = False
    depends_on: list[str] = field(default_factory=list)
    verify: Verification | None = None
    risk: Risk = Risk.LOW
    max_attempts: int = 2
    attempts: int = 0
    status: StepStatus = StepStatus.PENDING
    result: JsonValue = None
    error: str | None = None
    started_at: float | None = None
    finished_at: float | None = None

    def __post_init__(self) -> None:
        self.kind = _enum(StepKind, self.kind, "step.kind")
        self.status = _enum(StepStatus, self.status, "step.status")
        self.risk = _enum(Risk, self.risk, "step.risk")
        if isinstance(self.verify, dict):
            self.verify = Verification.from_dict(self.verify)

    @classmethod
    def from_dict(cls, value: JsonValue, location: str = "step") -> Step:
        data = _object(value, location)
        _fields(data, STEP_FIELDS, location)
        step_id = _text(data.get("id"), f"{location}.id")
        if not _STEP_ID.fullmatch(step_id) or PureWindowsPath(f"{step_id}.txt").is_reserved():
            raise PlanValidationError(f"{location}.id is invalid: {step_id!r}")
        verify = data.get("verify")
        return cls(
            id=step_id,
            title=_text(data.get("title"), f"{location}.title"),
            detail=_text(data.get("detail", ""), f"{location}.detail", nonempty=False),
            kind=_enum(StepKind, data.get("kind", "tool"), f"{location}.kind"),
            tool=_nullable_text(data.get("tool"), f"{location}.tool"),
            args=_json_object(data.get("args", {}), f"{location}.args"),
            deferred=_boolean(data.get("deferred", False), f"{location}.deferred"),
            depends_on=_string_list(data.get("depends_on", []), f"{location}.depends_on"),
            verify=Verification.from_dict(verify, f"{location}.verify") if verify is not None else None,
            risk=_enum(Risk, data.get("risk", "low"), f"{location}.risk"),
            max_attempts=_integer(data.get("max_attempts", 2), f"{location}.max_attempts", minimum=1),
            attempts=_integer(data.get("attempts", 0), f"{location}.attempts"),
            status=_enum(StepStatus, data.get("status", "pending"), f"{location}.status"),
            result=_json_copy(data.get("result"), f"{location}.result"),
            error=_nullable_text(data.get("error"), f"{location}.error"),
            started_at=_timestamp(data.get("started_at"), f"{location}.started_at"),
            finished_at=_timestamp(data.get("finished_at"), f"{location}.finished_at"),
        )

    def to_dict(self) -> JsonObject:
        return {
            "id": self.id, "title": self.title, "detail": self.detail,
            "kind": str(self.kind), "tool": self.tool, "args": deepcopy(self.args),
            "deferred": self.deferred, "depends_on": list(self.depends_on),
            "verify": self.verify.to_dict() if self.verify is not None else None,
            "risk": str(self.risk), "max_attempts": self.max_attempts,
            "attempts": self.attempts, "status": str(self.status),
            "result": deepcopy(self.result), "error": self.error,
            "started_at": self.started_at, "finished_at": self.finished_at,
        }


@dataclass(slots=True)
class PlanContext:
    os: str = field(default_factory=platform.system)
    constraints: list[str] = field(default_factory=list)
    facts: JsonObject = field(default_factory=dict)

    @classmethod
    def from_dict(cls, value: JsonValue) -> PlanContext:
        data = _object(value, "context")
        _fields(data, {"os", "constraints", "facts"}, "context")
        return cls(
            _text(data.get("os", platform.system()), "context.os"),
            _string_list(data.get("constraints", []), "context.constraints"),
            _json_object(data.get("facts", {}), "context.facts"),
        )

    def to_dict(self) -> JsonObject:
        return {"os": self.os, "constraints": list(self.constraints), "facts": deepcopy(self.facts)}


PLAN_FIELDS = {
    "id", "version", "goal", "status", "workspace", "context", "steps", "facts",
    "created_at", "started_at", "finished_at", "replans", "tool_calls", "log",
}


@dataclass(slots=True)
class Plan:
    id: str
    goal: str
    workspace: Path
    steps: list[Step]
    version: int = PLAN_VERSION
    status: PlanStatus = PlanStatus.DRAFT
    context: PlanContext = field(default_factory=PlanContext)
    facts: JsonObject = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    replans: int = 0
    tool_calls: int = 0
    log: list[JsonObject] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.status = _enum(PlanStatus, self.status, "plan.status")
        self.workspace = Path(self.workspace)
        if isinstance(self.context, dict):
            self.context = PlanContext.from_dict(self.context)

    @classmethod
    def from_dict(cls, value: JsonValue) -> Plan:
        data = _object(value, "plan")
        _fields(data, PLAN_FIELDS, "plan")
        version = _integer(data.get("version", PLAN_VERSION), "plan.version", minimum=1)
        if version != PLAN_VERSION:
            raise PlanValidationError(f"Unsupported plan version {version}; expected {PLAN_VERSION}")
        plan_id = validate_plan_id(_text(data.get("id"), "plan.id"))
        workspace_text = _text(data.get("workspace"), "plan.workspace")
        workspace = Path(workspace_text)
        if not workspace.is_absolute() or "\x00" in workspace_text:
            raise PlanValidationError("plan.workspace must be an absolute path")
        raw_steps = data.get("steps")
        if not isinstance(raw_steps, list):
            raise PlanValidationError("plan.steps must be an array")
        raw_log = data.get("log", [])
        if not isinstance(raw_log, list):
            raise PlanValidationError("plan.log must be an array")
        log: list[JsonObject] = []
        for index, item in enumerate(raw_log):
            entry = _json_object(item, f"plan.log[{index}]")
            _timestamp(entry.get("t"), f"plan.log[{index}].t", nullable=False)
            _text(entry.get("event"), f"plan.log[{index}].event")
            log.append(entry)
        created_at = _timestamp(data.get("created_at", 0.0), "plan.created_at", nullable=False)
        assert created_at is not None
        return cls(
            id=plan_id,
            goal=_text(data.get("goal"), "plan.goal"),
            workspace=workspace,
            steps=[Step.from_dict(step, f"steps[{index}]") for index, step in enumerate(raw_steps)],
            version=version,
            status=_enum(PlanStatus, data.get("status", "draft"), "plan.status"),
            context=PlanContext.from_dict(data.get("context", {})),
            facts=_json_object(data.get("facts", {}), "plan.facts"),
            created_at=created_at,
            started_at=_timestamp(data.get("started_at"), "plan.started_at"),
            finished_at=_timestamp(data.get("finished_at"), "plan.finished_at"),
            replans=_integer(data.get("replans", 0), "plan.replans"),
            tool_calls=_integer(data.get("tool_calls", 0), "plan.tool_calls"),
            log=log,
        )

    def to_dict(self) -> JsonObject:
        return {
            "id": self.id, "version": self.version, "goal": self.goal,
            "status": str(self.status), "workspace": str(self.workspace), "context": self.context.to_dict(),
            "steps": [step.to_dict() for step in self.steps], "facts": deepcopy(self.facts),
            "created_at": self.created_at, "started_at": self.started_at, "finished_at": self.finished_at,
            "replans": self.replans, "tool_calls": self.tool_calls, "log": deepcopy(self.log),
        }


def _validate_tool(
    registry: ToolRegistry | None,
    name: str | None,
    args: JsonObject,
    location: str,
    *,
    deferred: bool = False,
) -> None:
    if not name:
        raise PlanValidationError(f"{location}.tool is required")
    if registry is None:
        return
    try:
        registry.validate_args(name, args, allow_templates=True, partial=deferred)
    except ToolValidationError as exc:
        raise PlanValidationError(f"{location}: {exc}") from exc


def _validate_step(step: Step, registry: ToolRegistry | None, *, require_pending: bool) -> None:
    location = f"step {step.id}"
    if step.attempts > step.max_attempts:
        raise PlanValidationError(f"{location}.attempts exceeds max_attempts")
    if require_pending and (
        step.status is not StepStatus.PENDING or step.attempts != 0
        or step.result is not None or step.error is not None
        or step.started_at is not None or step.finished_at is not None
    ):
        raise PlanValidationError(f"{location} must be pending with empty runtime fields in a new plan")
    if step.kind is StepKind.TOOL:
        _validate_tool(registry, step.tool, step.args, location, deferred=step.deferred)
        if require_pending and registry is not None and not registry.available_for_planning(step.tool):
            raise PlanValidationError(f"{location}: tool {step.tool!r} is currently disabled")
    elif step.tool is not None or step.args or step.deferred:
        raise PlanValidationError(f"{location}: think steps cannot have a tool, tool arguments or deferred args")
    if step.verify is not None:
        if step.verify.kind is VerifyKind.TOOL:
            _validate_tool(registry, step.verify.tool, step.verify.args, f"{location}.verify")
            if require_pending and registry is not None and not registry.available_for_planning(step.verify.tool):
                raise PlanValidationError(f"{location}: verifier {step.verify.tool!r} is currently disabled")
        elif step.verify.kind is VerifyKind.EXIT_ZERO and step.kind is StepKind.THINK:
            raise PlanValidationError(f"{location}: exit_zero requires a tool step")


def _expressions(value: JsonValue) -> list[str]:
    if isinstance(value, str):
        return [match.group(1).strip() for match in _TEMPLATE.finditer(value)]
    if isinstance(value, list):
        return [expression for item in value for expression in _expressions(item)]
    if isinstance(value, dict):
        return [expression for item in value.values() for expression in _expressions(item)]
    return []


def _validate_expression_refs(step_id: str, expressions: list[str], available: set[str]) -> None:
    for expression in expressions:
        parts = expression.split(".")
        if parts[0] != "steps":
            continue
        if len(parts) < 3 or parts[2] != "result":
            raise PlanValidationError(f"step {step_id}: invalid step-result template {expression!r}")
        if parts[1] not in available:
            raise PlanValidationError(
                f"step {step_id}: template references {parts[1]!r} without a dependency on that step"
            )


def _validate_references(step: Step, ancestors: set[str]) -> None:
    _validate_expression_refs(step.id, _expressions(step.args), ancestors)
    if step.verify is not None:
        _validate_expression_refs(step.id, _expressions(step.verify.to_dict()), ancestors | {step.id})


def validate_plan(
    plan: Plan,
    registry: ToolRegistry | None = None,
    *,
    max_steps: int | None = None,
    require_pending: bool = False,
) -> None:
    """Validate a complete plan without changing its state."""
    try:
        canonical = Plan.from_dict(plan.to_dict())
    except (AttributeError, TypeError, RecursionError) as exc:
        raise PlanValidationError(f"Invalid plan data: {exc}") from exc
    steps = canonical.steps
    if not steps:
        raise PlanValidationError("Plan must contain at least one step")
    if max_steps is not None and len(steps) > max_steps:
        raise PlanValidationError(f"Plan has {len(steps)} steps; MAX_STEPS is {max_steps}")
    by_id: dict[str, Step] = {}
    for step in steps:
        if step.id in by_id:
            raise PlanValidationError(f"Duplicate step ID: {step.id}")
        by_id[step.id] = step
        _validate_step(step, registry, require_pending=require_pending)

    successors: dict[str, list[str]] = {step.id: [] for step in steps}
    indegree: dict[str, int] = {}
    for step in steps:
        if len(step.depends_on) != len(set(step.depends_on)):
            raise PlanValidationError(f"step {step.id}: duplicate dependencies")
        indegree[step.id] = len(step.depends_on)
        for dependency in step.depends_on:
            if dependency not in by_id:
                raise PlanValidationError(f"step {step.id}: unknown dependency {dependency!r}")
            successors[dependency].append(step.id)

    ready = deque(step.id for step in steps if indegree[step.id] == 0)
    ancestors: dict[str, set[str]] = {step.id: set() for step in steps}
    visited = 0
    while ready:
        current = ready.popleft()
        visited += 1
        _validate_references(by_id[current], ancestors[current])
        for successor in successors[current]:
            ancestors[successor].update(ancestors[current])
            ancestors[successor].add(current)
            indegree[successor] -= 1
            if indegree[successor] == 0:
                ready.append(successor)
    if visited != len(steps):
        involved = ", ".join(step_id for step_id, count in indegree.items() if count)
        raise PlanValidationError(f"Dependency cycle detected involving: {involved}")


def next_ready_step(plan: Plan) -> Step | None:
    """Return the first pending step with all dependencies done or skipped."""
    states = {step.id: step.status for step in plan.steps}
    for step in plan.steps:
        if step.status is StepStatus.PENDING and all(
            states.get(dependency) in {StepStatus.DONE, StepStatus.SKIPPED}
            for dependency in step.depends_on
        ):
            return step
    return None


def cascade_failed_steps(
    plan: Plan, *, now: float | None = None, on_skip: Callable[[Step], None] | None = None
) -> list[Step]:
    """Skip pending descendants of failed steps and return changed steps in plan order."""
    descendants: dict[str, list[str]] = {step.id: [] for step in plan.steps}
    for step in plan.steps:
        for dependency in step.depends_on:
            descendants[dependency].append(step.id)
    failed = [step.id for step in plan.steps if step.status is StepStatus.FAILED]
    causes: dict[str, str] = {}
    queue = deque((step_id, step_id) for step_id in failed)
    visited = set(failed)
    while queue:
        current, cause = queue.popleft()
        for descendant in descendants[current]:
            if descendant not in visited:
                visited.add(descendant)
                causes[descendant] = cause
                queue.append((descendant, cause))

    timestamp = time.time() if now is None else now
    changed: list[Step] = []
    for step in plan.steps:
        if step.status is StepStatus.PENDING and step.id in causes:
            step.status = StepStatus.SKIPPED
            step.error = f"Dependency failed: {causes[step.id]}"
            step.finished_at = timestamp
            changed.append(step)
            if on_skip is not None:
                on_skip(step)
    return changed
