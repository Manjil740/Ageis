"""Plan lifecycle operations shared by the CLI, desktop voice and plan tools."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
import re
import tempfile

from forge.config import Config, initialize_data
from forge.errors import PlanAlreadyRunningError, PlanExecutionError
from forge.events import EventBus
from forge.llm.router import LLMRouter, build_router
from forge.memory.search import Memory
from forge.planner.control import ControlCommand, ControlStore
from forge.planner.decomposer import Decomposer
from forge.planner.executor import ControlAction, Executor
from forge.planner.schema import Plan, PlanStatus, StepStatus
from forge.planner.store import PlanStore
from forge.shield.consent import ConsentManager, ConsentPrompt, console_prompt
from forge.storage import JsonObject
from forge.tools.registry import ToolRegistry, build_registry


def plan_summary(plan: Plan) -> JsonObject:
    return {
        "id": plan.id, "goal": plan.goal, "status": plan.status.value,
        "workspace": str(plan.workspace), "steps": len(plan.steps),
        "completed": sum(step.status is StepStatus.DONE for step in plan.steps),
        "tool_calls": plan.tool_calls, "replans": plan.replans,
        "created_at": plan.created_at,
        "reason": plan.log[-1].get("reason") if plan.log else None,
    }


@dataclass(frozen=True, slots=True)
class ControlResult:
    plan: Plan
    command: ControlCommand
    pending: bool

    def to_dict(self) -> JsonObject:
        return {**plan_summary(self.plan), "command": self.command.value, "pending": self.pending}


class PlanService:
    def __init__(
        self,
        config: Config,
        *,
        registry: ToolRegistry | None = None,
        router: LLMRouter | None = None,
        memory: Memory | None = None,
    ) -> None:
        self.config = config
        self.registry = registry if registry is not None else build_registry(web_enabled=config.web_enabled)
        self.router = router if router is not None else build_router(config)
        self.memory = memory if memory is not None else Memory(config)
        self.store = PlanStore(config, self.registry)
        self.controls = ControlStore(config)

    def _workspace(self, goal: str, workspace: Path | None) -> Path:
        try:
            if workspace is not None:
                path = workspace.expanduser().resolve()
                path.mkdir(parents=True, exist_ok=True)
                return path
            parent = Path.cwd() / "workspaces"
            parent.mkdir(parents=True, exist_ok=True)
            slug = re.sub(r"[^a-z0-9]+", "-", goal.lower()).strip("-")[:44].rstrip("-") or "project"
            return Path(tempfile.mkdtemp(prefix=f"{slug}-", dir=parent)).resolve()
        except (OSError, ValueError, RuntimeError) as exc:
            raise PlanExecutionError(f"Cannot create workspace: {exc}") from exc

    def create(
        self, goal: str, workspace: Path | None = None, *, constraints: Sequence[str] = (),
    ) -> Plan:
        if not isinstance(goal, str) or not goal.strip():
            raise PlanExecutionError("A non-empty goal is required")
        initialize_data(self.config)
        path = self._workspace(goal, workspace)
        return Decomposer(self.config, self.router, self.registry, store=self.store, memory=self.memory).create_plan(
            goal, path, constraints=constraints,
        )

    def latest_ready(self) -> Plan:
        for plan in self.store.list_plans():
            if plan.status in {PlanStatus.READY, PlanStatus.DRAFT}:
                return plan
        raise PlanExecutionError("No ready plan found. Use forge new to create one or forge resume for an interrupted plan.")

    def _executor(
        self, *, yes: bool = False, prompt: ConsentPrompt = console_prompt,
        events: EventBus | None = None, resume: bool = False,
    ) -> Executor:
        def start(plan_id: str) -> None:
            self.controls.request(plan_id, ControlCommand.RUN)

        return Executor(
            self.config, self.registry, self.router, store=self.store,
            consent=ConsentManager(self.config, yes=yes, prompt=prompt), events=events,
            control=self.controls.action, wait_on_pause=True, on_start=start if resume else None,
            plan_service=self,
            memory=self.memory,
        )

    def run(
        self, plan_id: str | None = None, *, yes: bool = False,
        prompt: ConsentPrompt = console_prompt, events: EventBus | None = None,
    ) -> Plan:
        selected = plan_id if plan_id is not None else self.latest_ready().id
        return self._executor(yes=yes, prompt=prompt, events=events).run(selected)

    def resume(
        self, plan_id: str, *, yes: bool = False, prompt: ConsentPrompt = console_prompt,
        events: EventBus | None = None,
    ) -> Plan | ControlResult:
        executor = self._executor(yes=yes, prompt=prompt, events=events, resume=True)
        try:
            return executor.resume(plan_id)
        except PlanAlreadyRunningError:
            state = self.controls.request(plan_id, ControlCommand.RUN)
        try:
            return executor.resume(plan_id)
        except PlanAlreadyRunningError:
            return ControlResult(self.store.load(plan_id), state.command, pending=True)

    def stop(self, plan_id: str, action: ControlAction) -> ControlResult:
        current = self.store.load(plan_id)
        command = ControlCommand(action.value)
        if current.status in {PlanStatus.DONE, PlanStatus.ABORTED}:
            return ControlResult(current, command, pending=False)
        state = self.controls.request(plan_id, command)
        try:
            stopped = self._executor().stop_inactive(plan_id, ControlAction(state.command.value))
        except PlanAlreadyRunningError:
            return ControlResult(self.store.load(plan_id), state.command, pending=True)
        return ControlResult(stopped, state.command, pending=False)
