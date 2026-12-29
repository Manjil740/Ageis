"""Atomic persistence for versioned plans."""

from __future__ import annotations

from pathlib import Path

from forge.config import Config
from forge.errors import PlanStoreError, PlanValidationError, StorageError
from forge.planner.schema import PLAN_VERSION, Plan, validate_plan, validate_plan_id
from forge.storage import FileLock, JsonObject, JsonValue, create_json, migrate_json, update_json
from forge.tools.registry import ToolRegistry


class PlanStore:
    def __init__(self, config: Config, registry: ToolRegistry | None = None) -> None:
        self.directory = config.plans_dir
        self.registry = registry
        self.max_steps = config.max_steps

    def path_for(self, plan_id: str) -> Path:
        try:
            validate_plan_id(plan_id)
        except (PlanValidationError, TypeError) as exc:
            raise PlanStoreError(f"Invalid plan ID: {plan_id!r}") from exc
        path = self.directory / f"{plan_id}.json"
        if path.is_symlink():
            raise PlanStoreError(f"Plan storage cannot be a symlink: {path}")
        return path

    def execution_lock(self, plan_id: str) -> FileLock:
        path = self.path_for(plan_id)
        return FileLock(path.with_suffix(".run.lock"), timeout=0)

    def _validate(self, plan: Plan, *, max_steps: int | None = None) -> JsonObject:
        validate_plan(plan, self.registry, max_steps=max_steps)
        return plan.to_dict()

    def create(self, plan: Plan) -> Plan:
        path = self.path_for(plan.id)
        try:
            create_json(path, self._validate(plan, max_steps=self.max_steps))
        except (StorageError, PlanValidationError) as exc:
            raise PlanStoreError(f"Cannot create plan {plan.id}: {exc}") from exc
        return plan

    def save(self, plan: Plan) -> None:
        path = self.path_for(plan.id)
        try:
            data = self._validate(plan)

            def replace(existing: JsonValue) -> JsonObject:
                if not isinstance(existing, dict) or existing.get("id") != plan.id:
                    raise PlanStoreError(f"Stored plan identity does not match {plan.id}")
                version = existing.get("version", PLAN_VERSION)
                if type(version) is not int or version != PLAN_VERSION:
                    raise PlanStoreError(f"Unsupported stored version for {plan.id}")
                return data

            update_json(path, replace)
        except (StorageError, PlanValidationError) as exc:
            raise PlanStoreError(f"Cannot checkpoint plan {plan.id}: {exc}") from exc

    def load(self, plan_id: str) -> Plan:
        path = self.path_for(plan_id)
        try:
            value = migrate_json(path, PLAN_VERSION, {})
            plan = Plan.from_dict(value)
            if plan.id != plan_id:
                raise PlanValidationError(f"Stored plan ID {plan.id!r} does not match {plan_id!r}")
            validate_plan(plan, self.registry)
            return plan
        except (StorageError, PlanValidationError, RecursionError) as exc:
            raise PlanStoreError(f"Cannot load plan {plan_id}: {exc}") from exc

    def list_plans(self) -> list[Plan]:
        try:
            paths = sorted(self.directory.glob("*.json"))
        except OSError as exc:
            raise PlanStoreError(f"Cannot list plans in {self.directory}: {exc}") from exc
        plans = [self.load(path.stem) for path in paths]
        return sorted(plans, key=lambda plan: (plan.created_at, plan.id), reverse=True)
