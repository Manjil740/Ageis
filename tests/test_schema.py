from __future__ import annotations

from pathlib import Path

import pytest

from forge.errors import PlanValidationError, ToolValidationError
from forge.planner.schema import (
    PLAN_FIELDS,
    STEP_FIELDS,
    Plan,
    PlanContext,
    PlanStatus,
    Step,
    StepKind,
    StepStatus,
    ToolAssertion,
    Verification,
    VerifyKind,
    cascade_failed_steps,
    new_plan_id,
    next_ready_step,
    validate_plan,
)
from forge.shield.classifier import Risk
from forge.storage import JsonObject, JsonValue
from forge.tools.registry import build_registry


def _step(step_id: str, dependencies: list[str] | None = None, **kwargs: object) -> Step:
    return Step(step_id, f"Do {step_id}", "test step", tool="status", depends_on=dependencies or [], **kwargs)


def _plan(tmp_path: Path, steps: list[Step]) -> Plan:
    return Plan("plan_test", "Build a project", tmp_path, steps, status=PlanStatus.READY)


def test_exact_plan_and_step_json_contract(tmp_path: Path) -> None:
    step = Step(
        "s1", "Write file", "Create a source file", tool="write_file",
        args={"path": "a.py", "content": "print('hi')"}, risk=Risk.MEDIUM,
        verify=Verification(VerifyKind.CONTAINS, path="a.py", text="print"),
        attempts=1, status=StepStatus.DONE, result={"path": "a.py"},
        started_at=1.0, finished_at=2.0,
    )
    plan = Plan(
        new_plan_id(), "Build a project", tmp_path, [step], status=PlanStatus.DONE,
        context=PlanContext("TestOS", ["offline"], {"language": "Python"}),
        facts={"one": 1}, created_at=1, started_at=1, finished_at=2, tool_calls=1,
        log=[{"t": 2, "event": "step.done", "step_id": "s1"}],
    )
    data = plan.to_dict()
    assert set(data) == PLAN_FIELDS
    raw_steps = data["steps"]
    assert isinstance(raw_steps, list)
    assert set(raw_steps[0]) == STEP_FIELDS
    restored = Plan.from_dict(data)
    assert restored == plan
    assert restored.context.os == "TestOS"
    assert restored.steps[0].verify.kind is VerifyKind.CONTAINS
    validate_plan(restored, build_registry())


def test_serialized_plan_is_independent_from_live_data(tmp_path: Path) -> None:
    plan = _plan(tmp_path, [Step("s1", "Write", tool="write_file", args={"path": "a", "content": "b"})])
    plan.facts["nested"] = {"value": 1}
    data = plan.to_dict()
    assert isinstance(data["facts"], dict)
    data["facts"]["nested"]["value"] = 2
    data["steps"][0]["args"]["content"] = "changed"
    assert plan.facts["nested"] == {"value": 1}
    assert plan.steps[0].args["content"] == "b"


def test_defaults_and_think_step(tmp_path: Path) -> None:
    plan = Plan.from_dict(
        {
            "id": "plan_test", "goal": "Plan a goal", "workspace": str(tmp_path),
            "steps": [{"id": "s1", "title": "Think", "kind": "think", "tool": None}],
        }
    )
    step = plan.steps[0]
    assert plan.status is PlanStatus.DRAFT
    assert step.kind is StepKind.THINK
    assert step.max_attempts == 2
    assert step.attempts == 0
    assert step.status is StepStatus.PENDING
    assert step.args == {}
    assert step.verify is None
    validate_plan(plan, build_registry(), require_pending=True)


def test_dag_accepts_steps_out_of_dependency_order(tmp_path: Path) -> None:
    s3 = _step("s3", ["s2"])
    s1 = _step("s1")
    s2 = _step("s2", ["s1"])
    plan = _plan(tmp_path, [s3, s1, s2])
    validate_plan(plan, build_registry(), max_steps=3)
    assert next_ready_step(plan) is s1
    s1.status = StepStatus.DONE
    assert next_ready_step(plan) is s2
    s2.status = StepStatus.SKIPPED
    assert next_ready_step(plan) is s3
    s3.status = StepStatus.DONE
    assert next_ready_step(plan) is None


def test_scheduler_cascade_transitive_failure(tmp_path: Path) -> None:
    failure = _step("failed", status=StepStatus.FAILED)
    immediate = _step("immediate", ["failed"])
    skipped = _step("skipped", ["immediate"], status=StepStatus.SKIPPED)
    downstream = _step("downstream", ["skipped"])
    unrelated = _step("independent")
    done = _step("already_done", ["failed"], status=StepStatus.DONE)
    plan = _plan(tmp_path, [downstream, failure, unrelated, skipped, immediate, done])
    validate_plan(plan, build_registry())
    changed = cascade_failed_steps(plan, now=42)
    assert changed == [downstream, immediate]
    assert all(step.status is StepStatus.SKIPPED for step in changed)
    assert all(step.error == "Dependency failed: failed" and step.finished_at == 42 for step in changed)
    assert done.status is StepStatus.DONE
    assert next_ready_step(plan) is unrelated
    assert cascade_failed_steps(plan) == []


@pytest.mark.parametrize(
    ("steps", "message"),
    [
        ([_step("s1"), _step("s1")], "Duplicate step ID"),
        ([_step("s1", ["missing"])], "unknown dependency"),
        ([_step("s1", ["s1"])], "cycle"),
        ([_step("s1", ["s2"]), _step("s2", ["s1"])], "cycle"),
        ([_step("s1"), _step("s2", ["s1", "s1"])], "duplicate dependencies"),
        ([Step("s1", "Unknown", tool="unknown")], "Unknown tool"),
        ([Step("s1", "Write", tool="write_file", args={"path": "a"})], "required argument"),
        ([Step("s1", "Think", kind=StepKind.THINK, tool="status")], "think steps cannot"),
        ([Step("s1", "Think", kind=StepKind.THINK, verify=Verification(VerifyKind.EXIT_ZERO))], "exit_zero"),
        ([Step("s1", "Status", tool="status", verify=Verification(VerifyKind.TOOL, tool="missing"))], "Unknown tool"),
        ([], "at least one step"),
    ],
)
def test_invalid_graph_and_tools(tmp_path: Path, steps: list[Step], message: str) -> None:
    with pytest.raises(PlanValidationError, match=message):
        validate_plan(_plan(tmp_path, steps), build_registry())


def test_max_steps_budget(tmp_path: Path) -> None:
    with pytest.raises(PlanValidationError, match="MAX_STEPS is 1"):
        validate_plan(_plan(tmp_path, [_step("s1"), _step("s2")]), build_registry(), max_steps=1)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "../outside"),
        ("title", ""),
        ("kind", "invalid"),
        ("args", []),
        ("depends_on", ["s1", 3]),
        ("deferred", "false"),
        ("max_attempts", 0),
        ("attempts", True),
        ("status", "unknown"),
        ("risk", "critical"),
        ("started_at", -1),
        ("finished_at", "today"),
        ("verify", {"kind": "contains", "path": "a"}),
        ("verify", {"kind": "unknown"}),
        ("verify", {"kind": "tool", "tool": "status", "assert": {"path": "ok"}}),
    ],
)
def test_invalid_step_fields(field: str, value: JsonValue) -> None:
    raw: JsonObject = {"id": "s1", "title": "Read", "tool": "status", field: value}
    with pytest.raises(PlanValidationError):
        Step.from_dict(raw)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("version", 2), ("version", True), ("workspace", "relative"),
        ("id", "../a"), ("id", "CON"), ("goal", ""), ("status", "unknown"),
        ("tool_calls", -1), ("replans", "none"), ("log", [{"event": "missing time"}]),
        ("context", {"constraints": "single string"}),
    ],
)
def test_invalid_plan_fields(tmp_path: Path, field: str, value: JsonValue) -> None:
    raw = _plan(tmp_path, [_step("s1")]).to_dict()
    raw[field] = value
    with pytest.raises(PlanValidationError):
        Plan.from_dict(raw)


def test_template_and_partial_deferred_argument_validation(tmp_path: Path) -> None:
    registry = build_registry()
    s1 = _step("s1")
    s2 = Step("s2", "Deferred write", tool="write_file", args={"path": "a"}, deferred=True, depends_on=["s1"])
    s3 = Step(
        "s3", "Command", tool="execute_command",
        args={"command": "{{steps.s1.result.command}}", "timeout": "{{facts.timeout}}"},
        depends_on=["s2"],
        verify=Verification(
            VerifyKind.TOOL, tool="status", assertion=ToolAssertion("ok", True)
        ),
    )
    validate_plan(_plan(tmp_path, [s3, s2, s1]), registry)
    with pytest.raises(ToolValidationError):
        registry.validate_args("execute_command", s3.args)
    with pytest.raises(ToolValidationError):
        registry.validate_args("write_file", s2.args)


def test_unknown_deferred_args_still_rejected(tmp_path: Path) -> None:
    step = Step("s1", "Deferred", tool="write_file", args={"invalid": "x"}, deferred=True)
    with pytest.raises(PlanValidationError, match="unknown argument"):
        validate_plan(_plan(tmp_path, [step]), build_registry())


def test_step_result_template_requires_dependency(tmp_path: Path) -> None:
    s1 = _step("s1")
    s2 = Step("s2", "Write", tool="write_file", args={"path": "a", "content": "{{steps.s1.result}}"})
    with pytest.raises(PlanValidationError, match="without a dependency"):
        validate_plan(_plan(tmp_path, [s1, s2]), build_registry())
    s2.depends_on = ["s1"]
    validate_plan(_plan(tmp_path, [s1, s2]), build_registry())


def test_verification_can_reference_current_step_result(tmp_path: Path) -> None:
    step = Step(
        "s1", "Write", tool="write_file", args={"path": "a", "content": "b"},
        verify=Verification(VerifyKind.FILE_EXISTS, path="{{steps.s1.result.path}}"),
    )
    validate_plan(_plan(tmp_path, [step]), build_registry())
    step.args["path"] = "{{steps.s1.result.path}}"
    with pytest.raises(PlanValidationError, match="without a dependency"):
        validate_plan(_plan(tmp_path, [step]), build_registry())


def test_new_plan_must_not_have_completed_runtime_steps(tmp_path: Path) -> None:
    step = _step("s1", status=StepStatus.DONE)
    with pytest.raises(PlanValidationError, match="must be pending"):
        validate_plan(_plan(tmp_path, [step]), build_registry(), require_pending=True)
    validate_plan(_plan(tmp_path, [step]), build_registry())
