"""Atomic cross-process plan control requests."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import math
from pathlib import Path
import time

from forge.config import Config
from forge.errors import CorruptDataError, StorageError
from forge.planner.executor import ControlAction
from forge.planner.schema import validate_plan_id
from forge.storage import JsonObject, JsonValue, ensure_json, read_json, update_json


class ControlCommand(StrEnum):
    RUN = "run"
    PAUSE = "pause"
    ABORT = "abort"


@dataclass(frozen=True, slots=True)
class ControlState:
    plan_id: str
    command: ControlCommand = ControlCommand.RUN
    revision: int = 0
    requested_at: float = 0.0

    def to_dict(self) -> JsonObject:
        return {
            "version": 1, "plan_id": self.plan_id, "command": self.command.value,
            "revision": self.revision, "requested_at": self.requested_at,
        }

    @classmethod
    def from_json(cls, plan_id: str, value: JsonValue) -> ControlState:
        if not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != 1:
            raise CorruptDataError(f"Invalid control file for plan {plan_id}")
        command = value.get("command")
        revision = value.get("revision")
        timestamp = value.get("requested_at")
        if (
            value.get("plan_id") != plan_id or not isinstance(command, str)
            or type(revision) is not int or revision < 0
            or type(timestamp) not in (int, float) or timestamp < 0
        ):
            raise CorruptDataError(f"Invalid control state for plan {plan_id}")
        try:
            requested_at = float(timestamp)
            if not math.isfinite(requested_at):
                raise ValueError("Non-finite control timestamp")
            return cls(plan_id, ControlCommand(command), revision, requested_at)
        except (ValueError, OverflowError) as exc:
            raise CorruptDataError(f"Invalid control command for plan {plan_id}") from exc


class ControlStore:
    def __init__(self, config: Config) -> None:
        self.directory = config.controls_dir

    def path_for(self, plan_id: str) -> Path:
        validate_plan_id(plan_id)
        path = self.directory / f"{plan_id}.json"
        if path.is_symlink() or path.parent.is_symlink():
            raise StorageError(f"Control state cannot be accessed through a symlink: {path}")
        return path

    def read(self, plan_id: str) -> ControlState:
        path = self.path_for(plan_id)
        if not path.exists():
            return ControlState(plan_id)
        return ControlState.from_json(plan_id, read_json(path))

    def request(self, plan_id: str, command: ControlCommand) -> ControlState:
        path = self.path_for(plan_id)
        ensure_json(path, ControlState(plan_id).to_dict())

        def advance(value: JsonValue) -> JsonObject:
            old = ControlState.from_json(plan_id, value)
            if old.command is ControlCommand.ABORT and command is not ControlCommand.ABORT:
                return old.to_dict()
            return ControlState(plan_id, command, old.revision + 1, time.time()).to_dict()

        return ControlState.from_json(plan_id, update_json(path, advance))

    def action(self, plan_id: str) -> ControlAction | None:
        command = self.read(plan_id).command
        if command is ControlCommand.PAUSE:
            return ControlAction.PAUSE
        if command is ControlCommand.ABORT:
            return ControlAction.ABORT
        return None
