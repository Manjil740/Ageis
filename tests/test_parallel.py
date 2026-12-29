from __future__ import annotations

from dataclasses import replace
import multiprocessing
from pathlib import Path
from threading import Barrier
import time

from forge.config import Config
from forge.events import EventBus
from forge.llm.router import LLMRouter
from forge.planner.executor import ControlAction, Executor
from forge.planner.schema import Plan, PlanStatus, Step, StepStatus, Verification, VerifyKind
from forge.planner.store import PlanStore
from forge.shield.consent import ConsentManager
from forge.tools.registry import ToolRegistry, build_registry
from tests.fake_host import FakeHost


def _build(root: Path, *, workers: int = 2, budget: int = 20) -> tuple[Config, Path]:
    config = Config(data_dir=root / "data", parallel_workers=workers, max_tool_calls=budget, max_replans=0)
    workspace = root / "workspace"
    workspace.mkdir(exist_ok=True)
    return config, workspace


def _executor(config: Config, registry=None, **kwargs) -> Executor:
    return Executor(
        config, registry or build_registry(), LLMRouter(FakeHost(), FakeHost()),
        consent=kwargs.pop("consent", ConsentManager(config, yes=True)), **kwargs,
    )


def _writes(workspace: Path, *, same: bool = False, append: bool = False) -> Plan:
    tool = "append_file" if append else "write_file"
    second_path = "a.txt" if same else "b.txt"
    return Plan("plan_parallel", "Independent files", workspace, [
        Step("s1", "First", tool=tool, args={"path": "a.txt", "content": "first\n"},
             verify=Verification(VerifyKind.CONTAINS, path="a.txt", text="first")),
        Step("s2", "Second", tool=tool, args={"path": second_path, "content": "second\n"},
             verify=Verification(VerifyKind.CONTAINS, path=second_path, text="second")),
        Step("s3", "Check first", tool="read_file", args={"path": "a.txt"}, depends_on=["s1", "s2"]),
    ], status=PlanStatus.READY)


def test_independent_writes_actually_overlap_and_dependencies_wait(tmp_path: Path) -> None:
    config, workspace = _build(tmp_path)
    original = build_registry()
    registry = ToolRegistry()
    barrier = Barrier(2, timeout=3)
    write = original.get("write_file")

    def overlap(context, args):
        barrier.wait()
        return write.handler(context, args)

    for name in original.names:
        spec = original.get(name)
        registry.register(replace(spec, handler=overlap) if name == "write_file" else spec)
    result = _executor(config, registry).run(_writes(workspace))
    assert result.status is PlanStatus.DONE
    assert (workspace / "a.txt").read_text() == "first\n"
    assert (workspace / "b.txt").read_text() == "second\n"
    assert result.tool_calls == 3
    started = [(i, entry["step_id"]) for i, entry in enumerate(result.log) if entry["event"] == "tool.started"]
    first_result = next(i for i, entry in enumerate(result.log) if entry["event"] == "tool.returned")
    assert [step for _, step in started] == ["s1", "s2", "s3"]
    assert started[1][0] < first_result
    assert started[2][0] > max(i for i, entry in enumerate(result.log) if entry["event"] == "step.done" and entry["step_id"] in {"s1", "s2"})


def test_conflicting_files_and_default_serial_schedule(tmp_path: Path) -> None:
    for index, (workers, same) in enumerate(((2, True), (1, False))):
        root = tmp_path / str(index)
        root.mkdir()
        config, workspace = _build(root, workers=workers)
        result = _executor(config).run(_writes(workspace, same=same))
        assert result.status is PlanStatus.DONE
        events = [(entry["event"], entry.get("step_id")) for entry in result.log]
        assert events.index(("step.done", "s1")) < events.index(("tool.started", "s2"))
        if same:
            assert (workspace / "a.txt").read_text() == "second\n"


def test_parallel_preapproval_does_not_run_earlier_actions_after_denial(tmp_path: Path) -> None:
    config, workspace = _build(tmp_path)
    plan = _writes(workspace)
    plan.steps[1].tool = "append_file"
    consent = ConsentManager(config, prompt=lambda request: request.tool == "write_file")
    result = _executor(config, consent=consent).run(plan)
    assert result.status is PlanStatus.PAUSED
    assert result.tool_calls == 0 and not list(workspace.iterdir())
    resumed = _executor(config).resume(plan.id)
    assert resumed.status is PlanStatus.DONE
    assert (workspace / "b.txt").read_text() == "second\n"


def test_parallel_reserves_tool_budget_without_overshoot(tmp_path: Path) -> None:
    config, workspace = _build(tmp_path, budget=1)
    result = _executor(config).run(_writes(workspace))
    assert result.status is PlanStatus.FAILED and result.tool_calls == 1
    assert (workspace / "a.txt").is_file()
    assert not (workspace / "b.txt").exists()


def test_parallel_pause_checkpoints_results_before_resuming(tmp_path: Path) -> None:
    config, workspace = _build(tmp_path)
    events = EventBus()
    paused_requested = False

    def request_pause(event) -> None:
        nonlocal paused_requested
        if event.name == "tool.returned":
            paused_requested = True

    events.subscribe("*", request_pause)
    plan = _writes(workspace, append=True)
    result = _executor(
        config, events=events,
        control=lambda _: ControlAction.PAUSE if paused_requested else None,
    ).run(plan)
    assert result.status is PlanStatus.PAUSED
    assert result.tool_calls == 2
    assert (workspace / "a.txt").read_text() == "first\n"
    assert (workspace / "b.txt").read_text() == "second\n"
    resumed = _executor(replace(config, parallel_workers=1)).resume(plan.id)
    assert resumed.status is PlanStatus.DONE and resumed.tool_calls == 3
    assert (workspace / "a.txt").read_text() == "first\n"
    assert (workspace / "b.txt").read_text() == "second\n"


def _interrupted_worker(data: Path, plan_id: str, connection) -> None:
    config = Config(data_dir=data, parallel_workers=2)
    events = EventBus()

    def watch(event) -> None:
        if event.name == "tool.returned":
            connection.send("effect persisted")
            time.sleep(30)

    events.subscribe("*", watch)
    _executor(config, events=events).run(plan_id)


def test_parallel_abrupt_death_resumes_serially_without_duplicate_appends(tmp_path: Path) -> None:
    config, workspace = _build(tmp_path)
    plan = _writes(workspace, append=True)
    store = PlanStore(config, build_registry())
    store.create(plan)
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_interrupted_worker, args=(config.data_dir, plan.id, child))
    process.start()
    child.close()
    try:
        assert parent.poll(12) and parent.recv() == "effect persisted"
        interrupted = store.load(plan.id)
        assert sum(step.status is StepStatus.RUNNING for step in interrupted.steps) == 2
    finally:
        if process.is_alive():
            process.kill()
        process.join(timeout=5)
        parent.close()
    result = _executor(replace(config, parallel_workers=1)).resume(plan.id)
    assert result.status is PlanStatus.DONE
    assert (workspace / "a.txt").read_text() == "first\n"
    assert (workspace / "b.txt").read_text() == "second\n"
