from __future__ import annotations

import importlib.util
import json
from dataclasses import replace
from pathlib import Path

from forge.config import Config
from forge.llm.router import build_router
from forge.planner.flask_resource import supports_flask_resource
from forge.planner.schema import PlanContext, PlanStatus
from forge.service import PlanService
from forge.shield.consent import ConsentManager
from forge.tools.registry import build_registry
from forge.tools.types import ToolContext
from tests.fake_host import FakeHost, HTTPReply
from tests.test_shield import RecordingPrompt


def _response(content: str) -> HTTPReply:
    return HTTPReply({"message": {"content": content}, "done_reason": "stop"})


def test_typed_flask_resource_builds_and_runs_independent_tests(tmp_path: Path):
    contract = {"collection": "/products", "fields": [
        {"name": "name", "type": "string", "required": True, "default": "", "optional": False},
        {"name": "quantity", "type": "integer", "required": True},
        {"name": "active", "type": "boolean", "required": False, "default": False},
        {"name": "id", "type": "integer", "required": False, "default": 0},
    ]}
    host = FakeHost(post_responses=[_response(json.dumps(contract))])
    config = Config(data_dir=tmp_path / "data", model_plan="qwen2.5-coder:0.5b", max_replans=0)
    service = PlanService(config, router=build_router(config, post=host.post))
    workspace = tmp_path / "project"
    plan = service.create("Build a Flask product CRUD API with tests. Collection /products. Fields name (string), quantity (integer), active (boolean default true). Use in-memory storage.", workspace)
    assert plan.log[0]["strategy"] == "flask_resource"
    assert [step.tool for step in plan.steps] == ["write_file", "write_file", "write_file", "run_tests"]
    assert not list(workspace.iterdir())
    prompt = RecordingPrompt(True)
    completed = service.run(plan.id, prompt=prompt)
    assert completed.status is PlanStatus.DONE
    assert "2 passed" in completed.steps[-1].result["stdout"]
    assert len(host.post_requests) == 1
    assert any(request.tool == "run_tests" for request in prompt.requests)
    spec = importlib.util.spec_from_file_location("test_resource_app", workspace / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    client = module.create_app().test_client()
    assert client.post("/products", json={"quantity": 2}).status_code == 400
    created = client.post("/products", json={"name": "Example", "quantity": 2})
    assert created.status_code == 201 and created.get_json() == {"id": 1, "name": "Example", "quantity": 2, "active": True}
    assert client.patch("/products/1", json={"quantity": False}).status_code == 400
    assert client.patch("/products/1", json={"quantity": 3}).get_json()["quantity"] == 3
    assert client.delete("/products/1").status_code == 204
    assert client.get("/products/1").status_code == 404


def test_resource_strategy_does_not_replace_more_complex_requirements():
    assert supports_flask_resource("Build a Flask TODO API with tests", PlanContext())
    assert not supports_flask_resource("Build a Flask API for a weather provider with tests", PlanContext())
    assert not supports_flask_resource("Build a Flask TODO API using SQLite with tests", PlanContext())
    assert not supports_flask_resource("Build a Flask CRUD API with JWT authentication and tests", PlanContext())


def test_artifact_generation_uses_real_previous_source_and_rejects_added_dependency(tmp_path: Path):
    outline = {"files": [{"path": "calculator.py", "purpose": "Add numbers"},
                         {"path": "test_calculator.py", "purpose": "Test addition"}], "dependencies": []}
    host = FakeHost(post_responses=[
        _response(json.dumps(outline)),
        _response("import unrequested_package\n"),
        _response("```python\ndef add(a, b):\n    return a + b\n```"),
        _response("from calculator import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"),
    ])
    config = Config(data_dir=tmp_path / "data", model_plan="qwen2.5-coder:0.5b", model_fast="qwen2.5-coder:0.5b", max_replans=0)
    service = PlanService(config, router=build_router(config, post=host.post))
    workspace = tmp_path / "project"
    plan = service.create("Build a Python calculator with tests", workspace)
    assert plan.log[0]["strategy"] == "python_artifacts"
    assert plan.steps[0].deferred and plan.steps[1].deferred
    completed = service.run(plan.id, prompt=RecordingPrompt(True))
    assert completed.status is PlanStatus.DONE
    assert (workspace / "calculator.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert len(host.post_requests) == 4
    assert "Undeclared imports" in host.post_requests[2].payload["messages"][1]["content"]
    assert "def add(a, b)" in host.post_requests[3].payload["messages"][1]["content"]
    assert "format" not in host.post_requests[3].payload


def test_unittest_zero_tests_does_not_report_success(tmp_path: Path):
    config = replace(Config(), data_dir=tmp_path / "data")
    result = build_registry().dispatch("run_tests", {"runner": "unittest"}, ToolContext(tmp_path, config),
                                      consent=ConsentManager(config, prompt=RecordingPrompt(True)))
    assert not result.ok and "No unittest tests" in result.error


def test_project_tests_import_the_real_implementation():
    import ast
    import pytest
    from forge.errors import ResponseValidationError
    from forge.planner.project import _validate_project_tests, _target_source
    paths = {"calc.py", "test_calc.py"}
    with pytest.raises(ResponseValidationError, match="real implementation"):
        _validate_project_tests(ast.parse("def add(a,b): return a+b\ndef test_add(): assert add(1,2)==3"), paths)
    with pytest.raises(ResponseValidationError, match="redefine"):
        _validate_project_tests(ast.parse("from calc import add\ndef add(a,b): return a+b\ndef test_add(): assert add(1,2)==3"), paths)
    _validate_project_tests(ast.parse("from calc import add\ndef test_add(): assert add(1,2)==3"), paths)
    response = "# calc.py\ndef add(a,b): return a+b\n# test_calc.py\nfrom calc import add\n"
    assert _target_source(response, "calc.py", paths).endswith("return a+b")


def test_calculator_literal_oracles_checked_against_requested_operation():
    import ast
    import pytest
    from forge.errors import ResponseValidationError
    from forge.planner.project import _validate_calculator_oracles
    goal = "Create a calculator implementing add(a,b) and multiply(a,b)."
    with pytest.raises(ResponseValidationError, match="equal 0"):
        _validate_calculator_oracles(ast.parse("assert add(1,-1)==-2"), goal)
    _validate_calculator_oracles(ast.parse("assert multiply(-1,-1)==1"), goal)
    _validate_calculator_oracles(ast.parse("assert add(1,-1)==-2"), "Create a custom offset function called add(a,b)")


def test_arithmetic_api_compiles_independent_tests_without_model_test_source(tmp_path: Path):
    outline = {"files": [{"path": "math_ops.py", "purpose": "Implement arithmetic"},
                         {"path": "test_math_ops.py", "purpose": "Test arithmetic"}], "dependencies": []}
    host = FakeHost(post_responses=[
        _response(json.dumps(outline)),
        _response("def subtract(a, b): return a - b\ndef divide(a, b): return a / b\n"),
    ])
    config = Config(data_dir=tmp_path / "data", model_plan="qwen2.5-coder:0.5b",
                    model_fast="qwen2.5-coder:0.5b", max_replans=0)
    service = PlanService(config, router=build_router(config, post=host.post))
    plan = service.create("Create a Python calculator with pytest tests. Create math_ops.py and test_math_ops.py. Implement subtract(a,b) and divide(a,b).", tmp_path / "project")
    result = service.run(plan.id, prompt=RecordingPrompt(True))
    assert result.status is PlanStatus.DONE
    assert len(host.post_requests) == 2
    tests = (tmp_path / "project" / "test_math_ops.py").read_text()
    assert "from math_ops import subtract, divide" in tests
    assert "assert subtract(-2, 3) == -5" in tests
    assert "assert divide(-2, -3) == " in tests


def test_explicit_function_api_compiles_json_test_scenarios(tmp_path: Path):
    outline = {"files": [{"path": "notes.py", "purpose": "Implement file-backed notes"},
                         {"path": "test_notes.py", "purpose": "Test with temporary files"}], "dependencies": []}
    code = ("from pathlib import Path\n"
            "def load_note(path):\n    return Path(path).read_text() if Path(path).exists() else ''\n"
            "def save_note(path, text):\n    if not text: raise ValueError('empty note')\n    Path(path).write_text(text)\n    return text\n")
    fixture = {"$tmp": "note.txt"}
    cases = {"cases": [
        {"name": "missing_and_saved", "calls": [
            {"function": "load_note", "args": [fixture], "expected": ""},
            {"function": "save_note", "args": [fixture, "hello"], "expected": "hello"},
            {"function": "load_note", "args": [fixture], "expected": "hello"}]},
        {"name": "reject_empty", "calls": [{"function": "save_note", "args": [fixture, ""], "raises": "ValueError"}]}
    ]}
    host = FakeHost(post_responses=[_response(json.dumps(outline)), _response(code), _response(json.dumps(cases))])
    config = Config(data_dir=tmp_path / "data", model_plan="qwen2.5-coder:0.5b", model_fast="qwen2.5-coder:0.5b", max_replans=0)
    service = PlanService(config, router=build_router(config, post=host.post))
    goal = "Create a Python notes file with pytest tests. Write notes.py and test_notes.py. Implement load_note(path) and save_note(path, text). Reject empty text with ValueError."
    plan = service.create(goal, tmp_path / "project")
    result = service.run(plan.id, prompt=RecordingPrompt(True))
    assert result.status is PlanStatus.DONE
    assert len(host.post_requests) == 3 and "format" in host.post_requests[-1].payload
    tests = (tmp_path / "project" / "test_notes.py").read_text()
    assert "tmp_path / 'note.txt'" in tests and "pytest.raises(ValueError)" in tests


def test_function_case_compiler_rejects_paths_outside_fixture(tmp_path: Path):
    import pytest
    from forge.errors import ResponseValidationError
    from forge.planner.function_tests import _render_cases
    cases = {"cases": [
        {"name": "read", "calls": [{"function": "load", "args": [{"$tmp": "../outside"}], "expected": []}]},
        {"name": "empty", "calls": [{"function": "load", "args": [{"$tmp": "valid.json"}], "expected": []}]}
    ]}
    with pytest.raises(ResponseValidationError, match="safe file"):
        _render_cases(cases, "app", {"load": 1})


def test_json_record_store_compiles_explicit_load_append_contract(tmp_path: Path):
    outline = {"files": [{"path": "reading.py", "purpose": "Implement JSON reading records"},
                         {"path": "test_reading.py", "purpose": "Test storage"}], "dependencies": []}
    host = FakeHost(post_responses=[_response(json.dumps(outline))])
    config = Config(data_dir=tmp_path / "data", model_plan="qwen2.5-coder:0.5b", model_fast="qwen2.5-coder:0.5b", max_replans=0)
    service = PlanService(config, router=build_router(config, post=host.post))
    goal = ("Create a Python JSON reading log with pytest tests. Write reading.py and test_reading.py. "
            "Implement load_entries(file_path) returning a list of entries or [] if missing. "
            "Implement append_entry(file_path, title, pages) appending and saving a dictionary with title and pages, and returning it. "
            "Reject empty titles or nonpositive pages with ValueError.")
    plan = service.create(goal, tmp_path / "project")
    result = service.run(plan.id, prompt=RecordingPrompt(True))
    assert result.status is PlanStatus.DONE
    assert len(host.post_requests) == 1
    assert "os.replace" in (tmp_path / "project" / "reading.py").read_text()
    assert "test_invalid_pages" in (tmp_path / "project" / "test_reading.py").read_text()
    from forge.planner.json_resource import compile_record_store
    assert compile_record_store(goal + " Also implement editing and delete records.", "reading") is None
    assert compile_record_store(goal.replace("empty titles or nonpositive pages", "empty titles or duplicate pages"), "reading") is None
