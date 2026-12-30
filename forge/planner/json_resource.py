"""Compile explicitly specified local JSON list-of-records APIs and independent tests."""

from __future__ import annotations

import keyword
from pathlib import PurePosixPath
import re

from forge.planner.function_tests import requested_functions


_UNSUPPORTED = re.compile(
    r"\b(?:delete|remove|update|filter|sort|search|encrypt|cli|gui|async|database|csv|thread|concurrent|merge|transaction|undo|timezone|http|flask|fastapi|network)\b", re.I)


def _field_for(word: str, names: list[str]) -> str | None:
    return next((name for name in names if word.casefold() in {name.casefold(), name.casefold() + "s"}), None)


def _contract(goal: str) -> tuple[str, str, str, list[str], dict[str, str]] | None:
    if not re.search(r"\bjson\b", goal, re.I) or _UNSUPPORTED.search(goal):
        return None
    functions = requested_functions(goal)
    loads = [name for name in functions if name.startswith(("load_", "read_"))]
    adds = [name for name in functions if name.startswith(("add_", "append_"))]
    if len(functions) != 2 or len(loads) != 1 or len(adds) != 1:
        return None
    load, add = loads[0], adds[0]
    args = functions[add]
    if len(functions[load]) != 1 or not 2 <= len(args) <= 7 or args[0] != functions[load][0] or not re.search(r"(?:path|file)", args[0], re.I):
        return None
    path, names = args[0], args[1:]
    if len(set(args)) != len(args) or any(keyword.iskeyword(name) or name.startswith("_") for name in (load, add, *args)) or set(args) & {"json", "math", "os", "tempfile", "Path", load, add}:
        return None
    if not re.search(r"\b(?:list|array)\b", goal, re.I) or not re.search(r"(?:\[\]|empty (?:list|array)).{0,60}\b(?:missing|not exist|absent)\b|\b(?:missing|absent|not exist)\b.{0,60}(?:\[\]|empty (?:list|array))", goal, re.I):
        return None
    record = re.search(r"\b(?:dictionary|dict|record|entry)\b\s+with\s+([^.!?]+)", goal, re.I)
    if not record or any(not re.search(r"\b" + re.escape(name) + r"\b", record[1], re.I) for name in names):
        return None
    if not re.search(r"\breturn(?:s|ing)?\s+(?:it|the (?:dictionary|dict|record|entry)|(?:a|the) new (?:entry|record|dictionary))\b", goal, re.I):
        return None
    if not re.search(r"\b(?:append|save|persist|write)\w*\b", goal, re.I):
        return None
    validation: dict[str, str] = {}
    if re.search(r"\b(?:reject|invalid|validate|require)\b", goal, re.I):
        rule_text = re.search(r"\breject\s+([^.!?]+?)\s+with\s+ValueError\b", goal, re.I)
        if not rule_text:
            return None
        clauses = re.split(r"\s+(?:or|and)\s+|,\s*", re.sub(r"zero or negative", "nonpositive", rule_text[1], flags=re.I), flags=re.I)
        for clause in clauses:
            match = re.fullmatch(r"(empty|non[- ]?positive)\s+([A-Za-z_]\w*)", clause.strip(), re.I)
            if not match or (field := _field_for(match[2], names)) is None or field in validation:
                return None
            validation[field] = "nonempty" if match[1].casefold() == "empty" else "positive"
    # Additional explicit validation constraints need the general planner.
    if re.search(r"\b(?:maximum|minimum|length|unique|duplicate|regex|format|range|integer only|decimal|case insensitive)\b", goal, re.I):
        return None
    return load, add, path, names, validation


def compile_record_store(goal: str, module: str) -> tuple[str, str] | None:
    """Use the user's explicit function and record contracts to avoid invented APIs."""
    contract = _contract(goal)
    if contract is None or not all(part.isidentifier() and not keyword.iskeyword(part) for part in module.split(".")):
        return None
    load, add, path, names, validation = contract
    code = [
        "import json", "import math", "import os", "from pathlib import Path", "import tempfile", "", "",
        f"def {load}({path}):",
        "    try:",
        f"        with Path({path}).open('r', encoding='utf-8') as stream:",
        "            entries = json.load(stream)",
        "    except FileNotFoundError:",
        "        return []",
        "    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):",
        "        raise ValueError('Expected a JSON list of records')",
        "    return entries", "", "",
        f"def {add}({', '.join([path, *names])}):",
    ]
    for name, rule in validation.items():
        if rule == "nonempty":
            code.extend([f"    if not isinstance({name}, str) or not {name}.strip():",
                         f"        raise ValueError({(name + ' must be a nonempty string')!r})"])
        else:
            code.extend([f"    if type({name}) not in (int, float) or {name} <= 0 or isinstance({name}, float) and not math.isfinite({name}):",
                         f"        raise ValueError({(name + ' must be a positive number')!r})"])
    record = ", ".join(f"{name!r}: {name}" for name in names)
    code.extend([
        f"    record = {{{record}}}", f"    entries = {load}({path})", "    entries.append(record)",
        f"    target = Path({path})", "    temporary = None", "    try:",
        "        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=target.parent, delete=False) as stream:",
        "            temporary = Path(stream.name)",
        "            json.dump(entries, stream, ensure_ascii=False, indent=2, allow_nan=False)",
        "            stream.flush()", "            os.fsync(stream.fileno())",
        "        os.replace(temporary, target)", "        temporary = None",
        "    finally:", "        if temporary is not None:", "            temporary.unlink(missing_ok=True)",
        "    return record", "",
    ])
    values = {name: 3.5 if validation.get(name) == "positive" else "Example" for name in names}
    more = {name: 2 if validation.get(name) == "positive" else "Second" for name in names}
    arguments = ", ".join(repr(values[name]) for name in names)
    second_args = ", ".join(repr(more[name]) for name in names)
    tests = [
        "import pytest", f"from {module} import {load}, {add}", "", "",
        "def test_store_roundtrip(tmp_path):", "    path = tmp_path / 'records.json'",
        f"    assert {load}(path) == []",
        f"    assert {add}(path, {arguments}) == {values!r}",
        f"    assert {add}(path, {second_args}) == {more!r}",
        f"    assert {load}(path) == {[values, more]!r}", ""
    ]
    for name, rule in validation.items():
        invalid = dict(values)
        invalid[name] = "" if rule == "nonempty" else -1
        invalid_args = ", ".join(repr(invalid[field]) for field in names)
        tests.extend(["", f"def test_invalid_{name}(tmp_path):", "    path = tmp_path / 'records.json'",
                      "    with pytest.raises(ValueError):", f"        {add}(path, {invalid_args})",
                      f"    assert {load}(path) == []"])
    return "\n".join(code) + "\n", "\n".join(tests) + "\n"
