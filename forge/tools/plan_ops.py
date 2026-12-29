"""Registered plan lifecycle tools."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from forge.errors import PolicyViolationError, ToolValidationError
from forge.planner.executor import ControlAction
from forge.planner.schema import PlanStatus
from forge.shield.classifier import Risk
from forge.storage import JsonObject
from forge.tools.schema import object_schema
from forge.tools.types import PathRule, ToolContext, ToolResult, ToolSpec

if TYPE_CHECKING:
    from forge.service import PlanService


def _service(context: ToolContext) -> PlanService:
    if context.plan_service is not None:
        return context.plan_service
    from forge.service import PlanService

    return PlanService(context.config)


def _outside_execution(context: ToolContext, args: JsonObject) -> JsonObject:
    if context.plan_id is not None:
        raise PolicyViolationError("Running plans cannot launch or resume other plan executions")
    return args


def plan_create(context: ToolContext, args: JsonObject) -> ToolResult:
    path = context.jail.resolve(str(args["workspace"]), for_write=True)
    constraints = args["constraints"]
    if not isinstance(constraints, list):
        raise ToolValidationError("constraints must be an array")
    plan = _service(context).create(str(args["goal"]), Path(path), constraints=constraints)
    return ToolResult.success(plan.to_dict())


def plan_run(context: ToolContext, args: JsonObject) -> ToolResult:
    from forge.service import plan_summary

    _outside_execution(context, args)
    plan_id = args.get("plan_id")
    plan = _service(context).run(plan_id if isinstance(plan_id, str) else None, yes=bool(args["yes"]))
    data = plan_summary(plan)
    return (
        ToolResult.success(data) if plan.status is PlanStatus.DONE
        else ToolResult.failure(str(data.get("reason") or plan.status.value), data=data)
    )


def plan_status(context: ToolContext, args: JsonObject) -> ToolResult:
    plan_id = args.get("plan_id", context.plan_id)
    if not isinstance(plan_id, str):
        raise ToolValidationError("plan_id is required outside a running plan")
    return ToolResult.success(_service(context).store.load(plan_id).to_dict())


def plan_list(context: ToolContext, args: JsonObject) -> ToolResult:
    from forge.service import plan_summary

    return ToolResult.success([plan_summary(plan) for plan in _service(context).store.list_plans()])


def plan_pause(context: ToolContext, args: JsonObject) -> ToolResult:
    return ToolResult.success(_service(context).stop(str(args["plan_id"]), ControlAction.PAUSE).to_dict())


def plan_resume(context: ToolContext, args: JsonObject) -> ToolResult:
    from forge.service import ControlResult, plan_summary

    _outside_execution(context, args)
    resumed = _service(context).resume(str(args["plan_id"]), yes=bool(args["yes"]))
    if isinstance(resumed, ControlResult):
        return ToolResult.success(resumed.to_dict())
    data = plan_summary(resumed)
    return (
        ToolResult.success(data) if resumed.status is PlanStatus.DONE
        else ToolResult.failure(str(data.get("reason") or resumed.status.value), data=data)
    )


def plan_abort(context: ToolContext, args: JsonObject) -> ToolResult:
    return ToolResult.success(_service(context).stop(str(args["plan_id"]), ControlAction.ABORT).to_dict())


_PLAN_ID: JsonObject = {"type": "string", "minLength": 1}
_YES: JsonObject = {"type": "boolean", "default": False}
_TARGET = object_schema({"plan_id": _PLAN_ID}, required=("plan_id",))

TOOLS = (
    ToolSpec(
        "plan_create", "Decompose and persist a new plan without executing it.",
        object_schema(
            {
                "goal": {"type": "string", "minLength": 1},
                "workspace": {"type": "string", "minLength": 1, "default": "."},
                "constraints": {"type": "array", "items": {"type": "string", "minLength": 1}, "default": []},
            },
            required=("goal",),
        ),
        Risk.HIGH, plan_create, paths=(PathRule("workspace", for_write=True),),
    ),
    ToolSpec(
        "plan_run", "Execute a ready plan, or the latest ready plan when no ID is supplied.",
        object_schema({"plan_id": _PLAN_ID, "yes": _YES}), Risk.HIGH, plan_run,
        prepare=_outside_execution,
    ),
    ToolSpec(
        "plan_status", "Read a plan and its checkpointed steps.",
        object_schema({"plan_id": _PLAN_ID}), Risk.LOW, plan_status,
    ),
    ToolSpec("plan_list", "List stored plans and their progress.", object_schema(), Risk.LOW, plan_list),
    ToolSpec("plan_pause", "Request a pause for a plan.", _TARGET, Risk.HIGH, plan_pause),
    ToolSpec(
        "plan_resume", "Resume a paused, failed or interrupted plan.",
        object_schema({"plan_id": _PLAN_ID, "yes": _YES}, required=("plan_id",)),
        Risk.HIGH, plan_resume, prepare=_outside_execution,
    ),
    ToolSpec("plan_abort", "Abort a plan and skip its unfinished steps.", _TARGET, Risk.HIGH, plan_abort),
)
