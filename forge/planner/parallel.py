"""Select dependency-ready steps with non-conflicting filesystem access."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from forge.errors import ForgeError
from forge.planner.schema import Plan, Step, StepKind, StepStatus, VerifyKind
from forge.planner.templates import render_templates
from forge.planner.verifier import resolve_verification
from forge.shield.classifier import Risk
from forge.tools.registry import ToolRegistry
from forge.tools.types import ToolContext


_PARALLEL_TOOLS = {
    "status", "system_info", "list_directory", "read_file", "python_syntax_check",
    "write_file", "append_file", "patch_file", "make_dir",
}


@dataclass(frozen=True, slots=True)
class Access:
    path: Path
    write: bool

    def conflicts(self, other: Access) -> bool:
        return (self.write or other.write) and (
            self.path.is_relative_to(other.path) or other.path.is_relative_to(self.path)
        )


def _accesses(
    plan: Plan, step: Step, registry: ToolRegistry, context: ToolContext,
) -> list[Access] | None:
    if (
        step.kind is not StepKind.TOOL or step.tool not in _PARALLEL_TOOLS
        or step.deferred or step.risk is Risk.HIGH or step.attempts >= step.max_attempts
    ):
        return None
    try:
        spec = registry.get(step.tool)
        if spec.risk is Risk.HIGH or spec.network:
            return None
        arguments = registry.validate_args(step.tool, render_templates(step.args, plan))
        accesses = [
            Access(
                context.jail.resolve(
                    str(arguments[rule.argument]), for_write=rule.for_write,
                    allow_root=rule.allow_root, entry=rule.entry,
                ),
                rule.for_write,
            )
            for rule in spec.paths if rule.argument in arguments
        ]
        verification = resolve_verification(plan, step)
        if verification is not None:
            if verification.kind is VerifyKind.TOOL:
                return None
            if verification.path is not None:
                accesses.append(Access(context.jail.resolve(verification.path), False))
        return accesses
    except (ForgeError, OSError, ValueError, TypeError):
        return None


def ready_batch(
    plan: Plan, registry: ToolRegistry, context: ToolContext, limit: int,
) -> list[Step]:
    """Preserve ready-step order and stop at the first unsafe or overlapping step."""
    states = {step.id: step.status for step in plan.steps}
    ready = [
        step for step in plan.steps if step.status is StepStatus.PENDING
        and all(states[dependency] in {StepStatus.DONE, StepStatus.SKIPPED} for dependency in step.depends_on)
    ]
    selected: list[Step] = []
    occupied: list[Access] = []
    for step in ready[:limit]:
        accesses = _accesses(plan, step, registry, context)
        if accesses is None or any(a.conflicts(b) for a in accesses for b in occupied):
            break
        selected.append(step)
        occupied.extend(accesses)
    return selected
