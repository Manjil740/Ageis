from __future__ import annotations

import multiprocessing
from multiprocessing.connection import Connection
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from forge.config import Config
from forge.events import Event, EventBus
from forge.llm.router import LLMRouter
from forge.planner.control import ControlCommand, ControlStore
from forge.planner.executor import ControlAction
from forge.planner.schema import Plan, PlanStatus, Step, StepStatus, Verification, VerifyKind
from forge.planner.store import PlanStore
from forge.service import ControlResult, PlanService
from forge.tools.registry import build_registry
from tests.fake_host import FakeHost


def _config(data: Path) -> Config:
    return Config(data_dir=data, max_steps=20, step_timeout=20)


def _service(config: Config) -> PlanService:
    return PlanService(config, router=LLMRouter(FakeHost(), FakeHost()))


def _worker(data: Path, plan_id: str, watch_event: str, connection: Connection) -> None:
    service = _service(_config(data))
    events = EventBus()
    sent = False

    def report(event: Event) -> None:
        nonlocal sent
        if not sent and event.name == watch_event and event.payload.get("step_id") == "s2":
            sent = True
            connection.send("running")

    events.subscribe("*", report)
    result = service.run(plan_id, yes=True, prompt=lambda request: True, events=events)
    connection.send(result.status.value)
    connection.close()


def _wait_status(store: PlanStore, plan_id: str, status: PlanStatus, timeout: float = 8) -> Plan:
    deadline = time.monotonic() + timeout
    current = store.load(plan_id)
    while current.status is not status and time.monotonic() < deadline:
        time.sleep(0.04)
        current = store.load(plan_id)
    assert current.status is status, current.log[-5:]
    return current


def _start_worker(config: Config, plan_id: str, event: str) -> tuple[multiprocessing.Process, Connection]:
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_worker, args=(config.data_dir, plan_id, event, child))
    process.start()
    child.close()
    try:
        assert parent.poll(12), "Runner did not reach expected state"
        assert parent.recv() == "running"
        return process, parent
    except BaseException:
        if process.is_alive():
            process.kill()
            process.join(timeout=5)
        parent.close()
        raise


def _finish_worker(process: multiprocessing.Process, connection: Connection, status: str) -> None:
    assert connection.poll(12)
    assert connection.recv() == status
    process.join(timeout=5)
    assert process.exitcode == 0


def _cleanup(process: multiprocessing.Process, connection: Connection) -> None:
    connection.close()
    if process.is_alive():
        process.kill()
        process.join(timeout=5)


def test_control_state_atomic_revisions_and_abort_is_terminal(tmp_path: Path) -> None:
    store = ControlStore(_config(tmp_path / "data"))
    assert store.read("plan_test").command is ControlCommand.RUN
    first = store.request("plan_test", ControlCommand.PAUSE)
    assert first.revision == 1 and store.action("plan_test") is ControlAction.PAUSE
    second = store.request("plan_test", ControlCommand.RUN)
    assert second.revision == 2 and store.action("plan_test") is None
    aborted = store.request("plan_test", ControlCommand.ABORT)
    assert aborted.revision == 3
    assert store.request("plan_test", ControlCommand.RUN) == aborted
    assert store.action("plan_test") is ControlAction.ABORT


def test_external_pause_resume_during_running_command(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    service = _service(config)
    plan = service.store.create(Plan(
        "plan_live", "Pause and resume", workspace,
        [
            Step("s1", "Append once", tool="append_file", args={"path": "once.txt", "content": "once\n"}),
            Step("s2", "Long command", tool="execute_command", args={
                "command": [sys.executable, "-c", "import time; time.sleep(2); print('done')"]
            }, depends_on=["s1"], verify=Verification(VerifyKind.EXIT_ZERO)),
            Step("s3", "Finish", tool="status", depends_on=["s2"]),
        ], status=PlanStatus.READY,
    ))
    process, connection = _start_worker(config, plan.id, "tool.started")
    try:
        assert service.stop(plan.id, ControlAction.PAUSE).pending
        paused = _wait_status(service.store, plan.id, PlanStatus.PAUSED)
        assert process.is_alive()
        assert paused.steps[0].status is StepStatus.DONE
        assert paused.steps[1].status is StepStatus.RUNNING
        resumed = service.resume(plan.id)
        assert isinstance(resumed, ControlResult) and resumed.pending
        _finish_worker(process, connection, "done")
        final = service.store.load(plan.id)
        assert all(step.status is StepStatus.DONE for step in final.steps)
        assert (workspace / "once.txt").read_text(encoding="utf-8") == "once\n"
        assert final.steps[0].attempts == 1
        assert any(event["event"] == "plan.resumed" for event in final.log)
    finally:
        _cleanup(process, connection)


def test_external_abort_terminates_running_command(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    service = _service(config)
    plan = service.store.create(Plan(
        "plan_abort", "Abort command", workspace,
        [
            Step("s1", "Status", tool="status"),
            Step("s2", "Wait", tool="execute_command", args={"command": [
                sys.executable, "-c", "import time; from pathlib import Path; time.sleep(8); Path('late').touch()"
            ]}, depends_on=["s1"]),
            Step("s3", "Finish", tool="status", depends_on=["s2"]),
        ],
        status=PlanStatus.READY,
    ))
    process, connection = _start_worker(config, plan.id, "tool.started")
    try:
        start = time.monotonic()
        assert service.stop(plan.id, ControlAction.ABORT).pending
        _finish_worker(process, connection, "aborted")
        assert time.monotonic() - start < 6
        final = service.store.load(plan.id)
        assert final.status is PlanStatus.ABORTED
        assert final.steps[0].status is StepStatus.DONE
        assert final.steps[2].status is StepStatus.SKIPPED
        assert not (workspace / "late").exists()
    finally:
        _cleanup(process, connection)


def test_pause_during_retry_delay_and_resume(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    service = _service(config)
    plan = service.store.create(Plan(
        "plan_retry", "Retry", workspace,
        [Step("s1", "Status", tool="status"), Step("s2", "Read", tool="read_file",
                                                  args={"path": "ready.txt"}, depends_on=["s1"])],
        status=PlanStatus.READY,
    ))
    process, connection = _start_worker(config, plan.id, "step.retry_wait")
    try:
        service.stop(plan.id, ControlAction.PAUSE)
        _wait_status(service.store, plan.id, PlanStatus.PAUSED)
        (workspace / "ready.txt").write_text("ready", encoding="utf-8")
        service.resume(plan.id)
        _finish_worker(process, connection, "done")
        final = service.store.load(plan.id)
        assert final.steps[0].attempts == 1
        assert final.steps[1].attempts == 2
    finally:
        _cleanup(process, connection)


def test_paused_runner_can_be_restarted_after_process_death(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    service = _service(config)
    plan = service.store.create(Plan(
        "plan_restart", "Restart", workspace,
        [Step("s1", "Append once", tool="append_file", args={"path": "once", "content": "once\n"}),
         Step("s2", "Read", tool="read_file", args={"path": "ready"}, depends_on=["s1"])],
        status=PlanStatus.READY,
    ))
    process, connection = _start_worker(config, plan.id, "step.retry_wait")
    try:
        service.stop(plan.id, ControlAction.PAUSE)
        _wait_status(service.store, plan.id, PlanStatus.PAUSED)
        process.kill()
        process.join(timeout=5)
        assert not process.is_alive()
        (workspace / "ready").write_text("ready", encoding="utf-8")
        resumed = service.resume(plan.id, yes=True, prompt=lambda request: True)
        assert isinstance(resumed, Plan) and resumed.status is PlanStatus.DONE
        assert (workspace / "once").read_text(encoding="utf-8") == "once\n"
        assert resumed.steps[0].attempts == 1
    finally:
        _cleanup(process, connection)


@pytest.mark.skipif(os.name == "nt", reason="Redirected Windows input uses blocking fallback; interactive console polling is native")
def test_external_pause_while_waiting_for_consent(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    config = _config(tmp_path / "data")
    service = _service(config)
    plan = service.store.create(Plan(
        "plan_consent", "Consent", workspace,
        [Step("s1", "Command", tool="execute_command",
              args={"command": [sys.executable, "-c", "from pathlib import Path; Path('approved').touch()"]})],
        status=PlanStatus.READY,
    ))
    environment = {**os.environ, "FORGE_DATA_DIR": str(config.data_dir)}
    process = subprocess.Popen(
        [sys.executable, "-m", "main", "run", plan.id, "--no-color"],
        cwd=tmp_path, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True,
    )
    try:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            current = service.store.load(plan.id)
            if any(item["event"] == "step.prepared" for item in current.log):
                break
            time.sleep(0.04)
        else:
            pytest.fail("The process did not reach its approval prompt")
        service.stop(plan.id, ControlAction.PAUSE)
        paused = _wait_status(service.store, plan.id, PlanStatus.PAUSED)
        assert paused.tool_calls == 0 and not (workspace / "approved").exists()
        assert isinstance(service.resume(plan.id), ControlResult)
        _wait_status(service.store, plan.id, PlanStatus.RUNNING)
        assert process.stdin is not None
        process.stdin.write("y\n")
        process.stdin.flush()
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == 0, (stdout, stderr)
        assert service.store.load(plan.id).status is PlanStatus.DONE
        assert (workspace / "approved").exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
