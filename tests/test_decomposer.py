from __future__ import annotations

import json
from pathlib import Path

import pytest

from forge.config import Config
from forge.errors import DecompositionError, LLMConnectionError
from forge.llm.router import LLMRouter, build_router
from forge.planner.decomposer import Decomposer
from forge.planner.prompts import snapshot_workspace
from forge.planner.schema import PlanStatus, StepStatus, validate_plan
from forge.shield.classifier import Risk
from forge.storage import JsonObject, JsonValue
from forge.tools.registry import ToolRegistry, build_registry
from forge.tools.types import ToolContext
from tests.fake_host import FakeHost, HTTPReply


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Config, ToolRegistry, Path]:
    workspace = tmp_path / "project"
    workspace.mkdir()
    return Config(data_dir=tmp_path / "forge-data", max_steps=8), build_registry(), workspace


def _draft_step(step_id: str = "s1") -> JsonObject:
    return {"id": step_id, "title": "Inspect workspace", "detail": "Find files", "tool": "list_directory"}


def _decomposer(setup: tuple[Config, ToolRegistry, Path], host: FakeHost) -> Decomposer:
    config, registry, _ = setup
    return Decomposer(config, LLMRouter(host, FakeHost()), registry)


def test_exact_literal_file_goal_uses_verified_plan_without_model(setup):
    _, _, workspace = setup
    host = FakeHost(completions=[])
    plan = _decomposer(setup, host).decompose('Create hello.txt containing exactly Hello from Forge and verify its content.', workspace)
    assert len(plan.steps) == 1
    step = plan.steps[0]
    assert step.tool == 'write_file' and step.args == {'path': 'hello.txt', 'content': 'Hello from Forge'}
    assert step.verify.tool == 'read_file' and step.verify.assertion.equals == 'Hello from Forge'


def test_scripted_goal_produces_valid_persisted_dag(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    draft: JsonObject = {
        "steps": [
            {
                "id": "s1", "title": "Create test directory", "detail": "Organize API tests",
                "tool": "make_dir", "args": {"path": "tests"},
            },
            {
                "id": "s2", "title": "Write Flask application", "detail": "Implement TODO CRUD endpoints",
                "tool": "write_file", "args": {"path": "app.py"}, "deferred": True,
                "verify": {"kind": "contains", "path": "app.py", "text": "Flask"},
            },
            {
                "id": "s3", "title": "Write requirements", "detail": "Record Flask dependency",
                "tool": "write_file", "args": {"path": "requirements.txt", "content": "Flask\n"},
                "verify": {"kind": "file_exists", "path": "requirements.txt"},
            },
            {
                "id": "s4", "title": "Write API tests", "detail": "Test CRUD operations",
                "tool": "write_file", "args": {"path": "tests/test_api.py"}, "deferred": True,
                "depends_on": ["s1", "s2"],
                "verify": {"kind": "file_exists", "path": "tests/test_api.py"},
            },
            {
                "id": "s5", "title": "Run tests", "detail": "Verify the finished API",
                "tool": "run_tests", "args": {}, "depends_on": ["s2", "s3", "s4"],
                "verify": {"kind": "exit_zero"}, "risk": "low",
            },
        ],
        "facts": {"project_type": "flask"},
    }
    config, registry, workspace = setup
    host = FakeHost(completions=[json.dumps(draft)])
    decomposer = _decomposer(setup, host)
    goal = "build a flask todo api with tests"
    plan = decomposer.create_plan(goal, workspace)
    assert plan.goal == goal
    assert plan.workspace == workspace
    assert plan.status is PlanStatus.READY
    assert len(plan.steps) == 5
    assert all(step.status is StepStatus.PENDING for step in plan.steps)
    assert plan.steps[0].risk is Risk.MEDIUM
    assert plan.steps[-1].risk is Risk.HIGH
    assert plan.steps[1].deferred
    assert plan.facts["project_type"] == "flask"
    validate_plan(plan, registry, max_steps=config.max_steps, require_pending=True)
    assert decomposer.store.load(plan.id) == plan
    assert decomposer.store.list_plans() == [plan]
    assert not list(workspace.iterdir())

    prompt = json.loads(host.completion_requests[0].user)
    assert prompt["goal"] == goal
    assert prompt["tool_catalog"] == registry.catalog()
    assert prompt["workspace_snapshot"]["entries"] == []
    assert prompt["MAX_STEPS"] == 8
    assert host.completion_requests[0].json_mode


def test_generation_only_does_not_persist_plan(setup: tuple[Config, ToolRegistry, Path]) -> None:
    _, _, workspace = setup
    host = FakeHost(completions=[json.dumps({"steps": [_draft_step()]})])
    decomposer = _decomposer(setup, host)
    plan = decomposer.decompose("Inspect", workspace)
    assert plan.status is PlanStatus.READY
    assert decomposer.store.list_plans() == []


def test_ollama_adapter_to_persisted_plan(setup: tuple[Config, ToolRegistry, Path]) -> None:
    config, registry, workspace = setup
    host = FakeHost(
        post_responses=[HTTPReply({"message": {"content": json.dumps({"steps": [_draft_step()]})}})]
    )
    decomposer = Decomposer(config, build_router(config, post=host.post), registry)
    plan = decomposer.create_plan("Inspect", workspace)
    assert decomposer.store.load(plan.id) == plan
    request = host.post_requests[0]
    assert request.url == f"{config.llm_url}/api/chat"
    assert request.payload["model"] == config.model_plan
    assert request.payload["format"] == "json"
    assert len(host.post_requests) == 1


def test_compact_model_can_return_short_ordered_project_steps(setup):
    config, registry, workspace = setup
    skeleton = {"steps": [
        {"tool": "write_file", "args": {"path": "app.py"}},
        {"tool": "write_file", "args": {"path": "test_app.py"}},
        {"tool": "run_tests", "args": {}},
    ]}
    host = FakeHost(post_responses=[HTTPReply({"message": {"content": json.dumps(skeleton)}})])
    plan = Decomposer(config, build_router(config, post=host.post), registry).decompose("Build an app with tests", workspace)
    assert [step.id for step in plan.steps] == ["s1", "s2", "s3"]
    assert plan.steps[0].deferred and plan.steps[1].depends_on == ["s1"]
    assert plan.steps[2].depends_on == ["s2"] and plan.steps[2].verify.kind.value == "exit_zero"
    assert len(host.post_requests) == 1


def test_decomposition_retries_json_then_dag_error(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    _, _, workspace = setup
    host = FakeHost(
        completions=[
            "invalid JSON",
            json.dumps({"steps": [_draft_step(), _draft_step()]}),
            json.dumps({"steps": [_draft_step()]}),
        ]
    )
    plan = _decomposer(setup, host).create_plan("Inspect", workspace)
    assert plan.status is PlanStatus.READY
    assert len(host.completion_requests) == 3
    assert "Validation error:" in host.completion_requests[1].user
    assert "Duplicate step ID" in host.completion_requests[2].user
    assert "Return ONLY valid JSON" in host.completion_requests[2].user


@pytest.mark.parametrize(
    "draft",
    [
        None,
        [],
        {"steps": "invalid"},
        {"steps": []},
        {"steps": [{"id": "s1", "title": "Unknown", "tool": "unknown"}]},
        {"steps": [{"id": "s1", "title": "Loop", "tool": "status", "depends_on": ["s1"]}]},
        {"steps": [{"id": "s1", "title": "Missing", "tool": "status", "depends_on": ["x"]}]},
        {"steps": [{"id": "s1", "title": "Bad args", "tool": "status", "args": []}]},
        {"steps": [{"id": "s1", "title": "Done", "tool": "status", "status": "done"}]},
        {"steps": [{"id": "s1", "title": "Done", "tool": "status", "result": {"fake": True}}]},
        {"steps": [{"id": "s1", "title": "Bad kind", "kind": {}, "tool": "status"}]},
        {"steps": [{"id": "s1", "title": "Bad verifier", "tool": "status", "verify": {"kind": []}}]},
        {"status": {}, "steps": [_draft_step()]},
        {"status": "running", "steps": [_draft_step()]},
        {"tool_calls": 2, "steps": [_draft_step()]},
        {"steps": [_draft_step()], "facts": []},
        {"steps": [_draft_step(f"s{i}") for i in range(9)]},
    ],
)
def test_malformed_plans_exhaust_bounded_retries_without_persistence(
    setup: tuple[Config, ToolRegistry, Path], draft: JsonValue,
) -> None:
    _, _, workspace = setup
    host = FakeHost(completions=[json.dumps(draft)] * 3)
    decomposer = _decomposer(setup, host)
    with pytest.raises(DecompositionError, match="after 3 attempts"):
        decomposer.create_plan("Inspect", workspace)
    assert len(host.completion_requests) == 3
    assert decomposer.store.list_plans() == []


def test_host_controls_identity_workspace_and_runtime_state(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    _, _, workspace = setup
    host = FakeHost(
        completions=[
            json.dumps(
                {
                    "id": "model-chosen", "goal": "Inspect", "workspace": "/wrong",
                    "status": "draft", "version": 1, "created_at": 0, "context": {"os": "wrong"},
                    "steps": [_draft_step()], "facts": {"language": "model guessed", "other": 3},
                }
            )
        ]
    )
    plan = _decomposer(setup, host).decompose("Inspect", workspace, facts={"language": "Python"})
    assert plan.id.startswith("plan_")
    assert plan.id != "model-chosen"
    assert plan.workspace == workspace
    assert plan.created_at > 0
    assert plan.context.os != "wrong"
    assert plan.status is PlanStatus.READY
    assert plan.facts == {"language": "Python", "other": 3}
    assert plan.context.facts == {"language": "Python"}


def test_provider_connection_error_propagates_without_repair(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    _, _, workspace = setup
    host = FakeHost(completions=[LLMConnectionError("ollama serve")])
    decomposer = _decomposer(setup, host)
    with pytest.raises(LLMConnectionError, match="ollama serve"):
        decomposer.create_plan("Inspect", workspace)
    assert len(host.completion_requests) == 1
    assert decomposer.store.list_plans() == []


def test_prompt_includes_context_and_bounds_memory_facts(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    _, _, workspace = setup
    (workspace / "readme.txt").write_text("PRIVATE FILE CONTENT", encoding="utf-8")
    host = FakeHost(completions=[json.dumps({"steps": [_draft_step()]})])
    facts = {"large": "x" * 10000, "small": "useful"}
    plan = _decomposer(setup, host).decompose(
        "Inspect", workspace, constraints=["offline", "Windows-first"], facts=facts
    )
    raw_prompt = host.completion_requests[0].user
    prompt = json.loads(raw_prompt)
    assert "PRIVATE FILE CONTENT" not in raw_prompt
    assert prompt["context"]["constraints"] == ["offline", "Windows-first"]
    assert prompt["context"]["facts"] == {"small": "useful"}
    assert prompt["context"]["facts_truncated"] is True
    assert prompt["workspace_snapshot"]["entries"][0]["path"] == "readme.txt"
    assert plan.context.facts == facts


def test_workspace_snapshot_limits_and_determinism(
    setup: tuple[Config, ToolRegistry, Path],
) -> None:
    config, _, workspace = setup
    for name in ("z.txt", "a.txt", "m.txt"):
        (workspace / name).write_text(name, encoding="utf-8")
    (workspace / ".venv").mkdir()
    (workspace / ".git").mkdir()
    context = ToolContext(workspace, config)
    snapshot = snapshot_workspace(context, max_entries=2)
    assert snapshot.truncated
    assert [entry.path for entry in snapshot.entries] == ["a.txt", "m.txt"]
    small = snapshot_workspace(context, max_chars=64)
    assert small.truncated
    assert len(json.dumps(small.to_dict(), ensure_ascii=False, separators=(",", ":"))) <= 64
    full = snapshot_workspace(context)
    assert not full.truncated
    assert [entry.path for entry in full.entries] == ["a.txt", "m.txt", "z.txt"]


def test_workspace_snapshot_does_not_follow_external_links(
    setup: tuple[Config, ToolRegistry, Path], tmp_path: Path,
) -> None:
    config, _, workspace = setup
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    try:
        (workspace / "link").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Host cannot create symlinks: {exc}")
    snapshot = snapshot_workspace(ToolContext(workspace, config))
    assert [(entry.path, entry.kind) for entry in snapshot.entries] == [("link", "symlink")]
