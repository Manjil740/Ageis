"""Read-only environment and status tools."""

from __future__ import annotations

import os
import platform
import sys

from forge import __version__
from forge.runtime import python_executable
from forge.shield.classifier import Risk
from forge.storage import JsonObject
from forge.tools.schema import object_schema
from forge.tools.types import ToolContext, ToolResult, ToolSpec


def status(context: ToolContext, args: JsonObject) -> ToolResult:
    return ToolResult.success(
        {
            "version": __version__,
            "workspace": str(context.workspace),
            "plan_id": context.plan_id,
            "llm_provider": context.config.llm_provider,
            "data_dir": str(context.config.data_dir),
        }
    )


def system_info(context: ToolContext, args: JsonObject) -> ToolResult:
    return ToolResult.success(
        {
            "os": platform.system(),
            "release": platform.release(),
            "architecture": platform.machine(),
            "python_version": platform.python_version(),
            "python_executable": python_executable(),
            "cpu_count": os.cpu_count(),
            "workspace": str(context.workspace),
        }
    )


TOOLS = (
    ToolSpec("status", "Report the current Forge and workspace context.", object_schema(), Risk.LOW, status),
    ToolSpec("system_info", "Report the host OS and Python runtime.", object_schema(), Risk.LOW, system_info),
)
