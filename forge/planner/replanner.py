"""Validated retry, recovery-step insertion and abort decisions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from forge.errors import PlanValidationError
from forge.llm.base import Provider
from forge.llm.jsonmode import complete_validated_json
from forge.planner.prompts import replan_prompt
from forge.planner.schema import Plan, Step, StepKind, StepStatus, validate_plan
from forge.shield.classifier import classify
from forge.storage import JsonObject, JsonValue
from forge.tools.registry import ToolRegistry


class ReplanAction(StrEnum):
    RETRY = "retry"
    INSERT = "insert"
    ABORT = "abort"


@dataclass(frozen=True, slots=True)
class ReplanPatch:
    action: ReplanAction
    steps: list[Step]
    reason: str

    def to_dict(self) -> JsonObject:
        return {
            "action": self.action.value,
            "steps": [step.to_dict() for step in self.steps],
            "reason": self.reason,
        }

    @classmethod
    def from_json(cls, value: JsonValue) -> ReplanPatch:
        if not isinstance(value, dict) or set(value) - {"action", "steps", "reason"}:
            raise PlanValidationError("Replan patch must contain only action, steps and reason")
        action = value.get("action")
        if not isinstance(action, str):
            raise PlanValidationError("Replan action must be retry, insert or abort")
        try:
            parsed_action = ReplanAction(action)
        except ValueError as exc:
            raise PlanValidationError("Replan action must be retry, insert or abort") from exc
        reason = value.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise PlanValidationError("Replan reason must be a non-empty string")
        raw_steps = value.get("steps", [])
        if not isinstance(raw_steps, list):
            raise PlanValidationError("Replan steps must be an array")
        steps = [Step.from_dict(item, f"replan.steps[{index}]") for index, item in enumerate(raw_steps)]
        if parsed_action is ReplanAction.INSERT and not steps:
            raise PlanValidationError("An insert patch requires at least one recovery step")
        if parsed_action is not ReplanAction.INSERT and steps:
            raise PlanValidationError("Only an insert patch may provide recovery steps")
        return cls(parsed_action, steps, reason.strip())


@dataclass(frozen=True, slots=True)
class ReplanDecision:
    patch: ReplanPatch
    steps: list[Step]


def _reset_failed(step: Step) -> None:
    step.status = StepStatus.PENDING
    step.attempts = 0
    step.error = None
    step.result = None
    step.started_at = None
    step.finished_at = None


def _restore_failure_skips(plan: Plan, failed_id: str) -> None:
    for step in plan.steps:
        if step.status is StepStatus.SKIPPED and step.error == f"Dependency failed: {failed_id}":
            step.status = StepStatus.PENDING
            step.error = None
            step.finished_at = None


def apply_patch(
    plan: Plan,
    failed_id: str,
    patch: ReplanPatch,
    registry: ToolRegistry,
    max_steps: int | None,
) -> ReplanDecision:
    """Validate a replacement graph on a copy before any persisted state changes."""
    if patch.action is ReplanAction.INSERT and not patch.steps:
        raise PlanValidationError("An insert patch requires recovery steps")
    if patch.action is not ReplanAction.INSERT and patch.steps:
        raise PlanValidationError("Only insert patches can provide recovery steps")
    candidate = Plan.from_dict(plan.to_dict())
    index = next((i for i, step in enumerate(candidate.steps) if step.id == failed_id), None)
    if index is None or candidate.steps[index].status is not StepStatus.FAILED:
        raise PlanValidationError(f"Replan target {failed_id!r} must be a failed step")
    failed = candidate.steps[index]
    if patch.action is ReplanAction.ABORT:
        return ReplanDecision(patch, candidate.steps)

    _restore_failure_skips(candidate, failed_id)
    if patch.action is ReplanAction.INSERT:
        existing = {step.id for step in candidate.steps}
        recovery: list[Step] = []
        for original in patch.steps:
            step = Step.from_dict(original.to_dict())
            if step.id in existing:
                raise PlanValidationError(f"Recovery step ID already exists: {step.id}")
            existing.add(step.id)
            if (
                step.status is not StepStatus.PENDING or step.attempts != 0 or step.result is not None
                or step.error is not None or step.started_at is not None or step.finished_at is not None
            ):
                raise PlanValidationError(f"Recovery step {step.id} must have empty runtime state")
            if failed_id in step.depends_on:
                raise PlanValidationError(f"Recovery step {step.id} cannot depend on the failed step")
            for tool in (step.tool, step.verify.tool if step.verify is not None else None):
                if tool is not None and not registry.available_for_planning(tool):
                    raise PlanValidationError(f"Recovery step {step.id}: tool {tool!r} is unavailable")
            step.depends_on = list(dict.fromkeys([*failed.depends_on, *step.depends_on]))
            recovery.append(step)
        failed.depends_on.extend(step.id for step in recovery)
        candidate.steps[index:index] = recovery

    _reset_failed(failed)
    validate_plan(candidate, registry, max_steps=max_steps)
    for step in candidate.steps:
        if step.kind is StepKind.TOOL and step.tool is not None:
            spec = registry.get(step.tool)
            step.risk = classify(spec.risk, step.risk, network=spec.network)
    return ReplanDecision(patch, candidate.steps)


def request_replan(
    provider: Provider,
    plan: Plan,
    failed: Step,
    registry: ToolRegistry,
    max_steps: int,
) -> ReplanDecision:
    system, user = replan_prompt(plan, failed, registry, max_steps)

    def validate(value: JsonValue) -> ReplanDecision:
        # A structurally valid patch that exceeds the current step budget is
        # checkpointed by the executor and can be applied after the limit is raised.
        return apply_patch(plan, failed.id, ReplanPatch.from_json(value), registry, None)

    return complete_validated_json(provider, system, user, validate, max_tokens=8192)
