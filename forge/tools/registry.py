"""Single source of truth for tool schemas, risk metadata and dispatch."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from importlib import import_module
import json
import logging
import re

from forge.errors import ExecutionHalted, ForgeError, PolicyViolationError, ToolValidationError
from forge.shield.classifier import Risk, classify
from forge.shield.consent import ConsentManager, ConsentRequest
from forge.storage import JsonObject
from forge.tools.schema import validate_arguments
from forge.tools.types import ToolContext, ToolResult, ToolSpec


_logger = logging.getLogger(__name__)
_TOOL_NAME = re.compile(r"[a-z][a-z0-9_]*")
_BUILTIN_MODULES = (
    "system",
    "fs_ops",
    "shell",
    "code_ops",
    "memory_ops",
    "plan_ops",
    "web",
)


@dataclass(frozen=True, slots=True)
class AuthorizedTool:
    spec: ToolSpec
    arguments: JsonObject
    risk: Risk


class ToolRegistry:
    def __init__(self, *, hidden_tools: frozenset[str] = frozenset()) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._hidden_tools = hidden_tools

    def register(self, spec: ToolSpec) -> None:
        if not _TOOL_NAME.fullmatch(spec.name):
            raise ToolValidationError(f"Invalid tool name: {spec.name!r}")
        if spec.name in self._tools:
            raise ToolValidationError(f"Tool is already registered: {spec.name}")
        if spec.schema.get("type") != "object" or not isinstance(spec.risk, Risk):
            raise ToolValidationError(f"Invalid schema or risk metadata for {spec.name}")
        self._tools[spec.name] = spec

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._tools)

    def available_for_planning(self, name: str) -> bool:
        return name in self._tools and name not in self._hidden_tools

    def get(self, name: str) -> ToolSpec:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolValidationError(f"Unknown tool: {name}") from exc

    def catalog(self) -> list[JsonObject]:
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "risk": classify(spec.risk, network=spec.network).value,
                "args_schema": deepcopy(spec.schema),
            }
            for spec in self._tools.values() if spec.name not in self._hidden_tools
        ]

    def render_catalog(self) -> str:
        return json.dumps(self.catalog(), ensure_ascii=False, indent=2)

    def validate_args(
        self,
        name: str,
        arguments: JsonObject,
        *,
        allow_templates: bool = False,
        partial: bool = False,
    ) -> JsonObject:
        return validate_arguments(
            arguments, self.get(name).schema, allow_templates=allow_templates, partial=partial
        )

    @staticmethod
    def _prepare(spec: ToolSpec, context: ToolContext, arguments: JsonObject) -> JsonObject:
        for rule in spec.paths:
            if rule.argument not in arguments:
                continue
            value = arguments[rule.argument]
            if not isinstance(value, str):
                raise ToolValidationError(f"args.{rule.argument}: expected path string")
            arguments[rule.argument] = str(
                context.jail.resolve(
                    value,
                    for_write=rule.for_write,
                    allow_root=rule.allow_root,
                    entry=rule.entry,
                )
            )
        return spec.prepare(context, arguments) if spec.prepare is not None else arguments

    def authorize(
        self,
        name: str,
        arguments: JsonObject,
        context: ToolContext,
        *,
        consent: ConsentManager | None = None,
        requested_risk: Risk | str | None = None,
        consent_note: str = "",
    ) -> AuthorizedTool | ToolResult:
        """Validate, prepare and obtain consent for the exact effective arguments."""
        try:
            spec = self.get(name)
            try:
                override = Risk(requested_risk) if requested_risk is not None else None
            except ValueError as exc:
                raise ToolValidationError(f"Invalid requested risk: {requested_risk!r}") from exc
            risk = classify(spec.risk, override, network=spec.network)
            prepared = self._prepare(spec, context, validate_arguments(arguments, spec.schema))
            preview = spec.preview(context, prepared) if spec.preview is not None else ""
            if consent_note:
                preview = f"{consent_note}\n{preview}".rstrip()
            manager = consent if consent is not None else ConsentManager(context.config)
            request = ConsentRequest(context.plan_id, name, risk, deepcopy(prepared), preview)
            if not manager.authorize(request):
                return ToolResult.failure(
                    f"Consent denied for {name}",
                    meta={"code": "consent_denied", "risk": risk.value},
                )
        except ExecutionHalted:
            raise
        except Exception as exc:
            return self._dispatch_error(name, exc)
        return AuthorizedTool(spec, prepared, risk)

    def invoke(self, authorized: AuthorizedTool, context: ToolContext) -> ToolResult:
        try:
            result = authorized.spec.handler(context, authorized.arguments)
            return ToolResult(
                result.ok, result.data, result.error, {**result.meta, "risk": authorized.risk.value}
            )
        except ExecutionHalted:
            raise
        except Exception as exc:
            return self._dispatch_error(authorized.spec.name, exc)

    def dispatch(
        self,
        name: str,
        arguments: JsonObject,
        context: ToolContext,
        *,
        consent: ConsentManager | None = None,
        requested_risk: Risk | str | None = None,
        before_invoke: Callable[[JsonObject], None] | None = None,
        consent_note: str = "",
    ) -> ToolResult:
        """Validate, apply hard blocks, authorize, then invoke the registered handler."""
        authorized = self.authorize(
            name, arguments, context, consent=consent,
            requested_risk=requested_risk, consent_note=consent_note,
        )
        if isinstance(authorized, ToolResult):
            return authorized

        # The execution journal gets the exact authorized arguments before any
        # handler can cause effects. A failed checkpoint must prevent invocation.
        if before_invoke is not None:
            before_invoke(deepcopy(authorized.arguments))
        return self.invoke(authorized, context)

    @staticmethod
    def _dispatch_error(name: str, exc: Exception) -> ToolResult:
        if isinstance(exc, PolicyViolationError):
            return ToolResult.failure(str(exc), meta={"code": "blocked"})
        if isinstance(exc, ToolValidationError):
            return ToolResult.failure(str(exc), meta={"code": "invalid_arguments"})
        if isinstance(exc, (ForgeError, OSError, UnicodeError, LookupError)):
            return ToolResult.failure(str(exc), meta={"code": "tool_error"})
        _logger.error("Unexpected failure in tool %s", name, exc_info=exc)
        return ToolResult.failure(f"{type(exc).__name__}: {exc}", meta={"code": "internal_error"})


def build_registry(*, web_enabled: bool = False) -> ToolRegistry:
    registry = ToolRegistry(hidden_tools=frozenset() if web_enabled else frozenset({"web_fetch"}))
    for module_name in _BUILTIN_MODULES:
        module = import_module(f"forge.tools.{module_name}")
        for spec in module.TOOLS:
            registry.register(spec)
    return registry
