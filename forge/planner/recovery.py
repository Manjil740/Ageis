"""Reconcile interrupted filesystem effects without replaying completed changes."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
from pathlib import Path

from forge.errors import ForgeError
from forge.storage import JsonObject, JsonValue
from forge.tools.types import ToolContext


class EffectState(StrEnum):
    APPLIED = "applied"
    SAFE_REPLAY = "safe_replay"
    AMBIGUOUS = "ambiguous"


@dataclass(frozen=True, slots=True)
class RecoveryDecision:
    state: EffectState
    reason: str
    data: JsonValue = None


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_digest(path: Path) -> str | None:
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError(f"Not a regular file: {path}")
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _read_text(path: Path, encoding: str) -> str:
    if not path.is_file():
        raise ValueError(f"Not a regular file: {path}")
    with path.open("r", encoding=encoding, newline="") as handle:
        return handle.read()


def capture_effect(context: ToolContext, tool: str, arguments: JsonObject) -> JsonObject | None:
    """Capture the before/expected-after evidence for known filesystem tools."""
    try:
        if tool in {"write_file", "append_file", "patch_file"}:
            path = context.jail.resolve(str(arguments["path"]), for_write=True, allow_root=False)
            before = _file_digest(path)
            encoding = str(arguments["encoding"])
            if tool == "write_file":
                updated = str(arguments["content"])
                data: JsonObject = {"path": str(path), "characters_written": len(updated)}
            elif tool == "append_file":
                previous = _read_text(path, encoding) if before is not None else ""
                content = str(arguments["content"])
                updated = previous + content
                data = {"path": str(path), "characters_appended": len(content)}
            else:
                previous = _read_text(path, encoding)
                find = str(arguments["find"])
                count = previous.count(find)
                if count != arguments["count"]:
                    return None
                updated = previous.replace(find, str(arguments["replace"]))
                data = {"path": str(path), "replacements": count}
            return {
                "kind": "file_content", "path": str(path), "before": before,
                "after": _digest(updated.encode(encoding)), "data": data,
            }
        if tool == "make_dir":
            path = context.jail.resolve(str(arguments["path"]), for_write=True)
            if path.exists() and (not path.is_dir() or not arguments.get("exist_ok", True)):
                return None
            return {"kind": "directory", "path": str(path), "data": {"path": str(path)}}
        if tool == "delete_path":
            path = context.jail.resolve(
                str(arguments["path"]), for_write=True, allow_root=False, entry=True
            )
            existed = path.exists() or path.is_symlink()
            if not existed and not arguments.get("missing_ok", False):
                return None
            return {
                "kind": "absent", "path": str(path),
                "data": {"path": str(path), "deleted": existed},
            }
    except (ForgeError, OSError, UnicodeError, ValueError, LookupError):
        # Unavailable evidence is treated as ambiguous during recovery.
        return None
    return None


def assess_effect(context: ToolContext, receipt: JsonObject) -> RecoveryDecision:
    try:
        kind = receipt.get("kind")
        path = context.jail.resolve(
            str(receipt["path"]), for_write=True, allow_root=kind == "directory", entry=kind == "absent"
        )
        if kind == "file_content":
            actual = _file_digest(path)
            if actual == receipt["after"]:
                return RecoveryDecision(EffectState.APPLIED, "File matches the expected atomic update", receipt.get("data"))
            if actual == receipt["before"]:
                return RecoveryDecision(EffectState.SAFE_REPLAY, "File still matches its pre-invocation state")
            return RecoveryDecision(EffectState.AMBIGUOUS, "File no longer matches its before or expected-after content")
        if kind == "directory":
            if path.is_dir():
                return RecoveryDecision(EffectState.APPLIED, "Expected directory exists", receipt.get("data"))
            if not path.exists():
                return RecoveryDecision(EffectState.SAFE_REPLAY, "Expected directory is still missing")
        if kind == "absent" and not path.exists() and not path.is_symlink():
            return RecoveryDecision(EffectState.APPLIED, "Deletion target is absent", receipt.get("data"))
    except (ForgeError, OSError, ValueError, KeyError) as exc:
        return RecoveryDecision(EffectState.AMBIGUOUS, f"Cannot reconcile the effect: {exc}")
    return RecoveryDecision(EffectState.AMBIGUOUS, "The interrupted action may have partially completed")
