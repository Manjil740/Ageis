from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from forge.config import Config
from forge.errors import PlanStoreError
from forge.planner.schema import Plan, PlanStatus, Step, StepStatus
from forge.planner.store import PlanStore
from forge.storage import read_json, write_json
from forge.tools.registry import build_registry


def _plan(tmp_path: Path, plan_id: str, created_at: float = 1) -> Plan:
    return Plan(
        plan_id, "Build", tmp_path, [Step("s1", "Status", tool="status")],
        status=PlanStatus.READY, created_at=created_at,
    )


def test_plan_create_load_and_checkpoint(tmp_path: Path) -> None:
    config = Config(data_dir=tmp_path / "forge-data")
    store = PlanStore(config, build_registry())
    plan = _plan(tmp_path, "plan_one")
    assert store.create(plan) is plan
    assert store.path_for(plan.id).is_file()
    assert read_json(store.path_for(plan.id)) == plan.to_dict()
    assert store.load(plan.id) == plan

    plan.status = PlanStatus.RUNNING
    plan.started_at = 2
    plan.steps[0].status = StepStatus.DONE
    plan.steps[0].result = {"verified": True}
    plan.steps[0].attempts = 1
    plan.tool_calls = 1
    store.save(plan)
    assert store.load(plan.id) == plan


def test_create_never_overwrites_existing_plan(tmp_path: Path) -> None:
    store = PlanStore(Config(data_dir=tmp_path / "data"), build_registry())
    first = _plan(tmp_path, "plan_one")
    store.create(first)
    second = _plan(tmp_path, "plan_one")
    second.goal = "different"
    with pytest.raises(PlanStoreError, match="already exists"):
        store.create(second)
    assert store.load(first.id) == first


def test_concurrent_create_keeps_exactly_one_plan(tmp_path: Path) -> None:
    store = PlanStore(Config(data_dir=tmp_path / "data"), build_registry())
    first = _plan(tmp_path, "plan_shared")
    second = _plan(tmp_path, "plan_shared")
    second.goal = "other goal"

    def create(plan: Plan) -> bool:
        try:
            store.create(plan)
            return True
        except PlanStoreError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, [first, second]))
    assert results.count(True) == 1
    assert store.load("plan_shared") == (first if results[0] else second)


def test_save_requires_existing_plan(tmp_path: Path) -> None:
    store = PlanStore(Config(data_dir=tmp_path / "data"), build_registry())
    with pytest.raises(PlanStoreError, match="Cannot checkpoint"):
        store.save(_plan(tmp_path, "plan_missing"))


def test_list_plans_sorted_and_empty(tmp_path: Path) -> None:
    store = PlanStore(Config(data_dir=tmp_path / "data"), build_registry())
    assert store.list_plans() == []
    store.create(_plan(tmp_path, "plan_old", 1))
    store.create(_plan(tmp_path, "plan_new", 2))
    assert [plan.id for plan in store.list_plans()] == ["plan_new", "plan_old"]


def test_reject_unsafe_plan_id(tmp_path: Path) -> None:
    store = PlanStore(Config(data_dir=tmp_path / "data"))
    for plan_id in ("../outside", "a/b", r"a\b", "CON"):
        with pytest.raises(PlanStoreError, match="Invalid plan ID"):
            store.load(plan_id)


def test_load_rejects_corrupt_and_mismatched_plans(tmp_path: Path) -> None:
    store = PlanStore(Config(data_dir=tmp_path / "data"), build_registry())
    path = store.path_for("plan_bad")
    path.parent.mkdir(parents=True)
    path.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(PlanStoreError, match="Invalid JSON"):
        store.load("plan_bad")
    write_json(path, _plan(tmp_path, "plan_different").to_dict())
    with pytest.raises(PlanStoreError, match="does not match"):
        store.load("plan_bad")
    data = _plan(tmp_path, "plan_bad").to_dict()
    data["version"] = 2
    write_json(path, data)
    with pytest.raises(PlanStoreError, match="supports 1"):
        store.load("plan_bad")


def test_create_enforces_step_budget_but_loading_does_not(tmp_path: Path) -> None:
    data = tmp_path / "data"
    registry = build_registry()
    plan = _plan(tmp_path, "plan_two")
    plan.steps.append(Step("s2", "Status", tool="status"))
    small_store = PlanStore(Config(data_dir=data, max_steps=1), registry)
    with pytest.raises(PlanStoreError, match="MAX_STEPS is 1"):
        small_store.create(plan)
    PlanStore(Config(data_dir=data, max_steps=2), registry).create(plan)
    assert small_store.load(plan.id) == plan
