from __future__ import annotations

import json
from pathlib import Path

import pytest

import main
from forge.config import Config
from forge.llm.router import LLMRouter
from forge.planner.schema import Plan, PlanStatus, Step, StepStatus
from forge.service import PlanService
from forge.shield.classifier import Risk
from forge.shield.consent import ConsentManager
from forge.tools.types import ToolContext
from tests.fake_host import FakeHost
from tests.test_shield import RecordingPrompt


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[PlanService, FakeHost, Path]:
    monkeypatch.chdir(tmp_path)
    config = Config(data_dir=tmp_path / "data", max_replans=0)
    host = FakeHost()
    service = PlanService(config, router=LLMRouter(host, FakeHost()))
    monkeypatch.setattr(main, "load_config", lambda: config)
    monkeypatch.setattr(main, "PlanService", lambda config: service)
    return service, host, tmp_path


def _draft() -> str:
    return json.dumps({"steps": [{
        "id": "s1", "title": "Write file", "tool": "write_file",
        "args": {"path": "hello.txt", "content": "hello\n"},
        "verify": {"kind": "contains", "path": "hello.txt", "text": "hello"},
    }]})


def test_new_plan_only_run_show_and_list(
    cli: tuple[PlanService, FakeHost, Path], capsys: pytest.CaptureFixture[str],
) -> None:
    service, host, root = cli
    host.completions.append(_draft())
    workspace = root / "project"
    assert main.main(["new", "Create hello", "--workspace", str(workspace), "--plan-only", "--no-color"]) == 0
    plan = service.store.list_plans()[0]
    assert plan.status is PlanStatus.READY
    assert not (workspace / "hello.txt").exists()
    assert main.main(["--yes", "run", "--no-color"]) == 0
    assert (workspace / "hello.txt").read_text(encoding="utf-8") == "hello\n"
    completed = service.store.load(plan.id)
    assert completed.status is PlanStatus.DONE
    output = capsys.readouterr().out
    assert "\x1b" not in output and "complete" in output and "Workspace" in output

    assert main.main(["show", plan.id, "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == completed.to_dict()
    assert main.main(["ls", "--json"]) == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing[0]["id"] == plan.id and listing[0]["status"] == "done"


def test_new_defaults_to_fresh_workspace_and_runs(
    cli: tuple[PlanService, FakeHost, Path], capsys: pytest.CaptureFixture[str],
) -> None:
    service, host, root = cli
    host.completions.append(_draft())
    assert main.main(["new", "Hello project", "--yes", "--no-color", "--constraint", "offline"]) == 0
    plan = service.store.list_plans()[0]
    assert plan.workspace.parent == root / "workspaces"
    assert plan.workspace.name.startswith("hello-project-")
    assert (plan.workspace / "hello.txt").is_file()
    assert plan.context.constraints == ["offline"]
    assert plan.status is PlanStatus.DONE
    assert not (root / "hello.txt").exists()
    assert str(plan.workspace) in capsys.readouterr().out


def test_pause_resume_and_abort_inactive_plans(
    cli: tuple[PlanService, FakeHost, Path], capsys: pytest.CaptureFixture[str],
) -> None:
    service, _, root = cli
    workspace = root / "project"
    workspace.mkdir()
    plan = service.store.create(Plan("plan_pause", "Pause", workspace, [Step("s1", "Status", tool="status")],
                                     status=PlanStatus.READY))
    assert main.main(["pause", plan.id]) == 0
    assert service.store.load(plan.id).status is PlanStatus.PAUSED
    assert main.main(["resume", plan.id, "--no-color"]) == 0
    assert service.store.load(plan.id).status is PlanStatus.DONE
    aborted = service.store.create(Plan("plan_abort", "Abort", workspace, [Step("s1", "Status", tool="status")],
                                        status=PlanStatus.READY))
    assert main.main(["abort", aborted.id]) == 0
    final = service.store.load(aborted.id)
    assert final.status is PlanStatus.ABORTED
    assert final.steps[0].status is StepStatus.SKIPPED
    assert main.main(["resume", aborted.id, "--no-color"]) == 4
    assert service.store.load(aborted.id).tool_calls == 0
    assert "aborted" in capsys.readouterr().out


def test_cli_failure_report_and_exit_code(
    cli: tuple[PlanService, FakeHost, Path], capsys: pytest.CaptureFixture[str],
) -> None:
    service, host, root = cli
    host.completions.append(json.dumps({"steps": [
        {"id": "s1", "title": "Read missing", "tool": "read_file", "args": {"path": "missing"}, "max_attempts": 1}
    ]}))
    assert main.main(["new", "Read", "--workspace", str(root / "project"), "--no-color"]) == 1
    assert service.store.list_plans()[0].status is PlanStatus.FAILED
    assert "MAX_REPLANS" in capsys.readouterr().out
    assert main.main(["show", "../missing"]) == 1
    assert "Invalid plan ID" in capsys.readouterr().err


def test_registered_plan_lifecycle_tools(cli: tuple[PlanService, FakeHost, Path]) -> None:
    service, host, root = cli
    workspace = root / "project"
    workspace.mkdir()
    host.completions.append(json.dumps({"steps": [{"id": "s1", "title": "Status", "tool": "status"}]}))
    context = ToolContext(workspace, service.config, plan_service=service)
    prompt = RecordingPrompt(True)
    consent = ConsentManager(service.config, yes=True, prompt=prompt)
    created = service.registry.dispatch("plan_create", {"goal": "Inspect"}, context, consent=consent)
    assert created.ok and isinstance(created.data, dict)
    plan_id = created.data["id"]
    assert isinstance(plan_id, str)
    listed = service.registry.dispatch("plan_list", {}, context, consent=consent)
    assert listed.ok and listed.data[0]["id"] == plan_id
    assert service.registry.dispatch("plan_status", {"plan_id": plan_id}, context, consent=consent).ok
    assert service.registry.dispatch("plan_pause", {"plan_id": plan_id}, context, consent=consent).ok
    assert service.store.load(plan_id).status is PlanStatus.PAUSED
    assert service.registry.dispatch("plan_resume", {"plan_id": plan_id}, context, consent=consent).ok
    assert service.store.load(plan_id).status is PlanStatus.DONE
    assert [request.tool for request in prompt.requests] == ["plan_create", "plan_pause", "plan_resume"]
    assert all(request.risk is Risk.HIGH for request in prompt.requests)


def test_recursive_plan_execution_blocked_before_prompt(cli: tuple[PlanService, FakeHost, Path]) -> None:
    service, _, root = cli
    workspace = root / "project"
    workspace.mkdir()
    context = ToolContext(workspace, service.config, "plan_active", plan_service=service)
    prompt = RecordingPrompt(True)
    consent = ConsentManager(service.config, yes=True, prompt=prompt)
    for tool in ("plan_run", "plan_resume"):
        result = service.registry.dispatch(tool, {"plan_id": "plan_other"}, context, consent=consent)
        assert result.meta["code"] == "blocked"
    assert not prompt.requests


def test_plan_run_and_abort_tools(cli: tuple[PlanService, FakeHost, Path]) -> None:
    service, _, root = cli
    workspace = root / "project"
    workspace.mkdir()
    for plan_id in ("plan_run_tool", "plan_abort_tool"):
        service.store.create(Plan(plan_id, "Inspect", workspace, [Step("s1", "Inspect", tool="status")],
                                  status=PlanStatus.READY))
    context = ToolContext(workspace, service.config, plan_service=service)
    prompt = RecordingPrompt(True)
    consent = ConsentManager(service.config, yes=True, prompt=prompt)
    assert service.registry.dispatch("plan_run", {"plan_id": "plan_run_tool"}, context, consent=consent).ok
    assert service.registry.dispatch("plan_abort", {"plan_id": "plan_abort_tool"}, context, consent=consent).ok
    assert service.store.load("plan_run_tool").status is PlanStatus.DONE
    assert service.store.load("plan_abort_tool").status is PlanStatus.ABORTED
    assert [request.tool for request in prompt.requests] == ["plan_run", "plan_abort"]
