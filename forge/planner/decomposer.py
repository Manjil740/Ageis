"""Convert a high-level goal into a validated and optionally persisted plan."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
import logging
from pathlib import Path
import re
import time

from forge.config import Config
from forge.errors import DecompositionError, JSONModeError, PlanValidationError, StorageError
from forge.llm.jsonmode import complete_validated_json
from forge.llm.router import LLMRouter, TaskType
from forge.llm.ollama import is_compact_ollama
from forge.languages import LANGUAGES, conversation_code
from forge.memory.search import Memory
from forge.planner.prompts import decomposition_prompt, snapshot_workspace
from forge.planner.project import is_new_python_project, plan_python_project
from forge.planner.flask_resource import plan_flask_resource, supports_flask_resource
from forge.planner.schema import PLAN_FIELDS, PLAN_VERSION, Plan, PlanContext, PlanStatus, StepKind, new_plan_id, validate_plan
from forge.planner.store import PlanStore
from forge.shield.classifier import classify
from forge.storage import JsonObject, JsonValue
from forge.tools.registry import ToolRegistry
from forge.tools.types import ToolContext


DECOMPOSE_MAX_TOKENS = 8192
_logger = logging.getLogger(__name__)
_LITERAL_FILE_GOAL = re.compile(r"(?:create|write)\s+(?:a\s+file\s+(?:named\s+)?)?([\w.-]+\.(?:txt|md|csv))\s+containing\s+exactly\s+(.+?)\s+and\s+verify\s+(?:its\s+)?content[.!]?", re.I)


class Decomposer:
    def __init__(
        self,
        config: Config,
        router: LLMRouter,
        registry: ToolRegistry,
        *,
        store: PlanStore | None = None,
        memory: Memory | None = None,
    ) -> None:
        self.config = config
        self.router = router
        self.registry = registry
        self.store = store if store is not None else PlanStore(config, registry)
        self.memory = memory if memory is not None else Memory(config)

    def _draft(
        self,
        value: JsonValue,
        *,
        plan_id: str,
        goal: str,
        context: ToolContext,
        plan_context: PlanContext,
    ) -> Plan:
        if not isinstance(value, dict):
            raise PlanValidationError("The model must return a plan object")
        unknown = set(value) - PLAN_FIELDS
        if unknown:
            raise PlanValidationError(f"Plan response has unknown fields: {', '.join(sorted(unknown))}")
        steps = value.get("steps")
        if not isinstance(steps, list):
            raise PlanValidationError("Plan response must include a steps array")
        if len(steps) > self.config.max_steps:
            raise PlanValidationError(
                f"Plan has {len(steps)} steps; MAX_STEPS is {self.config.max_steps}"
            )
        status = value.get("status", "draft")
        if not isinstance(status, str) or status not in {"draft", "ready"}:
            raise PlanValidationError("Model cannot set an execution status on a new plan")
        for counter in ("replans", "tool_calls"):
            supplied = value.get(counter, 0)
            if type(supplied) is not int or supplied != 0:
                raise PlanValidationError(f"Model cannot set runtime counter {counter}")
        if "goal" in value and value["goal"] != goal:
            raise PlanValidationError("The plan goal must match the requested goal")
        if "version" in value and (type(value["version"]) is not int or value["version"] != PLAN_VERSION):
            raise PlanValidationError(f"Plan version must be {PLAN_VERSION}")
        model_facts = value.get("facts", {})
        if not isinstance(model_facts, dict):
            raise PlanValidationError("Plan facts must be a JSON object")
        timestamp = time.time()
        data: JsonObject = {
            "id": plan_id,
            "version": PLAN_VERSION,
            "goal": goal,
            "status": PlanStatus.READY.value,
            "workspace": str(context.workspace),
            "context": plan_context.to_dict(),
            "steps": steps,
            "facts": {**model_facts, **plan_context.facts},
            "created_at": timestamp,
            "log": [{"t": timestamp, "event": "plan.decomposed", "steps": len(steps)}],
        }
        try:
            plan = Plan.from_dict(data)
            validate_plan(plan, self.registry, max_steps=self.config.max_steps, require_pending=True)
        except RecursionError as exc:
            raise PlanValidationError("Plan contains excessively nested data") from exc
        for step in plan.steps:
            if step.kind is StepKind.TOOL and step.tool is not None:
                spec = self.registry.get(step.tool)
                step.risk = classify(spec.risk, step.risk, network=spec.network)
        return plan

    def decompose(
        self,
        goal: str,
        workspace: Path,
        *,
        constraints: Sequence[str] = (),
        facts: JsonObject | None = None,
    ) -> Plan:
        if not isinstance(goal, str) or not goal.strip():
            raise DecompositionError("A non-empty goal is required")
        if isinstance(constraints, str):
            raise DecompositionError("Constraints must be a sequence of complete strings")
        context = ToolContext(Path(workspace), self.config)
        try:
            plan_context = PlanContext.from_dict(
                {"constraints": list(constraints), "facts": facts if facts is not None else {}}
            )
        except PlanValidationError as exc:
            raise DecompositionError(f"Invalid planning context: {exc}") from exc
        # A fully specified literal file write needs no model inference. It still
        # uses the normal plan, tool consent, exact verification and checkpoints.
        literal = _LITERAL_FILE_GOAL.fullmatch(goal.strip()) if not constraints and not facts else None
        if literal:
            filename, content = literal.groups()
            if content[:1] in {'"', "'"} and content[-1:] == content[:1]:
                content = content[1:-1]
            if "{{" not in content and self.registry.available_for_planning("write_file") and self.registry.available_for_planning("read_file"):
                return self._draft({"steps": [{"id": "s1", "title": f"Write {filename}", "tool": "write_file",
                    "args": {"path": filename, "content": content}, "deferred": False, "depends_on": [],
                    "verify": {"kind": "tool", "tool": "read_file", "args": {"path": filename},
                               "assert": {"path": "data.content", "equals": content}}}]},
                    plan_id=new_plan_id(), goal=goal, context=context, plan_context=plan_context)
        try:
            self.memory.reconcile_completed(self.store)
            memories = self.memory.search(goal)
            for hit in memories.hits:
                plan_context.facts.setdefault(hit.fact.key, hit.fact.value)
            if memories.warning:
                _logger.warning("%s", memories.warning)
        except StorageError as exc:
            _logger.warning("Continuing without persistent memory: %s", exc)
        snapshot = snapshot_workspace(context)
        provider = self.router.provider_for(TaskType.DECOMPOSE)
        compact = is_compact_ollama(provider)
        if (compact and is_new_python_project(goal, snapshot) and self.config.max_steps >= 3
                and all(self.registry.available_for_planning(tool) for tool in ("write_file", "python_syntax_check", "run_tests"))):
            started = time.monotonic()
            try:
                if supports_flask_resource(goal, plan_context):
                    try:
                        steps, contract = plan_flask_resource(provider, goal, context, plan_context, self.config.max_steps)
                        plan = self._draft({"steps": steps}, plan_id=new_plan_id(), goal=goal, context=context, plan_context=plan_context)
                        plan.log[0].update({"strategy": "flask_resource", "contract": contract,
                                            "planning_seconds": round(time.monotonic() - started, 3)})
                        return plan
                    except (JSONModeError, PlanValidationError) as exc:
                        _logger.warning("The resource outline was unsuitable; using artifact planning: %s", exc)
                steps, dependencies = plan_python_project(provider, goal, context, plan_context, self.config.max_steps)
                plan = self._draft({"steps": steps}, plan_id=new_plan_id(), goal=goal, context=context, plan_context=plan_context)
                plan.log[0].update({"strategy": "python_artifacts", "dependencies": dependencies,
                                    "planning_seconds": round(time.monotonic() - started, 3)})
                return plan
            except (JSONModeError, PlanValidationError) as exc:
                _logger.warning("Artifact planning did not return a valid project outline; trying the general planner: %s", exc)
        system, user = decomposition_prompt(
            goal=goal, workspace=context.workspace, context=plan_context,
            snapshot=snapshot, registry=self.registry, max_steps=self.config.max_steps,
            compact=compact,
        )
        language = conversation_code(self.config.conversation_language, goal, fallback=self.config.interface_language)
        if language != "en":
            system += f"\nInterpret the goal in {LANGUAGES[language].name} ({LANGUAGES[language].native}), including mixed-language requests. Write step titles in that language. Keep tool identifiers, arguments, filenames and code exact."
        if compact:
            test_project = not snapshot.entries and bool(re.search(r"\b(build|create|implement|write)\b", goal, re.I)) and bool(re.search(r"\b(?:include|with|add|and)\s+(?:\w+\s+){0,2}tests?\b", goal, re.I))
            # Whole-tool constrained grammars timed out on compact CPU models.
            # JSON-only decoding plus the normal registry and DAG validator
            # keeps malformed or unsafe plans from being persisted.
            provider = replace(provider, response_schema=None, temperature=0.0)
        plan_id = new_plan_id()

        def validate(value: JsonValue) -> Plan:
            if compact and isinstance(value, dict) and isinstance(value.get("steps"), list):
                previous = None
                for index, step in enumerate(value["steps"], 1):
                    if not isinstance(step, dict):
                        continue
                    step.setdefault("id", f"s{index}")
                    step.setdefault("depends_on", [previous] if previous else [])
                    tool = step.get("tool")
                    args = step.get("args")
                    if isinstance(tool, str):
                        path = args.get("path") if isinstance(args, dict) else None
                        step.setdefault("title", f"{tool.replace('_', ' ').capitalize()} {path}" if isinstance(path, str) else tool.replace('_', ' ').capitalize())
                        if tool == "write_file" and isinstance(path, str):
                            step.setdefault("deferred", "content" not in args)
                            step.setdefault("verify", {"kind": "file_exists", "path": path})
                        if tool == "run_tests":
                            step.setdefault("verify", {"kind": "exit_zero"})
                    previous = step["id"]
            plan = self._draft(
                value, plan_id=plan_id, goal=goal, context=context, plan_context=plan_context
            )
            if compact and test_project and self.config.max_steps >= 3:
                if len(plan.steps) < 3:
                    raise PlanValidationError("A new tested project needs separate implementation, testing and verification steps")
                if not any(step.tool == "run_tests" or step.tool == "execute_command" and "test" in str(step.args).casefold() for step in plan.steps):
                    raise PlanValidationError("A requested project with tests requires a step that runs those tests")
                requested_files = re.findall(r"\b(?:include|create|write)\s+(?:an?\s+)?([\w.-]+\.[a-zA-Z0-9]{1,8})\b", goal, re.I)
                for filename in requested_files:
                    if not any(step.tool in {"write_file", "append_file", "patch_file"} and
                               Path(str(step.args.get("path", ""))).name.casefold() == filename.casefold()
                               for step in plan.steps):
                        raise PlanValidationError(f"The empty project needs an explicit write step for the requested file {filename}")
            return plan

        try:
            return complete_validated_json(
                provider, system, user, validate,
                max_tokens=min(512 if compact else DECOMPOSE_MAX_TOKENS, max(768, self.config.max_steps * 192)),
            )
        except JSONModeError as exc:
            raise DecompositionError(f"Could not decompose goal into a valid plan: {exc}") from exc

    def create_plan(
        self,
        goal: str,
        workspace: Path,
        *,
        constraints: Sequence[str] = (),
        facts: JsonObject | None = None,
    ) -> Plan:
        return self.store.create(self.decompose(goal, workspace, constraints=constraints, facts=facts))
