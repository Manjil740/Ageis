from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

import pytest

from forge.config import Config
from forge.events import Event, EventBus
from forge.llm.router import LLMRouter
from forge.planner.executor import ControlAction, Executor
from forge.planner.results import TRUNCATED, json_size
from forge.planner.schema import (
    Plan, PlanStatus, Step, StepKind, StepStatus, ToolAssertion, Verification, VerifyKind,
)
from forge.planner.store import PlanStore
from forge.planner.verifier import direct_verification, verify_step
from forge.shield.classifier import Risk
from forge.shield.consent import ConsentManager
from forge.storage import JsonObject, read_json
from forge.tools.registry import ToolRegistry, build_registry
from forge.tools.schema import object_schema
from forge.tools.types import ToolContext, ToolResult, ToolSpec
from tests.fake_host import FakeHost
from tests.test_shield import RecordingPrompt


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Config, ToolRegistry, Path]:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return Config(data_dir=tmp_path / "data", max_steps=20, step_timeout=15), build_registry(), workspace


def _plan(workspace: Path, steps: list[Step]) -> Plan:
    return Plan("plan_test", "Build a working project", workspace, steps, status=PlanStatus.READY)


def _executor(
    config: Config, registry: ToolRegistry, *, plan_host: FakeHost | None = None,
    fast_host: FakeHost | None = None, prompt: RecordingPrompt | None = None,
    delays: list[float] | None = None, events: EventBus | None = None,
) -> Executor:
    return Executor(
        config, registry, LLMRouter(plan_host or FakeHost(), fast_host or FakeHost()),
        consent=ConsentManager(config, yes=prompt is None, prompt=prompt or RecordingPrompt()),
        sleep=delays.append if delays is not None else lambda seconds: None,
        events=events,
    )


def test_multi_step_project_think_defer_templates_and_test_execution(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, registry, workspace = setup
    steps = [
        Step("s1", "Choose module", "Choose a module name", kind=StepKind.THINK),
        Step(
            "s2", "Write addition module", "Implement add", tool="write_file", deferred=True,
            args={"path": "{{facts.module}}"}, depends_on=["s1"],
            verify=Verification(VerifyKind.CONTAINS, path="{{steps.s2.result.path}}", text="def add"),
        ),
        Step(
            "s3", "Write tests", tool="write_file", depends_on=["s2"],
            args={"path": "test_calc.py", "content": (
                "import unittest\nfrom calc import add\n\n"
                "class TestCalc(unittest.TestCase):\n"
                "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"
            )},
            verify=Verification(VerifyKind.FILE_EXISTS, path="test_calc.py"),
        ),
        Step(
            "s4", "Run tests", tool="run_tests", args={"runner": "unittest"}, depends_on=["s3"],
            verify=Verification(VerifyKind.EXIT_ZERO),
        ),
    ]
    fast = FakeHost(completions=[
        '{"result":"Use calc.py","facts":{"module":"calc.py"}}',
        '{"content":"def add(a, b):\\n    return a + b\\n"}',
    ])
    prompt = RecordingPrompt()
    events = EventBus()
    emitted: list[Event] = []
    events.subscribe("*", emitted.append)
    executor = _executor(config, registry, fast_host=fast, prompt=prompt, events=events)
    plan = executor.run(_plan(workspace, steps))
    assert plan.status is PlanStatus.DONE, plan.log
    assert all(step.status is StepStatus.DONE for step in plan.steps)
    assert plan.tool_calls == 3
    assert plan.facts["module"] == "calc.py"
    assert "def add" in (workspace / "calc.py").read_text(encoding="utf-8")
    assert (workspace / "test_calc.py").is_file()
    assert plan.steps[-1].result["exit_code"] == 0
    assert len(fast.completion_requests) == 2
    arg_prompt = json.loads(fast.completion_requests[1].user)
    assert arg_prompt["known_args"] == {"path": "calc.py"}
    assert any(item["id"] == "s1" for item in arg_prompt["prior_steps"])
    assert [request.tool for request in prompt.requests] == ["write_file", "run_tests"]
    assert executor.store.load(plan.id) == plan
    assert [event.name for event in emitted].count("step.done") == 4
    assert emitted[-1].name == "plan.done"
    unchanged = executor.resume(plan.id)
    assert unchanged.to_dict() == plan.to_dict()


def test_direct_and_tool_verifiers(setup: tuple[Config, ToolRegistry, Path]) -> None:
    config, _, workspace = setup
    (workspace / "file.txt").write_text("expected content", encoding="utf-8")
    context = ToolContext(workspace, config)
    assert direct_verification(context, Verification(VerifyKind.FILE_EXISTS, path="file.txt")).ok
    assert direct_verification(context, Verification(VerifyKind.CONTAINS, path="file.txt", text="expected")).ok
    assert direct_verification(context, Verification(VerifyKind.NOT_CONTAINS, path="file.txt", text="absent")).ok
    assert not direct_verification(context, Verification(VerifyKind.NOT_CONTAINS, path="missing", text="x")).ok
    assert not direct_verification(context, Verification(VerifyKind.FILE_EXISTS, path="../outside")).ok

    def dispatch(name: str, args: JsonObject) -> ToolResult:
        return ToolResult.success({"value": 1})

    primary = ToolResult.success({"exit_code": 0})
    assert verify_step(context, Verification(VerifyKind.EXIT_ZERO), primary, dispatch).ok
    assert not verify_step(context, Verification(VerifyKind.EXIT_ZERO), ToolResult.success({"exit_code": False}), dispatch).ok
    verification = Verification(VerifyKind.TOOL, tool="status", assertion=ToolAssertion("data.value", 1))
    assert verify_step(context, verification, primary, dispatch).ok
    verification.assertion = ToolAssertion("data.value", True)
    assert not verify_step(context, verification, primary, dispatch).ok


def test_verification_failure_retries_with_exponential_backoff(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, registry, workspace = setup
    calls = 0

    def handler(context: ToolContext, args: JsonObject) -> ToolResult:
        nonlocal calls
        calls += 1
        (context.workspace / "output.txt").write_text("correct!" if calls == 3 else "wrong", encoding="utf-8")
        return ToolResult.success({"call": calls})

    registry.register(ToolSpec("produce", "Produce test output", object_schema(), Risk.MEDIUM, handler))
    step = Step(
        "s1", "Produce output", tool="produce", max_attempts=3,
        verify=Verification(VerifyKind.CONTAINS, path="output.txt", text="correct!"),
    )
    delays: list[float] = []
    result = _executor(config, registry, delays=delays).run(_plan(workspace, [step]))
    assert result.status is PlanStatus.DONE, result.log
    assert result.steps[0].attempts == 3
    assert result.tool_calls == 3
    assert delays == [1, 3]
    assert result.replans == 0


def test_replan_retry_resets_attempts(setup: tuple[Config, ToolRegistry, Path]) -> None:
    config, registry, workspace = setup
    calls = 0

    def flaky(context: ToolContext, args: JsonObject) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.failure("first failure") if calls == 1 else ToolResult.success("ok")

    registry.register(ToolSpec("flaky", "A scripted tool", object_schema(), Risk.LOW, flaky))
    model = FakeHost(completions=['{"action":"retry","steps":[],"reason":"Transient failure"}'])
    executor = _executor(config, registry, plan_host=model)
    result = executor.run(_plan(workspace, [Step("s1", "Run", tool="flaky", max_attempts=1)]))
    assert result.status is PlanStatus.DONE, result.log
    assert calls == 2
    assert result.replans == 1
    assert result.tool_calls == 2
    assert result.steps[0].attempts == 1


def test_replan_insert_repairs_prerequisites_and_preserves_done_work(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, registry, workspace = setup

    def needs_file(context: ToolContext, args: JsonObject) -> ToolResult:
        return ToolResult.success("found") if (context.workspace / "dependency.txt").is_file() else ToolResult.failure("missing dependency")

    registry.register(ToolSpec("needs_file", "Check a test dependency", object_schema(), Risk.LOW, needs_file))
    duplicate = {"id": "s1", "title": "Duplicate", "tool": "status"}
    recovery = {
        "id": "fix", "title": "Create dependency", "tool": "write_file",
        "args": {"path": "dependency.txt", "content": "ready"},
        "verify": {"kind": "file_exists", "path": "dependency.txt"},
    }
    model = FakeHost(completions=[
        json.dumps({"action": "insert", "steps": [duplicate], "reason": "invalid"}),
        json.dumps({"action": "insert", "steps": [recovery], "reason": "create missing dependency"}),
    ])
    steps = [
        Step("s1", "Inspect", tool="status"),
        Step("s2", "Use dependency", tool="needs_file", depends_on=["s1"], max_attempts=1),
        Step("s3", "Finish", tool="status", depends_on=["s2"]),
    ]
    result = _executor(config, registry, plan_host=model).run(_plan(workspace, steps))
    assert result.status is PlanStatus.DONE, result.log
    assert [step.id for step in result.steps] == ["s1", "fix", "s2", "s3"]
    assert result.steps[1].depends_on == ["s1"]
    assert result.steps[2].depends_on == ["s1", "fix"]
    assert result.steps[0].attempts == 1
    assert len(model.completion_requests) == 2
    assert "Recovery step ID already exists" in model.completion_requests[1].user
    assert result.replans == 1
    assert result.tool_calls == 5


def test_replan_abort_skips_downstream_and_independent_pending_work(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, registry, workspace = setup
    step = Step("s1", "Read missing", tool="read_file", args={"path": "missing"}, max_attempts=1)
    downstream = Step("s2", "After", tool="status", depends_on=["s1"])
    independent = Step("s3", "Independent", tool="status")
    model = FakeHost(completions=['{"action":"abort","steps":[],"reason":"Cannot continue"}'])
    result = _executor(config, registry, plan_host=model).run(_plan(workspace, [step, downstream, independent]))
    assert result.status is PlanStatus.ABORTED
    assert [step.status for step in result.steps] == [StepStatus.FAILED, StepStatus.SKIPPED, StepStatus.SKIPPED]
    assert result.log[-1]["reason"] == "Cannot continue"


def test_replan_budget_is_resumable_after_raising_limit(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, registry, workspace = setup
    from dataclasses import replace
    restricted = replace(config, max_replans=0)
    calls = 0

    def flaky(context: ToolContext, args: JsonObject) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.failure("failed") if calls == 1 else ToolResult.success("ok")

    registry.register(ToolSpec("flaky", "Test recovery", object_schema(), Risk.LOW, flaky))
    plan = _plan(workspace, [
        Step("s1", "Flaky", tool="flaky", max_attempts=1),
        Step("s2", "After", tool="status", depends_on=["s1"]),
    ])
    failed = _executor(restricted, registry).run(plan)
    assert failed.status is PlanStatus.FAILED
    assert failed.steps[1].status is StepStatus.SKIPPED
    assert "MAX_REPLANS" in failed.log[-1]["reason"]
    provider = FakeHost(completions=['{"action":"retry","steps":[],"reason":"Try again"}'])
    restored = _executor(replace(config, max_replans=1), registry, plan_host=provider).resume(plan.id)
    assert restored.status is PlanStatus.DONE, restored.log
    assert all(step.status is StepStatus.DONE for step in restored.steps)
    assert calls == 2


def test_oversized_replan_is_checkpointed_and_applied_after_budget_raise(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, registry, workspace = setup
    from dataclasses import replace
    restricted = replace(config, max_steps=1, max_replans=1)

    def need_file(context: ToolContext, args: JsonObject) -> ToolResult:
        return ToolResult.success("ok") if (workspace / "dependency").is_file() else ToolResult.failure("missing")

    registry.register(ToolSpec("need_file", "Check a dependency", object_schema(), Risk.LOW, need_file))
    model = FakeHost(completions=[json.dumps({
        "action": "insert", "reason": "Create dependency",
        "steps": [{"id": "fix", "title": "Create", "tool": "write_file",
                   "args": {"path": "dependency", "content": "ready"}}],
    })])
    original = _plan(workspace, [Step("s1", "Check", tool="need_file", max_attempts=1)])
    failed = _executor(restricted, registry, plan_host=model).run(original)
    assert failed.status is PlanStatus.FAILED
    assert failed.replans == 1 and len(failed.steps) == 1
    assert "MAX_STEPS" in failed.log[-1]["reason"]
    assert any(item["event"] == "plan.replan_proposed" for item in failed.log)
    completed = _executor(replace(restricted, max_steps=2), registry).resume(original.id)
    assert completed.status is PlanStatus.DONE, completed.log
    assert completed.replans == 1
    assert [step.id for step in completed.steps] == ["fix", "s1"]


def test_tool_call_budget_counts_verifier_and_resumes_without_primary_replay(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, registry, workspace = setup
    from dataclasses import replace
    step = Step(
        "s1", "Append once", tool="append_file", args={"path": "output.txt", "content": "once\n"},
        verify=Verification(VerifyKind.TOOL, tool="read_file", args={"path": "output.txt"},
                            assertion=ToolAssertion("data.content", "once\n")),
    )
    plan = _plan(workspace, [step])
    failed = _executor(replace(config, max_tool_calls=1), registry).run(plan)
    assert failed.status is PlanStatus.FAILED
    assert failed.steps[0].status is StepStatus.RUNNING
    assert failed.tool_calls == 1
    assert "MAX_TOOL_CALLS" in failed.log[-1]["reason"]
    completed = _executor(replace(config, max_tool_calls=2), registry).resume(plan.id)
    assert completed.status is PlanStatus.DONE, completed.log
    assert completed.tool_calls == 2
    assert (workspace / "output.txt").read_text(encoding="utf-8") == "once\n"


def test_step_budget_can_be_raised_and_resumed(setup: tuple[Config, ToolRegistry, Path]) -> None:
    config, registry, workspace = setup
    from dataclasses import replace
    plan = _plan(workspace, [Step("s1", "Status", tool="status"), Step("s2", "Again", tool="status")])
    PlanStore(config, registry).create(plan)
    failed = _executor(replace(config, max_steps=1), registry).run(plan.id)
    assert failed.status is PlanStatus.FAILED
    assert failed.tool_calls == 0
    assert "MAX_STEPS" in failed.log[-1]["reason"]
    complete = _executor(config, registry).resume(plan.id)
    assert complete.status is PlanStatus.DONE
    assert complete.tool_calls == 2


@dataclass
class FakeClock:
    elapsed: float = 0

    def monotonic(self) -> float:
        return self.elapsed

    def now(self) -> float:
        return 1000 + self.elapsed

    def advance(self, seconds: float) -> None:
        self.elapsed += seconds


def test_wall_budget_is_persistent_and_output_is_checkpointed(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, registry, workspace = setup
    from dataclasses import replace
    clock = FakeClock()
    calls = 0

    def slow(context: ToolContext, args: JsonObject) -> ToolResult:
        nonlocal calls
        calls += 1
        clock.advance(6)
        return ToolResult.success("finished")

    registry.register(ToolSpec("slow", "Advance fake wall time", object_schema(), Risk.LOW, slow))
    plan = _plan(workspace, [Step("s1", "Slow", tool="slow")])
    router = LLMRouter(FakeHost(), FakeHost())
    failed = Executor(replace(config, max_wall_seconds=5), registry, router, clock=clock.monotonic,
                      now=clock.now, sleep=clock.advance).run(plan)
    assert failed.status is PlanStatus.FAILED
    assert failed.steps[0].result == "finished"
    assert failed.steps[0].status is StepStatus.RUNNING
    assert "MAX_WALL_SECONDS" in failed.log[-1]["reason"]
    complete = Executor(replace(config, max_wall_seconds=10), registry, router, clock=clock.monotonic,
                        now=clock.now, sleep=clock.advance).resume(plan.id)
    assert complete.status is PlanStatus.DONE
    assert complete.tool_calls == 1 and calls == 1
    assert complete.log[-1]["elapsed_seconds"] == 6


def test_full_output_log_and_bounded_plan_result(setup: tuple[Config, ToolRegistry, Path]) -> None:
    config, registry, workspace = setup
    from dataclasses import replace
    data: JsonObject = {"stdout": "x" * 10000, "stderr": "y" * 5000, "exit_code": 0}
    registry.register(ToolSpec("large", "Large output", object_schema(), Risk.LOW, lambda ctx, args: ToolResult.success(data)))
    executor = _executor(replace(config, result_chars=200), registry)
    result = executor.run(_plan(workspace, [Step("s1", "Large", tool="large", verify=Verification(VerifyKind.EXIT_ZERO))]))
    assert result.status is PlanStatus.DONE
    assert json_size(result.steps[0].result) <= 200
    assert result.steps[0].result["exit_code"] == 0
    assert TRUNCATED in str(result.steps[0].result)
    records = read_json(executor.logs.path_for(result.id, "s1"))
    assert records[0]["result"]["data"] == data


def test_primary_consent_denial_then_explicit_resume(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, registry, workspace = setup
    plan = _plan(workspace, [Step("s1", "Write", tool="write_file", args={"path": "file", "content": "yes"}, max_attempts=1)])
    denied = _executor(config, registry, prompt=RecordingPrompt(False)).run(plan)
    assert denied.status is PlanStatus.PAUSED
    assert denied.steps[0].status is StepStatus.FAILED
    assert denied.tool_calls == 0
    assert not (workspace / "file").exists()
    complete = _executor(config, registry, prompt=RecordingPrompt(True)).resume(plan.id)
    assert complete.status is PlanStatus.DONE
    assert complete.tool_calls == 1 and complete.steps[0].attempts == 1
    assert (workspace / "file").read_text(encoding="utf-8") == "yes"


def test_failure_after_consent_resume_uses_normal_retry(setup: tuple[Config, ToolRegistry, Path]) -> None:
    config, registry, workspace = setup
    calls = 0

    def flaky(context: ToolContext, args: JsonObject) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.failure("transient") if calls == 1 else ToolResult.success("ok")

    registry.register(ToolSpec("high_flaky", "High-risk test", object_schema(), Risk.HIGH, flaky))
    plan = _plan(workspace, [Step("s1", "Try", tool="high_flaky", max_attempts=2)])
    assert _executor(config, registry, prompt=RecordingPrompt(False)).run(plan).status is PlanStatus.PAUSED
    delays: list[float] = []
    completed = _executor(config, registry, prompt=RecordingPrompt(True), delays=delays).resume(plan.id)
    assert completed.status is PlanStatus.DONE, completed.log
    assert completed.steps[0].attempts == 2
    assert calls == 2 and delays == [1]


def test_verifier_consent_denial_resumes_without_duplicate_main_effect(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, registry, workspace = setup
    registry.register(ToolSpec("high_check", "High-risk test verifier", object_schema(), Risk.HIGH,
                               lambda ctx, args: ToolResult.success({"verified": True})))
    plan = _plan(workspace, [
        Step("s1", "Append", tool="append_file", args={"path": "a", "content": "one\n"},
             verify=Verification(VerifyKind.TOOL, tool="high_check")),
    ])
    denied = RecordingPrompt(False)
    executor = Executor(
        config, registry, LLMRouter(FakeHost(), FakeHost()),
        consent=ConsentManager(config, yes=True, prompt=denied),
    )
    paused = executor.run(plan)
    assert paused.status is PlanStatus.PAUSED
    assert paused.tool_calls == 1
    assert (workspace / "a").read_text(encoding="utf-8") == "one\n"
    complete = _executor(config, registry, prompt=RecordingPrompt(True)).resume(plan.id)
    assert complete.status is PlanStatus.DONE, complete.log
    assert complete.tool_calls == 2
    assert (workspace / "a").read_text(encoding="utf-8") == "one\n"


def test_control_hook_pauses_and_resumes(setup: tuple[Config, ToolRegistry, Path]) -> None:
    config, registry, workspace = setup
    plan = _plan(workspace, [Step("s1", "Status", tool="status")])
    executor = Executor(config, registry, LLMRouter(FakeHost(), FakeHost()),
                        control=lambda plan_id: ControlAction.PAUSE)
    assert executor.run(plan).status is PlanStatus.PAUSED
    assert _executor(config, registry).resume(plan.id).status is PlanStatus.DONE


def test_fake_host_in_memory_files_and_tool_verification(setup: tuple[Config, ToolRegistry, Path]) -> None:
    config, registry, workspace = setup
    host = FakeHost()

    def write_fake(context: ToolContext, args: JsonObject) -> ToolResult:
        host.write_text("virtual.txt", "in memory")
        return ToolResult.success()

    def read_fake(context: ToolContext, args: JsonObject) -> ToolResult:
        return ToolResult.success({"content": host.read_text("virtual.txt")})

    registry.register(ToolSpec("fake_write", "Write fake file", object_schema(), Risk.MEDIUM, write_fake))
    registry.register(ToolSpec("fake_read", "Read fake file", object_schema(), Risk.LOW, read_fake))
    step = Step("s1", "Write virtual file", tool="fake_write",
                verify=Verification(VerifyKind.TOOL, tool="fake_read", assertion=ToolAssertion("data.content", "in memory")))
    result = _executor(config, registry).run(_plan(workspace, [step]))
    assert result.status is PlanStatus.DONE
    assert result.tool_calls == 2
    assert host.files == {"virtual.txt": "in memory"}
    assert not list(workspace.iterdir())
