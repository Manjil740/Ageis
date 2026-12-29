"""Deterministic post-step assertions, with registered verifier tool calls."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json

from forge.errors import ForgeError, ExecutionHalted, StorageError
from forge.planner.schema import Plan, Step, ToolAssertion, Verification, VerifyKind
from forge.planner.templates import lookup, render_templates
from forge.storage import JsonObject
from forge.tools.types import ToolContext, ToolResult


@dataclass(frozen=True, slots=True)
class VerificationOutcome:
    ok: bool
    error: str | None = None
    checked: bool = True
    consent_denied: bool = False


VerifierDispatch = Callable[[str, JsonObject], ToolResult]


def resolve_verification(plan: Plan, step: Step, primary: ToolResult | None = None) -> Verification | None:
    if step.verify is None:
        return None
    override = {step.id: primary.data} if primary is not None else None
    return Verification.from_dict(render_templates(step.verify.to_dict(), plan, result_overrides=override))


def direct_verification(context: ToolContext, verification: Verification) -> VerificationOutcome:
    """Check a filesystem postcondition using the workspace jail."""
    try:
        if verification.path is None:
            return VerificationOutcome(False, "Verification path is missing", checked=False)
        path = context.jail.resolve(verification.path)
        if verification.kind is VerifyKind.FILE_EXISTS:
            present = path.exists()
            return VerificationOutcome(present, None if present else f"Path does not exist: {path}")
        if verification.kind not in {VerifyKind.CONTAINS, VerifyKind.NOT_CONTAINS}:
            return VerificationOutcome(False, "Unsupported direct verification", checked=False)
        if not path.is_file():
            return VerificationOutcome(False, f"Verification path is not a text file: {path}")
        if verification.text is None:
            return VerificationOutcome(False, "Verification text is missing", checked=False)
        with path.open("r", encoding="utf-8", newline="") as handle:
            content = handle.read()
        present = verification.text in content
        expected = verification.kind is VerifyKind.CONTAINS
        if present != expected:
            message = "does not contain" if expected else "contains forbidden text"
            return VerificationOutcome(False, f"{path} {message} {verification.text!r}")
        return VerificationOutcome(True)
    except (ForgeError, OSError, UnicodeError) as exc:
        return VerificationOutcome(False, f"Verification failed: {exc}", checked=False)


def verify_step(
    context: ToolContext,
    verification: Verification | None,
    primary: ToolResult,
    dispatch: VerifierDispatch,
) -> VerificationOutcome:
    if verification is None:
        return VerificationOutcome(True)
    if verification.kind is VerifyKind.EXIT_ZERO:
        data = primary.data
        ok = (
            isinstance(data, dict)
            and type(data.get("exit_code")) is int
            and data["exit_code"] == 0
            and not data.get("timed_out", False)
        )
        return VerificationOutcome(ok, None if ok else "Expected an exit code of zero without a timeout")
    if verification.kind is not VerifyKind.TOOL:
        return direct_verification(context, verification)

    try:
        if verification.tool is None:
            return VerificationOutcome(False, "Verification tool is missing", checked=False)
        result = dispatch(verification.tool, verification.args)
        if result.meta.get("code") == "consent_denied":
            return VerificationOutcome(False, result.error or "Verifier consent denied", consent_denied=True)
        if not result.ok:
            return VerificationOutcome(False, result.error or "Verifier tool failed")
        assertion = verification.assertion or ToolAssertion()
        actual = lookup(result.to_dict(), assertion.path)
        expected = assertion.equals
        if json.dumps(actual, sort_keys=True, allow_nan=False) != json.dumps(expected, sort_keys=True, allow_nan=False):
            return VerificationOutcome(
                False, f"Verifier assertion failed at {assertion.path}: expected {expected!r}, got {actual!r}"
            )
        return VerificationOutcome(True)
    except (ExecutionHalted, StorageError):
        raise
    except (ForgeError, OSError, ValueError) as exc:
        return VerificationOutcome(False, f"Verifier failed: {exc}", checked=False)
