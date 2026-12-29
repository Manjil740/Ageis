"""The tool catalog, invocation context and result contracts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from forge.config import Config
from forge.shield.classifier import Risk
from forge.shield.sandbox import WorkspaceJail
from forge.storage import JsonObject, JsonValue

if TYPE_CHECKING:
    from forge.memory.search import Memory
    from forge.service import PlanService


@dataclass(frozen=True, slots=True)
class ToolContext:
    workspace: Path
    config: Config
    plan_id: str | None = None
    remaining_wall_seconds: Callable[[], float] | None = field(default=None, repr=False)
    check_control: Callable[[], object] | None = field(default=None, repr=False)
    plan_service: PlanService | None = field(default=None, repr=False)
    memory: Memory | None = field(default=None, repr=False)
    jail: WorkspaceJail = field(init=False)

    def __post_init__(self) -> None:
        config = self.config
        jail = WorkspaceJail(
            self.workspace,
            protected=(
                config.plans_dir,
                config.memory_dir,
                config.logs_dir,
                config.controls_dir,
                config.voice_dir,
                config.data_dir / "approvals",
                config.data_dir / "research",
                config.data_dir / "notifications",
                config.settings_path,
                config.settings_path.with_name("settings.json.lock"),
            ),
        )
        object.__setattr__(self, "workspace", jail.root)
        object.__setattr__(self, "jail", jail)


@dataclass(frozen=True, slots=True)
class ToolResult:
    ok: bool
    data: JsonValue = None
    error: str | None = None
    meta: JsonObject = field(default_factory=dict)

    @classmethod
    def success(cls, data: JsonValue = None, *, meta: JsonObject | None = None) -> ToolResult:
        return cls(ok=True, data=data, meta={} if meta is None else meta)

    @classmethod
    def failure(
        cls,
        error: str,
        *,
        data: JsonValue = None,
        meta: JsonObject | None = None,
    ) -> ToolResult:
        return cls(ok=False, data=data, error=error, meta={} if meta is None else meta)

    def to_dict(self) -> JsonObject:
        return {"ok": self.ok, "data": self.data, "error": self.error, "meta": self.meta}


@dataclass(frozen=True, slots=True)
class PathRule:
    argument: str
    for_write: bool = False
    allow_root: bool = True
    entry: bool = False


ToolHandler = Callable[[ToolContext, JsonObject], ToolResult]
ToolPrepare = Callable[[ToolContext, JsonObject], JsonObject]
ToolPreview = Callable[[ToolContext, JsonObject], str]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    schema: JsonObject
    risk: Risk
    handler: ToolHandler
    paths: tuple[PathRule, ...] = ()
    prepare: ToolPrepare | None = None
    preview: ToolPreview | None = None
    network: bool = False
