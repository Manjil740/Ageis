"""Compile a small typed Flask resource contract into an API and behavioral tests.

This path is deliberately limited to single-resource, in-memory CRUD APIs. A
general project outline is used for larger applications and other frameworks.
"""

from __future__ import annotations

import ast
from dataclasses import replace
import math
from pathlib import PurePosixPath
import re

from forge.errors import PlanValidationError
from forge.llm.jsonmode import complete_validated_json
from forge.llm.ollama import OllamaProvider
from forge.planner.project import ProjectFile, _canonical_path, _explicit_files
from forge.planner.schema import PlanContext
from forge.storage import JsonObject, JsonValue
from forge.tools.types import ToolContext


_ROUTE = re.compile(r"\b(GET|POST|PATCH|PUT|DELETE)\s+(/[^\s,;]+)", re.I)
_COLLECTION = re.compile(r"/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+")
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_TYPE = {"str": "string", "int": "integer", "float": "number", "bool": "boolean"}
_UNSUPPORTED = re.compile(r"\b(?:database|sqlite|postgres|sqlalchemy|mysql|persistent|persistence|authentication|authorization|login|jwt|cors|pagination|filtering|sorting|upload|websocket|frontend|templates?|html|css|rate limit|deployment|blueprints?|relationships?|multi-resource|unittest|file storage|save to disk|file-based|json storage|uuid|regex|regular expression|max length|min length|email format|external api|webhooks?)\b", re.I)


def _requested_collection(goal: str) -> str | None:
    routes = [path.rstrip(".!") for _, path in _ROUTE.findall(goal)]
    if routes:
        roots = {re.sub(r"/(?:<[^>]+>|\{[^}]+\})$", "", path) for path in routes}
        return next(iter(roots)) if len(roots) == 1 else None
    explicit = re.search(r"\b(?:collection|endpoint|path|route)\s+(?:at\s+)?(/[A-Za-z0-9_/-]+)", goal, re.I)
    if explicit and _COLLECTION.fullmatch(explicit[1]):
        return explicit[1]
    match = re.search(r"\bflask\s+(?:rest\s+)?([a-z][\w-]*)\s+(?:crud\s+)?api\b", goal, re.I)
    if match and match[1].casefold() not in {"rest", "crud", "simple", "small", "basic", "web"}:
        noun = match[1].casefold()
        return "/" + (noun if noun.endswith("s") else noun[:-1] + "ies" if noun.endswith("y") else noun + "s")
    return None


def supports_flask_resource(goal: str, plan_context: PlanContext) -> bool:
    combined = " ".join([goal, *plan_context.constraints])
    combined = re.sub(r"\b(?:no|without)\s+(?:a\s+)?(?:database|persistent storage|authentication)\b", " ", combined, flags=re.I)
    if not re.search(r"\bflask\b", goal, re.I) or not re.search(r"\bapi\b", goal, re.I) or _UNSUPPORTED.search(combined):
        return False
    if re.search(r"\b(?:no|without|skip)\s+(?:unit\s+)?tests?\b", goal, re.I):
        return False
    routes = _ROUTE.findall(goal)
    if not routes and not re.search(r"\b(?:crud|todos?|to-do)\b", goal, re.I):
        return False
    if routes:
        collection = _requested_collection(goal)
        if collection is None or not _COLLECTION.fullmatch(collection):
            return False
        operations = {method.upper() for method, _ in routes}
        if not {"GET", "POST", "DELETE"} <= operations or not {"PATCH", "PUT"} & operations:
            return False
        for method, path in routes:
            path = path.rstrip(".!")
            item = path != collection
            if (item and not re.fullmatch(re.escape(collection) + r"/(?:<int:[A-Za-z_]\w*>|\{[A-Za-z_]\w*\})", path)) or (method.upper() in {"PATCH", "PUT", "DELETE"} and not item) or (method.upper() == "POST" and item):
                return False
    return True


def _valid_default(value: JsonValue, kind: str) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return type(value) is bool
    if kind == "integer":
        return type(value) is int
    return type(value) in {int, float} and (type(value) is int or math.isfinite(value))


def _explicit_fields(goal: str) -> dict[str, JsonObject]:
    pattern = r"\b([A-Za-z_]\w*)\s*\(\s*(string|str|boolean|bool|integer|int|number|float)\b([^)]*)\)"
    fields: dict[str, JsonObject] = {}
    for name, kind, options in re.findall(pattern, goal, re.I):
        if name.casefold() == "id":
            continue
        kind = _TYPE.get(kind.casefold(), kind.casefold())
        rule: JsonObject = {"name": name, "type": kind, "required": not bool(re.search(r"\boptional\b", options, re.I))}
        default = re.search(r"\bdefault(?:s\s+to)?\s*[:=]?\s*(\S+)", options, re.I)
        if default:
            raw = default[1].rstrip(",;")
            if raw.casefold() in {"true", "false"}:
                value: JsonValue = raw.casefold() == "true"
            else:
                try:
                    value = ast.literal_eval(raw)
                except (SyntaxError, ValueError):
                    value = raw
            if not _valid_default(value, kind):
                raise PlanValidationError(f"Explicit default for {name} must match its field type")
            rule.update({"required": False, "default": value})
        fields[name] = rule
    return fields


def _request_contract(provider: OllamaProvider, goal: str, plan_context: PlanContext) -> tuple[str, list[JsonObject]]:
    expected = _requested_collection(goal)
    explicit = _explicit_fields(goal)
    # TODO is a recognized resource convention when the request does not supply
    # a different field schema. The model still supplies the concrete contract.
    conventional_todo = bool(re.search(r"\btodos?\b", goal, re.I)) and not explicit
    system = ('Extract one resource schema for a simple Flask CRUD API. Return only JSON with collection '
              '(a URL path beginning /), fields (array of objects). Field keys: name, type, required, default. '
              'Use the key "default" only when a field has a default value. '
              'Allowed types: string, integer, number, boolean. Server generates integer id, so do not list id. '
              'Infer actual field names and defaults from the goal. Example: '
              '{"collection":"/books","fields":[{"name":"name","type":"string","required":true},'
              '{"name":"available","type":"boolean","required":false,"default":true}]}. '
              'Do not generate code or unrelated fields.')
    hints = f"\nRequired collection: {expected}" if expected else ""
    if explicit:
        hints += "\nExplicit field types: " + ", ".join(f"{name}: {rule['type']}" for name, rule in explicit.items())
    if conventional_todo:
        hints += "\nTODO fields: title (required string), done (optional boolean default false)."
    user = f"Goal: {goal}{hints}\nConstraints: {', '.join(plan_context.constraints) or 'None'}"
    model = replace(provider, temperature=0.0, response_schema=None, context_tokens=min(provider.context_tokens or 4096, 4096 if len(user) > 2500 else 2048))

    def validate(value: JsonValue) -> tuple[str, list[JsonObject]]:
        if not isinstance(value, dict) or set(value) != {"collection", "fields"} or not isinstance(value["collection"], str) or not _COLLECTION.fullmatch(value["collection"]):
            raise PlanValidationError("Specify one collection URL and a fields array")
        path = value["collection"]
        if expected and path != expected:
            raise PlanValidationError(f"The requested collection is {expected}, not {path}")
        raw = value["fields"]
        if not isinstance(raw, list) or not 1 <= len(raw) <= 20:
            raise PlanValidationError("Specify 1 to 20 editable fields")
        fields: list[JsonObject] = []
        seen: set[str] = set()
        for field in raw:
            if isinstance(field, dict) and "optional default" in field and "default" not in field:
                field = {**field, "default": field["optional default"]}
                del field["optional default"]
            if (not isinstance(field, dict) or set(field) - {"name", "type", "required", "optional", "default"}
                    or not isinstance(field.get("name"), str) or not _FIELD.fullmatch(field["name"])
                    or field["name"] in seen or not isinstance(field.get("type"), str)
                    or "required" in field and type(field["required"]) is not bool
                    or "optional" in field and type(field["optional"]) is not bool):
                raise PlanValidationError("Fields need unique names, type and boolean required; id is generated")
            name = field["name"]
            kind = _TYPE.get(field["type"].casefold(), field["type"].casefold())
            required = field.get("required", not field.get("optional", "default" in field))
            if name == "id":
                if kind != "integer":
                    raise PlanValidationError("The server-generated identifier must be an integer")
                continue
            if kind not in {"string", "integer", "number", "boolean"}:
                raise PlanValidationError(f"Unsupported field type for {name}")
            rule: JsonObject = {"name": name, "type": kind, "required": required}
            if "default" in field and not required:
                if not _valid_default(field["default"], kind):
                    raise PlanValidationError(f"Default value must match field {name}'s type")
                rule["default"] = field["default"]
            if name in explicit:
                if explicit[name]["type"] != kind:
                    raise PlanValidationError(f"Use the explicitly requested type for {name}")
                rule = explicit[name].copy()
            elif conventional_todo and name == "title":
                rule = {"name": "title", "type": "string", "required": True}
            elif conventional_todo and name == "done":
                rule = {"name": "done", "type": "boolean", "required": False, "default": False}
            fields.append(rule)
            seen.add(name)
        known = {field["name"]: field for field in fields}
        if not fields:
            raise PlanValidationError("At least one editable field is required")
        if explicit and any(name not in known or known[name]["type"] != rule["type"] for name, rule in explicit.items()):
            raise PlanValidationError("Include all explicitly named fields with their requested types")
        if conventional_todo and (not {"title", "done"} <= seen or known["title"]["type"] != "string"
                                  or known["done"]["type"] != "boolean" or known["done"].get("default") is not False):
            raise PlanValidationError("TODO needs title as a required string and done as a boolean defaulting to false")
        return path, fields

    return complete_validated_json(model, system, user, validate, max_tokens=384)


_APPLICATION = '''def create_app():
    app = Flask(__name__)
    records = {}
    next_id = 1
    lock = Lock()

    def payload(partial=False):
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) - set(FIELDS):
            return None, "Expected a JSON object with known fields"
        values = {}
        for name, rule in FIELDS.items():
            if name not in data:
                if partial:
                    continue
                if "default" in rule:
                    values[name] = rule["default"]
                elif rule["required"]:
                    return None, f"Missing field: {name}"
                continue
            value = data[name]
            kind = rule["type"]
            valid = (
                (kind == "string" and isinstance(value, str) and (not rule["required"] or bool(value.strip())))
                or (kind == "integer" and type(value) is int)
                or (kind == "number" and (type(value) is int or type(value) is float and isfinite(value)))
                or (kind == "boolean" and type(value) is bool)
            )
            if not valid:
                return None, f"Invalid field: {name}"
            values[name] = value
        return values, None

    def error(message, status):
        return jsonify(error=message), status

    @app.get(COLLECTION)
    def list_records():
        with lock:
            return jsonify(list(records.values()))

    @app.get(ITEM)
    def get_record(item_id):
        with lock:
            if item_id not in records:
                return error("Not found", 404)
            return jsonify(records[item_id])

    @app.post(COLLECTION)
    def create_record():
        nonlocal next_id
        values, problem = payload()
        if problem:
            return error(problem, 400)
        with lock:
            item = {"id": next_id, **values}
            records[next_id] = item
            next_id += 1
            return jsonify(item), 201

    @app.patch(ITEM)
    def update_record(item_id):
        with lock:
            if item_id not in records:
                return error("Not found", 404)
            values, problem = payload(partial=True)
            if problem:
                return error(problem, 400)
            records[item_id].update(values)
            return jsonify(records[item_id])

    @app.put(ITEM)
    def replace_record(item_id):
        with lock:
            if item_id not in records:
                return error("Not found", 404)
            values, problem = payload()
            if problem:
                return error(problem, 400)
            records[item_id] = {"id": item_id, **values}
            return jsonify(records[item_id])

    @app.delete(ITEM)
    def delete_record(item_id):
        with lock:
            if item_id not in records:
                return error("Not found", 404)
            del records[item_id]
            return "", 204

    return app


app = create_app()

if __name__ == "__main__":
    app.run()
'''


def _example(field: JsonObject, changed: bool = False) -> JsonValue:
    kind = field["type"]
    if kind == "string":
        return ("Updated " if changed else "Example ") + str(field["name"])
    if kind == "integer":
        return 8 if changed else 3
    if kind == "number":
        return 8.5 if changed else 3.5
    return not bool(field.get("default", False)) if changed else bool(field.get("default", False))


def _render(contract: tuple[str, list[JsonObject]], module: str, item_rule: str | None = None) -> tuple[str, str]:
    collection, fields = contract
    rules = {str(field["name"]): {key: value for key, value in field.items() if key != "name"} for field in fields}
    item_rule = re.sub(r"<int:[A-Za-z_]\w*>$", "<int:item_id>", item_rule) if item_rule else collection + "/<int:item_id>"
    app_source = ("from math import isfinite\nfrom threading import Lock\n\nfrom flask import Flask, jsonify, request\n\n\n"
                  f"COLLECTION = {collection!r}\nITEM = {item_rule!r}\nFIELDS = {rules!r}\n\n\n" + _APPLICATION)
    required = {str(field["name"]): _example(field) for field in fields if field["required"] and "default" not in field}
    defaults = {str(field["name"]): field["default"] for field in fields if "default" in field}
    changed = {str(field["name"]): _example(field, True) for field in fields}
    invalid = {str(fields[0]["name"]): None}
    tests = f'''from {module} import create_app

COLLECTION = {collection!r}
REQUIRED = {required!r}
DEFAULTS = {defaults!r}
CHANGED = {changed!r}
INVALID = {invalid!r}


def test_crud_lifecycle():
    client = create_app().test_client()
    assert client.get(COLLECTION).get_json() == []
    response = client.post(COLLECTION, json=REQUIRED)
    assert response.status_code == 201
    record = response.get_json()
    assert type(record["id"]) is int and record["id"] > 0
    assert record == {{"id": record["id"], **DEFAULTS, **REQUIRED}}
    item = f"{{COLLECTION}}/{{record['id']}}"
    assert client.get(COLLECTION).get_json() == [record]
    assert client.get(item).get_json() == record

    response = client.patch(item, json=CHANGED)
    assert response.status_code == 200
    assert response.get_json() == {{**record, **CHANGED}}
    assert client.get(item).get_json() == {{**record, **CHANGED}}

    response = client.put(item, json=REQUIRED)
    assert response.status_code == 200
    assert response.get_json() == record

    assert client.delete(item).status_code == 204
    assert client.get(COLLECTION).get_json() == []
    assert client.get(item).status_code == 404
    assert client.patch(item, json=CHANGED).status_code == 404
    assert client.delete(item).status_code == 404


def test_rejects_invalid_input():
    client = create_app().test_client()
    assert client.post(COLLECTION, data="not JSON").status_code == 400
    assert client.post(COLLECTION, json={{**REQUIRED, **INVALID}}).status_code == 400
    assert client.post(COLLECTION, json={{**REQUIRED, "id": 12}}).status_code == 400
    if REQUIRED:
        assert client.post(COLLECTION, json={{}}).status_code == 400
    created = client.post(COLLECTION, json=REQUIRED).get_json()
    item = f"{{COLLECTION}}/{{created['id']}}"
    assert client.patch(item, json=INVALID).status_code == 400
    assert client.get(item).get_json() == created
'''
    return app_source, tests


def plan_flask_resource(provider: OllamaProvider, goal: str, context: ToolContext, plan_context: PlanContext,
                        max_steps: int) -> tuple[list[JsonObject], JsonObject]:
    explicit = _explicit_files(goal)
    implementations = sorted(path for path in explicit if path.endswith(".py") and not ProjectFile(path, "").is_test)
    tests = sorted(path for path in explicit if ProjectFile(path, "").is_test)
    if len(implementations) > 1 or len(tests) > 1 or explicit - set(implementations + tests + ["requirements.txt"]):
        raise PlanValidationError("The resource scaffold supports one implementation module and one test module")
    app_path = _canonical_path(implementations[0] if implementations else "app.py", context)
    test_path = _canonical_path(tests[0] if tests else "test_app.py", context)
    module = ".".join(PurePosixPath(app_path).with_suffix("").parts)
    if not all(part.isidentifier() for part in module.split(".")):
        raise PlanValidationError("The implementation file must be importable as a Python module")
    contract = _request_contract(provider, goal, plan_context)
    item_routes = [route.rstrip(".!") for _, route in _ROUTE.findall(goal) if "<int:" in route]
    if len(set(item_routes)) > 1:
        raise PlanValidationError("Use one consistent item route for the resource")
    source, test_source = _render(contract, module, item_routes[0] if item_routes else None)
    # Check generated files before the plan reaches the user or a tool.
    compile(source, app_path, "exec", dont_inherit=True)
    compile(test_source, test_path, "exec", dont_inherit=True)
    files = [(app_path, source), (test_path, test_source)]
    if max_steps < 4 and "requirements.txt" in explicit:
        raise PlanValidationError("The named files and test run need at least four steps")
    if max_steps >= 4 and not re.search(r"\b(?:without|no|omit)\s+requirements\.txt\b", goal, re.I):
        files.append((_canonical_path("requirements.txt", context), "Flask\npytest\n"))
    steps: list[JsonObject] = []
    for index, (path, content) in enumerate(files, 1):
        verify: JsonObject = {"kind": "tool", "tool": "python_syntax_check", "args": {"path": path}} if path.endswith(".py") else {"kind": "file_exists", "path": path}
        steps.append({"id": f"s{index}", "title": f"Write {path}", "tool": "write_file", "args": {"path": path, "content": content},
                      "depends_on": [f"s{index - 1}"] if index > 1 else [], "verify": verify})
    steps.append({"id": f"s{len(files) + 1}", "title": "Run resource API behavior tests", "tool": "run_tests",
                  "args": {"runner": "pytest", "args": ["-q", test_path]}, "depends_on": [f"s{len(files)}"], "verify": {"kind": "exit_zero"}})
    return steps, {"collection": contract[0], "fields": contract[1]}
