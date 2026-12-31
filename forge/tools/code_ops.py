"""Python syntax validation and approved test execution."""

from __future__ import annotations

import os
from pathlib import Path
import re
import sys

from forge.runtime import python_executable
from forge.errors import ToolError
from forge.shield.classifier import Risk
from forge.storage import JsonObject, JsonValue
from forge.tools.schema import object_schema
from forge.tools.shell import command_preview, execute_command, prepare_command
from forge.tools.types import PathRule, ToolContext, ToolResult, ToolSpec


_EXCLUDED_DIRS = {".git", ".venv", "venv", "__pycache__", ".tox", ".mypy_cache", ".pytest_cache"}


def _python_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if not path.is_dir():
        raise ToolError(f"Python source path is not a file or directory: {path}")
    result: list[Path] = []

    def raise_error(error: OSError) -> None:
        raise error

    for root, directories, files in os.walk(path, followlinks=False, onerror=raise_error):
        directories[:] = sorted(name for name in directories if name not in _EXCLUDED_DIRS)
        result.extend(Path(root) / name for name in sorted(files) if name.endswith(".py"))
    return result


def python_syntax_check(context: ToolContext, args: JsonObject) -> ToolResult:
    path = context.jail.resolve(str(args["path"]))
    files = _python_files(path)
    errors: list[JsonValue] = []
    for candidate in files:
        source = context.jail.resolve(candidate)
        if not source.is_file():
            raise ToolError(f"Python source is not a regular file: {source}")
        try:
            compile(source.read_bytes(), str(source), "exec", dont_inherit=True)
        except SyntaxError as exc:
            errors.append(
                {
                    "path": str(source),
                    "line": exc.lineno,
                    "column": exc.offset,
                    "message": exc.msg,
                }
            )
    data: JsonObject = {"path": str(path), "checked": len(files), "errors": errors}
    if errors:
        return ToolResult.failure(f"{len(errors)} Python syntax error(s)", data=data)
    return ToolResult.success(data)


def prepare_tests(context: ToolContext, args: JsonObject) -> JsonObject:
    runner = str(args["runner"])
    extra = args["args"]
    if not isinstance(extra, list):
        raise ToolError("Test runner args must be an array")
    command: list[JsonValue] = [python_executable(), "-m", runner]
    if runner == "unittest":
        command.append("discover")
    command.extend(extra)
    return prepare_command(context, {**args, "command": command})


def run_tests(context: ToolContext, args: JsonObject) -> ToolResult:
    result = execute_command(context, args)
    if args.get("runner") == "unittest" and isinstance(result.data, dict):
        output = str(result.data.get("stdout", "")) + "\n" + str(result.data.get("stderr", ""))
        if re.search(r"\bRan 0 tests?\b", output):
            return ToolResult.failure("No unittest tests were discovered", data=result.data, meta={"code": "no_tests"})
    return result


TOOLS = (
    ToolSpec(
        "python_syntax_check", "Compile Python source without executing it or creating bytecode.",
        object_schema({"path": {"type": "string", "minLength": 1, "default": "."}}),
        Risk.LOW, python_syntax_check, paths=(PathRule("path"),),
    ),
    ToolSpec(
        "run_tests", "Run an approved Python pytest or unittest test suite.",
        object_schema(
            {
                "runner": {"type": "string", "enum": ["pytest", "unittest"], "default": "pytest"},
                "cwd": {"type": "string", "minLength": 1, "default": "."},
                "args": {"type": "array", "items": {"type": "string"}, "default": []},
                "timeout": {"type": "number", "exclusiveMinimum": 0},
            }
        ),
        Risk.HIGH, run_tests,
        paths=(PathRule("cwd", for_write=True),),
        prepare=prepare_tests, preview=command_preview,
    ),
)
