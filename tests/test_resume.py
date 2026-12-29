from __future__ import annotations

from dataclasses import replace
import multiprocessing
from multiprocessing.connection import Connection
from pathlib import Path
import sys

import pytest

from forge.config import Config
from forge.errors import LockTimeoutError
from forge.events import Event, EventBus
from forge.llm.router import LLMRouter
from forge.planner.executor import Executor
from forge.planner.schema import Plan, PlanStatus, Step, StepStatus, Verification, VerifyKind
from forge.planner.store import PlanStore
from forge.shield.consent import ConsentManager
from forge.storage import JsonObject
from forge.tools.registry import ToolRegistry, build_registry
from forge.tools.types import ToolContext, ToolHandler, ToolResult
from tests.fake_host import FakeHost
from tests.test_shield import RecordingPrompt


def _config(data_dir: Path) -> Config:
    return Config(data_dir=data_dir, max_steps=20, step_timeout=15)


def _crash_worker(
    data_dir: Path, plan_id: str, tool_name: str, crash_point: str, connection: Connection
) -> None:
    config = _config(data_dir)
    source = build_registry()
    registry = ToolRegistry()

    def wait_for_kill() -> None:
        connection.send("ready")
        connection.recv()

    for name in source.names:
        spec = source.get(name)
        if name == tool_name and crash_point == "after_effect":
            def wrapped(context: ToolContext, args: JsonObject, handler: ToolHandler = spec.handler) -> ToolResult:
                result = handler(context, args)
                wait_for_kill()
                return result

            spec = replace(spec, handler=wrapped)
        registry.register(spec)

    events = EventBus()
    if crash_point == "before_effect":
        def on_started(event: Event) -> None:
            if event.payload.get("tool") == tool_name:
                wait_for_kill()

        events.subscribe("tool.started", on_started)

    executor = Executor(
        config, registry, LLMRouter(FakeHost(), FakeHost()),
        consent=ConsentManager(config, yes=True, prompt=lambda request: True), events=events,
    )
    if crash_point == "after_log":
        original_write = executor.logs.write

        def write_and_wait(
            plan_id: str, step_id: str, attempt_id: str, invocation_id: str,
            role: str, tool: str, result: ToolResult, timestamp: float,
        ) -> None:
            original_write(plan_id, step_id, attempt_id, invocation_id, role, tool, result, timestamp)
            if tool == tool_name:
                wait_for_kill()

        executor.logs.write = write_and_wait

    try:
        executor.run(plan_id)
    finally:
        connection.close()


def _stop_at(
    config: Config, plan_id: str, tool: str, crash_point: str, *, verify_run_lock: bool = False
) -> None:
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(
        target=_crash_worker, args=(config.data_dir, plan_id, tool, crash_point, child)
    )
    process.start()
    child.close()
    try:
        assert parent.poll(15), f"Worker did not reach crash point {crash_point}"
        assert parent.recv() == "ready"
        if verify_run_lock:
            with pytest.raises(LockTimeoutError):
                with PlanStore(config).execution_lock(plan_id):
                    pytest.fail("Another process acquired the active plan's execution lock")
        process.kill()
        process.join(timeout=10)
        assert not process.is_alive()
        assert process.exitcode != 0
    finally:
        parent.close()
        if process.is_alive():
            process.kill()
            process.join(timeout=5)


def _resume(config: Config, plan_id: str, prompt: RecordingPrompt) -> Plan:
    return Executor(
        config, build_registry(), LLMRouter(FakeHost(), FakeHost()),
        consent=ConsentManager(config, yes=True, prompt=prompt),
    ).resume(plan_id)


def _append_plan(workspace: Path) -> Plan:
    return Plan(
        "plan_test", "Create and append a line", workspace,
        [
            Step("s1", "Create", tool="write_file", args={"path": "a.txt", "content": "initial\n"}),
            Step("s2", "Append", tool="append_file", args={"path": "a.txt", "content": "once\n"},
                 depends_on=["s1"], verify=Verification(VerifyKind.CONTAINS, path="a.txt", text="once")),
            Step("s3", "Inspect", tool="read_file", args={"path": "a.txt"}, depends_on=["s2"]),
        ],
        status=PlanStatus.READY,
    )


def test_kill_after_append_effect_reconciles_without_duplication(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    store = PlanStore(config, build_registry())
    plan = store.create(_append_plan(workspace))
    _stop_at(config, plan.id, "append_file", "after_effect", verify_run_lock=True)
    checkpoint = store.load(plan.id)
    assert checkpoint.status is PlanStatus.RUNNING
    assert checkpoint.steps[0].status is StepStatus.DONE
    assert checkpoint.steps[1].status is StepStatus.RUNNING
    assert checkpoint.tool_calls == 2
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "initial\nonce\n"

    prompt = RecordingPrompt(False)
    completed = _resume(config, plan.id, prompt)
    assert completed.status is PlanStatus.DONE, completed.log
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "initial\nonce\n"
    assert completed.tool_calls == 3
    assert completed.steps[0].attempts == 1
    assert completed.steps[1].attempts == 1
    assert completed.steps[1].result["characters_appended"] == 5
    assert any(entry.get("recovered") is True and entry.get("step_id") == "s2" for entry in completed.log)
    assert not prompt.requests


def test_kill_before_effect_replays_safe_atomic_append_once(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    store = PlanStore(config, build_registry())
    plan = store.create(_append_plan(workspace))
    _stop_at(config, plan.id, "append_file", "before_effect")
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "initial\n"
    completed = _resume(config, plan.id, RecordingPrompt(False))
    assert completed.status is PlanStatus.DONE
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "initial\nonce\n"
    assert completed.tool_calls == 4
    assert completed.steps[0].attempts == completed.steps[1].attempts == 1


def _command_plan(workspace: Path, verification: Verification) -> Plan:
    command = [
        sys.executable, "-c",
        "from pathlib import Path; p=Path('output.txt'); "
        "p.write_text((p.read_text() if p.exists() else '')+'once\\n'); print('finished')",
    ]
    return Plan(
        "plan_command", "Run a local command", workspace,
        [Step("s1", "Execute", tool="execute_command", args={"command": command},
              verify=verification)],
        status=PlanStatus.READY,
    )


def test_kill_after_durable_output_restores_full_command_result(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    store = PlanStore(config, build_registry())
    plan = store.create(_command_plan(workspace, Verification(VerifyKind.EXIT_ZERO)))
    _stop_at(config, plan.id, "execute_command", "after_log")
    checkpoint = store.load(plan.id)
    assert checkpoint.steps[0].status is StepStatus.RUNNING
    assert checkpoint.steps[0].result is None
    prompt = RecordingPrompt(False)
    completed = _resume(config, plan.id, prompt)
    assert completed.status is PlanStatus.DONE
    assert completed.tool_calls == 1
    assert completed.steps[0].result["stdout"].strip() == "finished"
    assert (workspace / "output.txt").read_text(encoding="utf-8") == "once\n"
    assert not prompt.requests


def test_ambiguous_command_replay_never_autoapproved(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    store = PlanStore(config, build_registry())
    plan = store.create(_command_plan(workspace, Verification(VerifyKind.EXIT_ZERO)))
    _stop_at(config, plan.id, "execute_command", "after_effect")
    assert (workspace / "output.txt").read_text(encoding="utf-8") == "once\n"
    denied = RecordingPrompt(False)
    paused = _resume(config, plan.id, denied)
    assert paused.status is PlanStatus.PAUSED, paused.log
    assert paused.tool_calls == 1
    assert (workspace / "output.txt").read_text(encoding="utf-8") == "once\n"
    assert len(denied.requests) == 1
    assert "may already have run" in denied.requests[0].preview

    approved = RecordingPrompt(True)
    completed = _resume(config, plan.id, approved)
    assert completed.status is PlanStatus.DONE
    assert completed.tool_calls == 2
    assert (workspace / "output.txt").read_text(encoding="utf-8") == "once\nonce\n"
    assert len(approved.requests) == 1


def test_direct_verifier_reconciles_interrupted_command_without_fabricating_output(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    store = PlanStore(config, build_registry())
    plan = store.create(_command_plan(workspace, Verification(VerifyKind.FILE_EXISTS, path="output.txt")))
    _stop_at(config, plan.id, "execute_command", "after_effect")
    prompt = RecordingPrompt(False)
    completed = _resume(config, plan.id, prompt)
    assert completed.status is PlanStatus.DONE, completed.log
    assert completed.tool_calls == 1
    assert (workspace / "output.txt").read_text(encoding="utf-8") == "once\n"
    assert completed.steps[0].result["recovered"] is True
    assert "stdout" not in completed.steps[0].result
    assert not prompt.requests


def test_changed_file_requires_explicit_approval_for_ambiguous_append_replay(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    plan = PlanStore(config, build_registry()).create(_append_plan(workspace))
    _stop_at(config, plan.id, "append_file", "after_effect")
    (workspace / "a.txt").write_text("externally changed\n", encoding="utf-8")
    prompt = RecordingPrompt(False)
    paused = _resume(config, plan.id, prompt)
    assert paused.status is PlanStatus.PAUSED
    assert prompt.requests[0].risk.value == "high"
    assert prompt.requests[0].tool == "append_file"
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "externally changed\n"


def test_kill_during_verifier_preserves_successful_primary_effect(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    command = [sys.executable, "-c", "print('verification')"]
    plan = Plan(
        "plan_verify", "Append and verify", workspace,
        [Step("s1", "Append", tool="append_file", args={"path": "a.txt", "content": "once\n"},
              verify=Verification(VerifyKind.TOOL, tool="execute_command", args={"command": command}))],
        status=PlanStatus.READY,
    )
    PlanStore(config, build_registry()).create(plan)
    _stop_at(config, plan.id, "execute_command", "after_effect")
    paused = _resume(config, plan.id, RecordingPrompt(False))
    assert paused.status is PlanStatus.PAUSED
    assert paused.tool_calls == 2
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "once\n"
    complete = _resume(config, plan.id, RecordingPrompt(True))
    assert complete.status is PlanStatus.DONE
    assert complete.tool_calls == 3
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "once\n"


def test_interrupted_patch_is_reconciled_without_failed_occurrence_count_retry(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.txt").write_text("old", encoding="utf-8")
    config = _config(tmp_path / "data")
    plan = Plan(
        "plan_patch", "Patch file", workspace,
        [Step("s1", "Patch", tool="patch_file", args={"path": "a.txt", "find": "old", "replace": "new"},
              verify=Verification(VerifyKind.CONTAINS, path="a.txt", text="new"))],
        status=PlanStatus.READY,
    )
    PlanStore(config, build_registry()).create(plan)
    _stop_at(config, plan.id, "patch_file", "after_effect")
    completed = _resume(config, plan.id, RecordingPrompt(False))
    assert completed.status is PlanStatus.DONE
    assert completed.tool_calls == 1
    assert completed.steps[0].result["replacements"] == 1
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "new"


def test_interrupted_deletion_recovers_from_absence_without_new_high_prompt(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "temporary.txt").write_text("remove", encoding="utf-8")
    config = _config(tmp_path / "data")
    plan = Plan(
        "plan_delete", "Remove temporary file", workspace,
        [Step("s1", "Delete", tool="delete_path", args={"path": "temporary.txt"})],
        status=PlanStatus.READY,
    )
    PlanStore(config, build_registry()).create(plan)
    _stop_at(config, plan.id, "delete_path", "after_effect")
    prompt = RecordingPrompt(False)
    completed = _resume(config, plan.id, prompt)
    assert completed.status is PlanStatus.DONE
    assert completed.tool_calls == 1 and completed.steps[0].result["deleted"] is True
    assert not (workspace / "temporary.txt").exists()
    assert not prompt.requests
