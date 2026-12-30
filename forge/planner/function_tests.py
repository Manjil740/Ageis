"""Compile small declarative pytest scenarios for explicitly requested Python functions."""

from __future__ import annotations

import ast
from pathlib import PurePosixPath, PureWindowsPath
import re

from forge.errors import ForgeError, LLMError, ResponseValidationError
from forge.llm.base import Provider
from forge.llm.jsonmode import complete_validated_json
from forge.planner.schema import Plan, StepStatus
from forge.storage import JsonValue
from forge.tools.types import ToolContext


_SIGNATURE = re.compile(r"(?<![.\w])([A-Za-z_]\w*)\s*\(\s*([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*\)")
_UNSUPPORTED = re.compile(r"\b(?:flask|fastapi|django|http|gui|cli|async|thread|subprocess|integration|mock|database|socket|websocket|network)\b", re.I)
_EXCEPTIONS = {"ValueError", "TypeError", "FileNotFoundError", "KeyError", "IndexError", "ZeroDivisionError", "RuntimeError"}


def requested_functions(goal: str) -> dict[str, list[str]]:
    """Identify named function declarations, rather than incidental example calls."""
    functions: dict[str, list[str]] = {}
    for match in re.finditer(r"\b(?:implement|define|provide|expose)\s+(?:(?:the\s+)?functions?\s+)?`?", goal, re.I):
        position = match.end()
        while signature := _SIGNATURE.match(goal, position):
            functions[signature[1]] = [argument.strip() for argument in signature[2].split(",")]
            separator = re.match(r"`?\s*(?:,\s*(?:and\s+)?|and\s+)`?", goal[signature.end():], re.I)
            if separator is None:
                break
            position = signature.end() + separator.end()
    return functions


def requested_signatures(goal: str) -> dict[str, int]:
    return {name: len(arguments) for name, arguments in requested_functions(goal).items()}


def _argument(value: JsonValue) -> tuple[str, bool]:
    if isinstance(value, dict) and "$tmp" in value:
        name = value["$tmp"]
        if set(value) != {"$tmp"} or not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", name) or PureWindowsPath(name).is_reserved() or name.endswith("."):
            raise ResponseValidationError("Temporary arguments must name a safe file, for example {\"$tmp\":\"data.json\"}.")
        return f"tmp_path / {name!r}", True
    return repr(value), False


def _render_cases(raw: JsonValue, module: str, signatures: dict[str, int]) -> str:
    if not isinstance(raw, dict) or set(raw) != {"cases"} or not isinstance(raw["cases"], list) or not 2 <= len(raw["cases"]) <= 8:
        raise ResponseValidationError("Return two to eight test cases in a cases array.")
    lines = [f"from {module} import {', '.join(signatures)}", "import pytest"]
    covered: set[str] = set()
    names: set[str] = set()
    for case in raw["cases"]:
        if not isinstance(case, dict) or set(case) != {"name", "calls"} or not isinstance(case["name"], str) or not isinstance(case["calls"], list) or not 1 <= len(case["calls"]) <= 8:
            raise ResponseValidationError("Each case must have a name and one to eight calls.")
        name = re.sub(r"[^a-zA-Z0-9_]+", "_", case["name"]).strip("_")[:45].lower()
        if not name or name in names:
            raise ResponseValidationError("Give every case a distinct descriptive name.")
        names.add(name)
        body: list[str] = []
        use_temp = False
        for call in case["calls"]:
            if not isinstance(call, dict) or set(call) not in ({"function", "args", "expected"}, {"function", "args", "raises"}):
                raise ResponseValidationError("Every call needs function, args, and exactly one expected value or exception.")
            function = call["function"]
            arguments = call["args"]
            if not isinstance(function, str) or function not in signatures or not isinstance(arguments, list) or len(arguments) != signatures[function]:
                raise ResponseValidationError("Call only requested functions with their declared argument counts.")
            items = [_argument(argument) for argument in arguments]
            use_temp = use_temp or any(temporary for _, temporary in items)
            expression = f"{function}({', '.join(value for value, _ in items)})"
            covered.add(function)
            if "raises" in call:
                error = call["raises"]
                if not isinstance(error, str) or error not in _EXCEPTIONS:
                    raise ResponseValidationError("Use a supported built-in exception type.")
                body.extend([f"    with pytest.raises({error}):", f"        {expression}"])
            else:
                body.append(f"    assert {expression} == {call['expected']!r}")
        lines.extend(["", "", f"def test_{name}({'tmp_path' if use_temp else ''}):", *body])
    if covered != set(signatures):
        raise ResponseValidationError("Include assertions covering every explicitly requested function.")
    return "\n".join(lines) + "\n"


def compile_function_tests(provider: Provider, plan: Plan, context: ToolContext, paths: set[str]) -> str | None:
    """Use a bounded, non-executable case contract when the user gives simple signatures."""
    if _UNSUPPORTED.search(plan.goal) or re.search(r"\b\d+\s+(?:unit\s+)?tests?\b", plan.goal, re.I):
        return None
    signatures = requested_signatures(plan.goal)
    if not signatures or len(signatures) > 6:
        return None
    runner = next((step.args.get("runner") for step in plan.steps if step.tool == "run_tests"), None)
    if runner != "pytest":
        return None
    implementation_paths = [path for path in paths if path.endswith(".py") and not (
        PurePosixPath(path).name.startswith("test_") or PurePosixPath(path).name.endswith("_test.py")
        or PurePosixPath(path).name == "tests.py")]
    if len(implementation_paths) != 1:
        return None
    path = implementation_paths[0]
    if not any(step.status is StepStatus.DONE and step.args.get("path") == path for step in plan.steps):
        return None
    module = ".".join(PurePosixPath(path).with_suffix("").parts)
    if not all(part.isidentifier() for part in module.split(".")):
        return None
    try:
        source = context.jail.resolve(path)
        if source.stat().st_size > 100_000:
            return None
        tree = ast.parse(source.read_text(encoding="utf-8"))
    except (ForgeError, OSError, SyntaxError, UnicodeError):
        return None
    actual = {node.name: len(node.args.posonlyargs) + len(node.args.args) for node in tree.body
              if isinstance(node, ast.FunctionDef) and not node.args.kwonlyargs and node.args.vararg is None and node.args.kwarg is None}
    if any(actual.get(name) != count for name, count in signatures.items()):
        return None
    system = (
        'Generate independent unit test scenarios for the requested Python functions. Return JSON only: '
        '{"cases":[{"name":"valid","calls":[{"function":"example","args":[1],"expected":2}]},'
        '{"name":"invalid","calls":[{"function":"example","args":[-1],"raises":"ValueError"}]}]}. '
        'Use only listed functions. Expected results must follow the user requirements, not an implementation. '
        'For a temporary filename/path argument use {"$tmp":"data.json"}. Equal filenames within one test share the same '
        'temporary directory. Include independent success and failure checks if applicable. Keep 2-4 short test cases, '
        'cover every function, and provide either expected or raises for each call. Do not generate Python code.'
    )
    user = f"Requirements: {plan.goal}\nFunctions and positional argument counts: {signatures}"
    try:
        return complete_validated_json(provider, system, user, lambda value: _render_cases(value, module, signatures),
                                       max_tokens=480, attempts=2)
    except (LLMError, ResponseValidationError):
        # Complex or under-specified expectations can still use the normal
        # validated source-generation path.
        return None
