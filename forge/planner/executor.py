"""Checkpointed plan execution, verification, retry and crash recovery."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, replace
from enum import StrEnum
import logging
import time
from typing import TYPE_CHECKING
from uuid import uuid4

from forge.config import Config
from forge.errors import (
    BudgetExceededError, ExecutionHalted, ForgeError, LLMError, LockTimeoutError,
    PlanAlreadyRunningError, PlanExecutionError,
    PlanValidationError, ResponseValidationError, StorageError, TemplateError, ToolValidationError,
)
from forge.events import Event, EventBus
from forge.llm.base import DEFAULT_MAX_TOKENS, Provider
from forge.llm.jsonmode import complete_validated_json
from forge.llm.ollama import OllamaProvider, is_compact_ollama
from forge.llm.openai_compat import OpenAICompatibleProvider
from forge.llm.router import LLMRouter, TaskType
from forge.memory.search import Memory
from forge.planner.prompts import argument_prompt, think_prompt
from forge.planner.project import generate_python_source, implementation_repair, project_metadata, ProjectFile
from forge.planner.parallel import ready_batch
from forge.planner.recovery import EffectState, assess_effect, capture_effect
from forge.planner.replanner import ReplanAction, ReplanPatch, apply_patch, request_replan
from forge.planner.results import StepLogs, trim_result
from forge.planner.schema import (
    Plan, PlanStatus, Step, StepKind, StepStatus, Verification, VerifyKind,
    cascade_failed_steps, next_ready_step,
)
from forge.planner.store import PlanStore
from forge.planner.templates import render_templates
from forge.planner.verifier import direct_verification, resolve_verification, verify_step
from forge.shield.classifier import Risk
from forge.shield.consent import ConsentManager
from forge.storage import JsonObject, JsonValue
from forge.tools.registry import AuthorizedTool, ToolRegistry
from forge.tools.types import ToolContext, ToolResult

if TYPE_CHECKING:
    from forge.service import PlanService


_logger = logging.getLogger(__name__)


class ControlAction(StrEnum):
    PAUSE = "pause"
    ABORT = "abort"


class ControlHalt(ExecutionHalted):
    def __init__(self, status: PlanStatus, reason: str, *, external: bool = False) -> None:
        self.status = status
        self.external = external
        super().__init__(reason)


def check_control_action(action: ControlAction | None) -> None:
    if action == ControlAction.PAUSE:
        raise ControlHalt(PlanStatus.PAUSED, "Pause requested", external=True)
    if action == ControlAction.ABORT:
        raise ControlHalt(PlanStatus.ABORTED, "Abort requested", external=True)


@dataclass(frozen=True, slots=True)
class _Attempt:
    id: str
    legacy: bool = False


@dataclass(frozen=True, slots=True)
class _ParallelInvocation:
    step: Step
    attempt: _Attempt
    authorized: AuthorizedTool
    invocation_id: str


@dataclass(frozen=True, slots=True)
class _GuardedProvider:
    provider: Provider
    guard: Callable[[], float]

    def complete(
        self, system: str, user: str, json_mode: bool = False,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> str:
        remaining = self.guard()
        provider = self.provider
        if isinstance(provider, (OllamaProvider, OpenAICompatibleProvider)):
            provider = replace(provider, timeout=min(provider.timeout, remaining))
        value = provider.complete(system, user, json_mode=json_mode, max_tokens=max_tokens)
        self.guard()
        return value


class Executor:
    """Execute persisted plans. Resume always reads the authoritative checkpoint."""

    def __init__(
        self,
        config: Config,
        registry: ToolRegistry,
        router: LLMRouter,
        *,
        store: PlanStore | None = None,
        consent: ConsentManager | None = None,
        events: EventBus | None = None,
        control: Callable[[str], ControlAction | None] | None = None,
        wait_on_pause: bool = False,
        on_start: Callable[[str], None] | None = None,
        plan_service: PlanService | None = None,
        memory: Memory | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self.registry = registry
        self.router = router
        self.store = store if store is not None else PlanStore(config, registry)
        self.consent = consent if consent is not None else ConsentManager(config)
        self.events = events if events is not None else EventBus()
        self.logs = StepLogs(config)
        self.control = control
        self.wait_on_pause = wait_on_pause
        self.on_start = on_start
        self.plan_service = plan_service
        self.memory = memory if memory is not None else Memory(config)
        self.clock = clock
        self.now = now
        self.sleep = sleep

    def run(self, plan: Plan | str) -> Plan:
        return self._execute(plan, resume=False)

    def resume(self, plan_id: str) -> Plan:
        return self._execute(plan_id, resume=True)

    def _execute(self, value: Plan | str, *, resume: bool) -> Plan:
        plan_id = value.id if isinstance(value, Plan) else value
        with ExitStack() as stack:
            try:
                stack.enter_context(self.store.execution_lock(plan_id))
            except LockTimeoutError as exc:
                raise PlanAlreadyRunningError(f"Plan {plan_id} is already active") from exc
            if isinstance(value, Plan) and not self.store.path_for(plan_id).exists():
                self.store.create(value)
            plan = self.store.load(plan_id)
            if plan.status in {PlanStatus.DONE, PlanStatus.ABORTED}:
                self._remember_completed(plan)
                return plan
            if not resume and plan.status not in {PlanStatus.DRAFT, PlanStatus.READY}:
                raise PlanExecutionError(f"Plan {plan.id} is {plan.status}; use resume")
            if self.on_start is not None:
                self.on_start(plan_id)
            completed = _Run(self, plan).execute(resume=resume)
            self._remember_completed(completed)
            return completed

    def _remember_completed(self, plan: Plan) -> None:
        if plan.status is PlanStatus.DONE:
            try:
                self.memory.facts.remember_plan(plan)
            except StorageError as exc:
                _logger.warning("Completed plan %s could not be remembered: %s", plan.id, exc)

    def stop_inactive(self, plan_id: str, action: ControlAction) -> Plan:
        """Checkpoint a control action when there is no active owner."""
        with ExitStack() as stack:
            try:
                stack.enter_context(self.store.execution_lock(plan_id))
            except LockTimeoutError as exc:
                raise PlanAlreadyRunningError(f"Plan {plan_id} is already active") from exc
            plan = self.store.load(plan_id)
            if plan.status in {PlanStatus.DONE, PlanStatus.ABORTED}:
                return plan
            status = PlanStatus.PAUSED if action is ControlAction.PAUSE else PlanStatus.ABORTED
            if plan.status is status:
                return plan
            return _Run(self, plan)._finish(status, f"{action.value.capitalize()} requested")


class _Run:
    """One serial execution session, with durable attempt and invocation records."""

    def __init__(self, executor: Executor, plan: Plan) -> None:
        self.executor = executor
        self.plan = plan
        self.config = executor.config
        self.registry = executor.registry
        self.store = executor.store
        self.logs = executor.logs
        self.context: ToolContext
        self._started = executor.clock()
        self._elapsed_before = max(
            (
                float(entry["elapsed_seconds"]) for entry in plan.log
                if type(entry.get("elapsed_seconds")) in (int, float)
            ),
            default=0.0,
        )

    def elapsed(self) -> float:
        return self._elapsed_before + max(0.0, self.executor.clock() - self._started)

    def remaining_wall_seconds(self) -> float:
        return max(0.0, self.config.max_wall_seconds - self.elapsed())

    def _guard(self) -> float:
        if self.executor.control is not None:
            check_control_action(self.executor.control(self.plan.id))
        if len(self.plan.steps) > self.config.max_steps:
            raise BudgetExceededError("MAX_STEPS", len(self.plan.steps), self.config.max_steps)
        if self.plan.tool_calls > self.config.max_tool_calls:
            raise BudgetExceededError("MAX_TOOL_CALLS", self.plan.tool_calls, self.config.max_tool_calls)
        if self.plan.replans > self.config.max_replans:
            raise BudgetExceededError("MAX_REPLANS", self.plan.replans, self.config.max_replans)
        remaining = self.remaining_wall_seconds()
        if remaining <= 0:
            raise BudgetExceededError("MAX_WALL_SECONDS", self.elapsed(), self.config.max_wall_seconds)
        return remaining

    def _guard_tool(self) -> float:
        remaining = self._guard()
        if self.plan.tool_calls >= self.config.max_tool_calls:
            raise BudgetExceededError("MAX_TOOL_CALLS", self.plan.tool_calls, self.config.max_tool_calls)
        return remaining

    def _provider(self, task: TaskType) -> Provider:
        return _GuardedProvider(self.executor.router.provider_for(task), self._guard)

    def _checkpoint(
        self,
        event: str,
        step: Step | None = None,
        attempt: _Attempt | None = None,
        **details: JsonValue,
    ) -> None:
        entry: JsonObject = {
            "t": self.executor.now(), "event": event, "elapsed_seconds": self.elapsed(),
            "plan_status": self.plan.status.value, **details,
        }
        if step is not None:
            entry.update({"step_id": step.id, "step_status": step.status.value, "attempts": step.attempts})
        if attempt is not None:
            entry["attempt_id"] = attempt.id
        self.plan.log.append(entry)
        self.store.save(self.plan)
        self.executor.events.publish(Event(event, {"plan_id": self.plan.id, **entry}, entry["t"]))

    def _finish(self, status: PlanStatus, reason: str) -> Plan:
        if status is PlanStatus.ABORTED:
            if not any(entry.get("event") in {"plan.replan_abort", "plan.abort_requested"} for entry in self.plan.log):
                self._checkpoint("plan.abort_requested", reason=reason)
            for step in self.plan.steps:
                if step.status is StepStatus.RUNNING:
                    step.status = StepStatus.FAILED
                    step.error = reason
                    step.finished_at = self.executor.now()
                    self._checkpoint("step.failed", step, error=reason)
        if status in {PlanStatus.FAILED, PlanStatus.ABORTED}:
            cascade_failed_steps(
                self.plan, now=self.executor.now(),
                on_skip=lambda step: self._checkpoint("step.skipped", step, reason=step.error),
            )
        if status is PlanStatus.ABORTED:
            for step in self.plan.steps:
                if step.status is StepStatus.PENDING:
                    step.status = StepStatus.SKIPPED
                    step.error = "Plan aborted"
                    step.finished_at = self.executor.now()
                    self._checkpoint("step.skipped", step, reason=step.error)
        self.plan.status = status
        self.plan.finished_at = None if status is PlanStatus.PAUSED else self.executor.now()
        self._checkpoint(f"plan.{status.value}", reason=reason)
        return self.plan

    def execute(self, *, resume: bool) -> Plan:
        for entry in reversed(self.plan.log):
            if entry.get("event") in {"plan.replan_abort", "plan.abort_requested"}:
                return self._finish(PlanStatus.ABORTED, str(entry.get("reason", "Abort requested")))
        self.plan.status = PlanStatus.RUNNING
        if self.plan.started_at is None:
            self.plan.started_at = self.executor.now()
        self.plan.finished_at = None
        self._checkpoint("plan.resumed" if resume else "plan.started")
        try:
            self.context = ToolContext(
                self.plan.workspace, self.config, self.plan.id,
                remaining_wall_seconds=self.remaining_wall_seconds,
                check_control=self._guard,
                plan_service=self.executor.plan_service,
                memory=self.executor.memory,
            )
            while True:
                try:
                    return self._execute_steps()
                except ControlHalt as exc:
                    if (
                        exc.status is PlanStatus.PAUSED and exc.external
                        and self.executor.wait_on_pause and self.executor.control is not None
                    ):
                        self._wait_paused(str(exc))
                        continue
                    return self._finish(exc.status, str(exc))
        except BudgetExceededError as exc:
            self._checkpoint("plan.budget_exhausted", limit=exc.limit, used=exc.used, allowed=exc.allowed)
            return self._finish(PlanStatus.FAILED, str(exc))
        except ControlHalt as exc:
            return self._finish(exc.status, str(exc))
        except KeyboardInterrupt:
            return self._finish(PlanStatus.PAUSED, "Execution interrupted")
        except StorageError:
            # The last successful checkpoint is authoritative. No further action
            # may occur when either state or output cannot be made durable.
            raise
        except ForgeError as exc:
            return self._finish(PlanStatus.FAILED, str(exc))

    def _execute_steps(self) -> Plan:
        while True:
            self._guard()
            running = [step for step in self.plan.steps if step.status is StepStatus.RUNNING]
            if running:
                # Interrupted parallel batches reconcile one attempt at a time.
                self._continue_attempt(running[0], self._current_attempt(running[0]))
                continue
            failed = next((step for step in self.plan.steps if step.status is StepStatus.FAILED), None)
            if failed is not None:
                self._recover_failure(failed)
                continue
            step = next_ready_step(self.plan)
            if step is None:
                if all(item.status in {StepStatus.DONE, StepStatus.SKIPPED} for item in self.plan.steps):
                    return self._finish(PlanStatus.DONE, "All steps completed or skipped")
                raise PlanExecutionError("No executable step remains; check the dependency states")
            if step.attempts >= step.max_attempts:
                step.status = StepStatus.FAILED
                step.error = "Step attempt limit exhausted"
                step.finished_at = self.executor.now()
                self._checkpoint("step.failed", step, error=step.error)
                continue
            limit = min(self.config.parallel_workers, self.config.max_tool_calls - self.plan.tool_calls)
            if limit > 1:
                batch = ready_batch(self.plan, self.registry, self.context, limit)
                if len(batch) > 1:
                    self._execute_parallel(batch)
                    continue
            self._continue_attempt(step, self._start_attempt(step))

    def _execute_parallel(self, steps: list[Step]) -> None:
        staged: list[_ParallelInvocation] = []
        # Obtain all consent from the owner thread before any concurrent effect.
        for step in steps:
            self._guard_tool()
            attempt = self._start_attempt(step)
            try:
                arguments = self._prepare_args(step, attempt)
            except (ExecutionHalted, StorageError):
                raise
            except ForgeError as exc:
                self._mark_failed(step, attempt, str(exc))
                return
            invocation_id = uuid4().hex
            assert step.tool is not None
            authorization = self.registry.authorize(
                step.tool, arguments, self.context, consent=self.executor.consent, requested_risk=step.risk,
            )
            if isinstance(authorization, ToolResult):
                self._record_result(
                    step, attempt, invocation_id, "primary", step.tool, authorization, invoked=False,
                )
                self._mark_failed(
                    step, attempt, authorization.error or "Tool authorization failed",
                    denied=authorization.meta.get("code") == "consent_denied",
                )
                return
            staged.append(_ParallelInvocation(step, attempt, authorization, invocation_id))

        for item in staged:
            self._journal_invocation(
                item.step, item.attempt, "primary", item.authorized.spec.name,
                item.invocation_id, item.authorized.arguments,
            )
        halted: ExecutionHalted | None = None
        with ThreadPoolExecutor(max_workers=len(staged)) as pool:
            futures = {pool.submit(self._parallel_invoke, item.authorized): item for item in staged}
            for future in as_completed(futures):
                item = futures[future]
                try:
                    result = future.result()
                except ExecutionHalted as exc:
                    halted = exc
                    continue
                self._record_result(
                    item.step, item.attempt, item.invocation_id, "primary", item.authorized.spec.name, result,
                )
        if halted is not None:
            self._guard()
            raise halted
        # Durable results are replayed through the ordinary verifier and
        # checkpoint path. Recovery never needs to repeat completed effects.
        for item in staged:
            self._continue_attempt(item.step, item.attempt)

    def _parallel_invoke(self, authorization: AuthorizedTool) -> ToolResult:
        self._guard()
        return self.registry.invoke(authorization, self.context)

    def _wait_paused(self, reason: str) -> None:
        self._finish(PlanStatus.PAUSED, reason)
        paused_at = self.executor.clock()
        try:
            assert self.executor.control is not None
            while True:
                action = self.executor.control(self.plan.id)
                if action is ControlAction.ABORT:
                    check_control_action(action)
                if action is not ControlAction.PAUSE:
                    break
                self.executor.sleep(0.1)
        finally:
            self._started += max(0.0, self.executor.clock() - paused_at)
        self.plan.status = PlanStatus.RUNNING
        self.plan.finished_at = None
        self._checkpoint("plan.resumed", reason="Resume requested")

    def _retry_sleep(self, delay: float) -> None:
        if self.executor.control is None:
            self.executor.sleep(delay)
            return
        remaining = delay
        while remaining > 1e-9:
            self._guard()
            chunk = min(0.1, remaining)
            self.executor.sleep(chunk)
            remaining -= chunk

    def _latest(
        self, step: Step, event: str, attempt: _Attempt | None = None, *, role: str | None = None,
        invocation_id: str | None = None,
    ) -> JsonObject | None:
        for entry in reversed(self.plan.log):
            if entry.get("step_id") != step.id or entry.get("event") != event:
                continue
            if attempt is not None and entry.get("attempt_id") != attempt.id:
                continue
            if role is not None and entry.get("role") != role:
                continue
            if invocation_id is not None and entry.get("invocation_id") != invocation_id:
                continue
            return entry
        return None

    def _start_attempt(self, step: Step) -> _Attempt:
        attempt = _Attempt(uuid4().hex)
        step.status = StepStatus.RUNNING
        step.attempts += 1
        step.started_at = self.executor.now()
        step.finished_at = None
        step.error = None
        step.result = None
        self._checkpoint("step.started", step, attempt)
        return attempt

    def _current_attempt(self, step: Step) -> _Attempt:
        entry = self._latest(step, "step.started")
        if entry is not None and isinstance(entry.get("attempt_id"), str) and entry.get("attempts") == step.attempts:
            return _Attempt(entry["attempt_id"], entry.get("legacy") is True)
        attempt = _Attempt(uuid4().hex, legacy=True)
        if step.attempts == 0:
            step.attempts = 1
        if step.started_at is None:
            step.started_at = self.executor.now()
        self._checkpoint("step.started", step, attempt, legacy=True)
        return attempt

    def _prior_failure(self, step: Step) -> str | None:
        for entry in reversed(self.plan.log):
            if entry.get("step_id") == step.id and entry.get("event") in {"step.failed", "step.consent_denied"}:
                error = entry.get("error")
                return error if isinstance(error, str) else None
        return None

    def _prepare_args(self, step: Step, attempt: _Attempt) -> JsonObject:
        saved = self._latest(step, "step.prepared", attempt)
        if saved is not None:
            arguments = saved.get("arguments")
            if not isinstance(arguments, dict):
                raise PlanExecutionError(f"Invalid prepared arguments checkpoint for {step.id}")
            return deepcopy(arguments)
        if step.tool is None:
            raise ToolValidationError(f"Step {step.id} has no tool")
        known = render_templates(step.args, self.plan)
        if not isinstance(known, dict):
            raise TemplateError("Tool arguments must resolve to a JSON object")
        if step.deferred:
            provider = self.executor.router.provider_for(TaskType.ARG_FILL)
            path = known.get("path")
            if (is_compact_ollama(provider) and step.tool == "write_file" and isinstance(path, str)
                    and path.endswith(".py") and "content" not in known):
                prior_failure = self._prior_failure(step)
                context_tokens = provider.context_tokens or 4096
                implementation_count = sum(
                    item.tool == "write_file" and isinstance(item.args.get("path"), str)
                    and item.args["path"].endswith(".py") and not ProjectFile(item.args["path"], "").is_test
                    for item in self.plan.steps)
                if project_metadata(self.plan) is not None and implementation_count == 1 and len(self.plan.goal) <= 1800 and not prior_failure:
                    context_tokens = min(context_tokens, 2048)
                selected = replace(provider, temperature=0.0, reject_truncated=True, stop=("\n```",), context_tokens=context_tokens)
                content = generate_python_source(_GuardedProvider(selected, self._guard), self.plan, step, self.context,
                    path, prior_failure, context_tokens=context_tokens)
                arguments = self.registry.validate_args(step.tool, {**known, "content": content})
                self._checkpoint("step.prepared", step, attempt, arguments=arguments)
                return arguments

            system, user = argument_prompt(self.plan, step, self.registry.get(step.tool).schema, known, self._prior_failure(step))

            def validate(value: JsonValue) -> JsonObject:
                if not isinstance(value, dict):
                    raise ResponseValidationError("Deferred arguments must be a JSON object")
                try:
                    rendered = render_templates({**known, **value}, self.plan)
                    if not isinstance(rendered, dict):
                        raise TemplateError("Tool arguments must resolve to an object")
                    return self.registry.validate_args(step.tool, rendered)
                except (ToolValidationError, TemplateError) as exc:
                    raise ResponseValidationError(str(exc)) from exc

            arguments = complete_validated_json(self._provider(TaskType.ARG_FILL), system, user, validate)
        else:
            arguments = self.registry.validate_args(step.tool, known)
        self._checkpoint("step.prepared", step, attempt, arguments=arguments)
        return arguments

    def _trim(self, value: JsonValue) -> JsonValue:
        return trim_result(value, self.config.result_chars)

    def _bounded_error(self, error: str) -> str:
        result = trim_result(error, max(self.config.result_chars, 32))
        return result if isinstance(result, str) else str(result)

    def _record_result(
        self, step: Step, attempt: _Attempt, invocation_id: str, role: str, tool: str,
        result: ToolResult, *, invoked: bool = True, recovered: bool = False,
    ) -> ToolResult:
        self.logs.write(
            self.plan.id, step.id, attempt.id, invocation_id, role, tool, result, self.executor.now()
        )
        if role == "primary":
            step.result = self._trim(result.data)
        self._checkpoint(
            "tool.returned" if invoked else "tool.rejected", step, attempt,
            role=role, invocation_id=invocation_id, tool=tool, ok=result.ok,
            error=self._bounded_error(result.error) if result.error else None,
            code=result.meta.get("code"), recovered=recovered,
        )
        return result

    def _pre_verification(self, step: Step, role: str) -> JsonObject | None:
        if role != "primary":
            return None
        try:
            verification = resolve_verification(self.plan, step)
            if verification is None or verification.kind in {VerifyKind.TOOL, VerifyKind.EXIT_ZERO}:
                return None
            outcome = direct_verification(self.context, verification)
            return {"verify": verification.to_dict(), "checked": outcome.checked, "passed": outcome.ok}
        except (PlanValidationError, TemplateError):
            return None

    def _direct_recovery(self, evidence: JsonValue) -> ToolResult | None:
        if not isinstance(evidence, dict) or evidence.get("checked") is not True or evidence.get("passed") is not False:
            return None
        try:
            verification = Verification.from_dict(evidence.get("verify"))
            outcome = direct_verification(self.context, verification)
        except PlanValidationError:
            return None
        if outcome.ok and outcome.checked:
            return ToolResult.success(
                {"recovered": True, "verification": verification.to_dict()},
                meta={"recovered": True, "result_unavailable": True},
            )
        return None

    def _replay_args(self, tool: str, logged: JsonValue, fallback: JsonObject) -> JsonObject:
        if not isinstance(logged, dict):
            return fallback
        properties = self.registry.get(tool).schema.get("properties", {})
        if not isinstance(properties, dict):
            return fallback
        return {name: deepcopy(value) for name, value in logged.items() if name in properties}

    def _read_only(self, tool: str) -> bool:
        spec = self.registry.get(tool)
        return spec.risk is Risk.LOW and not spec.network

    def _journal_invocation(
        self, step: Step, attempt: _Attempt, role: str, tool: str,
        invocation_id: str, effective: JsonObject,
    ) -> None:
        self._guard_tool()
        receipt = capture_effect(self.context, tool, effective)
        evidence = self._pre_verification(step, role)
        self._guard_tool()
        self.plan.tool_calls += 1
        self._checkpoint(
            "tool.started", step, attempt, role=role, tool=tool, invocation_id=invocation_id,
            arguments=effective, receipt=receipt, before_verification=evidence,
        )

    def _invoke_tool(
        self,
        step: Step,
        attempt: _Attempt,
        role: str,
        tool: str,
        arguments: JsonObject,
        *,
        requested_risk: Risk | None = None,
    ) -> ToolResult:
        prior = self._latest(step, "tool.started", attempt, role=role)
        consent_note = ""
        if prior is not None:
            invocation_id = prior.get("invocation_id")
            if not isinstance(invocation_id, str) or prior.get("tool") != tool:
                raise StorageError(f"Invalid interrupted invocation checkpoint for {step.id}")
            durable = self.logs.find(self.plan.id, step.id, invocation_id)
            if durable is not None:
                if self._latest(step, "tool.returned", attempt, invocation_id=invocation_id) is None:
                    self._record_result(step, attempt, invocation_id, role, tool, durable, recovered=True)
                return durable

            receipt = prior.get("receipt")
            if isinstance(receipt, dict):
                decision = assess_effect(self.context, receipt)
                if decision.state is EffectState.APPLIED:
                    recovered = ToolResult.success(decision.data, meta={"recovered": True, "reason": decision.reason})
                    return self._record_result(step, attempt, invocation_id, role, tool, recovered, recovered=True)
                if decision.state is EffectState.AMBIGUOUS:
                    consent_note = f"Interrupted action may already have run. {decision.reason}. Approve its replay?"
            elif not self._read_only(tool):
                recovered = self._direct_recovery(prior.get("before_verification"))
                if recovered is not None:
                    return self._record_result(step, attempt, invocation_id, role, tool, recovered, recovered=True)
                consent_note = "Interrupted action may already have run and its output is unavailable. Approve replay?"
            arguments = self._replay_args(tool, prior.get("arguments"), arguments)
        elif attempt.legacy and role == "primary" and not self._read_only(tool):
            consent_note = "This interrupted step has no invocation journal. Its previous effects are uncertain. Approve replay?"

        remaining = self._guard_tool()
        invocation_id = uuid4().hex
        arguments = deepcopy(arguments)
        if tool in {"execute_command", "run_tests"}:
            timeout = arguments.get("timeout", self.config.step_timeout)
            if type(timeout) in (int, float) and 0 < timeout <= self.config.step_timeout:
                arguments["timeout"] = min(float(timeout), remaining)
        invoked = False

        def before_invoke(effective: JsonObject) -> None:
            nonlocal invoked
            self._journal_invocation(step, attempt, role, tool, invocation_id, effective)
            invoked = True

        result = self.registry.dispatch(
            tool, arguments, self.context, consent=self.executor.consent,
            requested_risk=Risk.HIGH if consent_note else requested_risk,
            before_invoke=before_invoke, consent_note=consent_note,
        )
        return self._record_result(step, attempt, invocation_id, role, tool, result, invoked=invoked)

    def _think(self, step: Step, attempt: _Attempt) -> ToolResult:
        previous = self._latest(step, "think.started", attempt)
        invocation_id = previous.get("invocation_id") if previous is not None else None
        durable = (
            self.logs.find(self.plan.id, step.id, invocation_id)
            if isinstance(invocation_id, str) else None
        )
        if durable is None:
            self._guard()
            invocation_id = uuid4().hex
            self._checkpoint("think.started", step, attempt, invocation_id=invocation_id)
            system, user = think_prompt(self.plan, step)

            def validate(value: JsonValue) -> JsonObject:
                if not isinstance(value, dict) or "result" not in value or set(value) - {"result", "facts"}:
                    raise ResponseValidationError("Think output must contain result and optional facts")
                if not isinstance(value.get("facts", {}), dict):
                    raise ResponseValidationError("Think facts must be a JSON object")
                return {"result": value["result"], "facts": value.get("facts", {})}

            result = complete_validated_json(self._provider(TaskType.THINK), system, user, validate)
            durable = ToolResult.success(result)
            self.logs.write(
                self.plan.id, step.id, attempt.id, invocation_id, "think", "think",
                durable, self.executor.now(),
            )
        if not durable.ok:
            return durable
        data = durable.data
        if not isinstance(data, dict) or "result" not in data or not isinstance(data.get("facts"), dict):
            raise StorageError(f"Invalid persisted think output for {step.id}")
        self.plan.facts.update(data["facts"])
        step.result = self._trim(data["result"])
        if self._latest(step, "think.returned", attempt, invocation_id=invocation_id) is None:
            self._checkpoint("think.returned", step, attempt, invocation_id=invocation_id)
        return ToolResult.success(data["result"])

    def _mark_failed(
        self, step: Step, attempt: _Attempt, error: str, *, denied: bool = False
    ) -> None:
        step.status = StepStatus.FAILED
        step.error = self._bounded_error(error)
        step.finished_at = self.executor.now()
        self._checkpoint("step.consent_denied" if denied else "step.failed", step, attempt, error=step.error)
        if denied:
            raise ControlHalt(PlanStatus.PAUSED, f"Consent denied for step {step.id}: {step.error}")

    def _continue_attempt(self, step: Step, attempt: _Attempt) -> None:
        try:
            self._guard()
            if step.kind is StepKind.THINK:
                primary = self._think(step, attempt)
            else:
                if step.tool is None:
                    raise ToolValidationError(f"Step {step.id} has no tool")
                arguments = self._prepare_args(step, attempt)
                primary = self._invoke_tool(step, attempt, "primary", step.tool, arguments, requested_risk=step.risk)

            if not primary.ok:
                self._mark_failed(
                    step, attempt, primary.error or "Tool or think step failed",
                    denied=primary.meta.get("code") == "consent_denied",
                )
                return
            self._guard()
            verified = self._latest(step, "step.verified", attempt)
            if verified is None or verified.get("ok") is not True:
                verification = resolve_verification(self.plan, step, primary)
                outcome = verify_step(
                    self.context, verification, primary,
                    lambda name, args: self._invoke_tool(step, attempt, "verifier", name, args),
                )
                self._checkpoint(
                    "step.verified", step, attempt, ok=outcome.ok,
                    error=self._bounded_error(outcome.error) if outcome.error else None,
                )
                if not outcome.ok:
                    self._mark_failed(
                        step, attempt, outcome.error or "Step verification failed",
                        denied=outcome.consent_denied,
                    )
                    return
            self._guard()
            step.status = StepStatus.DONE
            step.error = None
            step.finished_at = self.executor.now()
            self._checkpoint("step.done", step, attempt)
        except (ExecutionHalted, StorageError):
            raise
        except ForgeError as exc:
            self._mark_failed(step, attempt, str(exc))

    def _restore_skips(self, failed: Step) -> None:
        for step in self.plan.steps:
            if step.status is StepStatus.SKIPPED and step.error == f"Dependency failed: {failed.id}":
                step.status = StepStatus.PENDING
                step.error = None
                step.finished_at = None
                self._checkpoint("step.restored", step, reason=f"Recovery of {failed.id}")

    def _pending_replan(self, step: Step) -> JsonObject | None:
        for entry in reversed(self.plan.log):
            event = entry.get("event")
            if event == "plan.replanned" and entry.get("failed_step") == step.id:
                return None
            if entry.get("step_id") != step.id:
                continue
            if event in {"step.started", "plan.replan_failed", "plan.replan_abort"}:
                return None
            if event in {"plan.replan_started", "plan.replan_proposed"}:
                return entry
        return None

    def _recover_failure(self, step: Step) -> None:
        attempt = self._latest(step, "step.started")
        if attempt is not None:
            current = self._current_attempt(step)
            latest_failure = next(
                (
                    entry for entry in reversed(self.plan.log)
                    if entry.get("step_id") == step.id and entry.get("attempt_id") == current.id
                    and entry.get("event") in {"step.failed", "step.consent_denied"}
                ),
                None,
            )
            if latest_failure is not None and latest_failure["event"] == "step.consent_denied":
                step.status = StepStatus.RUNNING
                step.error = None
                step.finished_at = None
                self._checkpoint("step.resumed", step, current)
                return
        if step.attempts < step.max_attempts:
            remaining = self._guard()
            delay = min(float(3 ** min(max(step.attempts - 1, 0), 20)), remaining)
            self._checkpoint("step.retry_wait", step, delay_seconds=delay)
            self._retry_sleep(delay)
            self._guard()
            self._restore_skips(step)
            step.status = StepStatus.PENDING
            step.finished_at = None
            self._checkpoint("step.retry_ready", step)
            return

        self._guard()
        pending = self._pending_replan(step)
        if pending is not None and pending.get("event") == "plan.replan_proposed":
            patch = ReplanPatch.from_json(pending.get("patch"))
            decision = apply_patch(self.plan, step.id, patch, self.registry, None)
        else:
            if pending is None:
                if self.plan.replans >= self.config.max_replans:
                    raise BudgetExceededError("MAX_REPLANS", self.plan.replans, self.config.max_replans)
                self.plan.replans += 1
                self._checkpoint("plan.replan_started", step, replans=self.plan.replans)
            try:
                recorded = self._latest(step, "tool.returned", role="primary")
                result = self.logs.find(self.plan.id, step.id, str(recorded["invocation_id"])) if recorded and "invocation_id" in recorded else None
                repair = implementation_repair(self.plan, step, result) if result is not None else None
                if repair is not None:
                    patch = ReplanPatch(ReplanAction.INSERT, [repair], "Repair the generated implementation using the actual test failure")
                    decision = apply_patch(self.plan, step.id, patch, self.registry, None)
                else:
                    decision = request_replan(self._provider(TaskType.REPLAN), self.plan, step, self.registry, self.config.max_steps)
            except LLMError as exc:
                self._checkpoint("plan.replan_failed", step, error=self._bounded_error(str(exc)))
                raise
            self._checkpoint("plan.replan_proposed", step, patch=decision.patch.to_dict())
        self._guard()
        patch = decision.patch
        if patch.action is ReplanAction.ABORT:
            self._checkpoint("plan.replan_abort", step, reason=patch.reason)
            raise ControlHalt(PlanStatus.ABORTED, patch.reason)
        if len(decision.steps) > self.config.max_steps:
            raise BudgetExceededError("MAX_STEPS", len(decision.steps), self.config.max_steps)
        self.plan.steps = decision.steps
        self._checkpoint(
            "plan.replanned", reason=patch.reason, action=patch.action.value, failed_step=step.id,
            recovery_steps=[item.id for item in patch.steps],
        )
