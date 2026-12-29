"""Execute and resume a complete Flask TODO API with a scripted local planner."""

from __future__ import annotations

import json
from pathlib import Path

from forge.config import Config
from forge.events import EventBus
from forge.llm.router import LLMRouter
from forge.planner.schema import PlanStatus, StepStatus
from forge.service import PlanService
from tests.fake_host import FakeHost
from tests.test_shield import RecordingPrompt


APP = """from flask import Flask, jsonify, request

app = Flask(__name__)
todos = {}
next_id = 1

@app.get("/todos")
def entries():
    return jsonify(list(todos.values()))

@app.post("/todos")
def create():
    global next_id
    data = request.get_json(silent=True) or {}
    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        return jsonify(error="title required"), 400
    item = {"id": next_id, "title": title, "done": False}
    todos[next_id] = item
    next_id += 1
    return jsonify(item), 201

@app.patch("/todos/<int:item_id>")
def update(item_id):
    if item_id not in todos:
        return jsonify(error="not found"), 404
    data = request.get_json(silent=True) or {}
    if type(data.get("done")) is not bool:
        return jsonify(error="done must be boolean"), 400
    todos[item_id]["done"] = data["done"]
    return jsonify(todos[item_id])

@app.delete("/todos/<int:item_id>")
def delete(item_id):
    if item_id not in todos:
        return jsonify(error="not found"), 404
    del todos[item_id]
    return "", 204
"""

TESTS = """from app import app

def test_todo_lifecycle():
    client = app.test_client()
    assert client.get("/todos").json == []
    assert client.post("/todos", json={}).status_code == 400
    created = client.post("/todos", json={"title": "Build Forge"})
    assert created.status_code == 201
    item = created.json
    assert item["done"] is False
    assert client.get("/todos").json == [item]
    url = f'/todos/{item["id"]}'
    assert client.patch(url, json={"done": True}).json["done"] is True
    assert client.delete(url).status_code == 204
    assert client.get("/todos").json == []
    assert client.patch(url, json={"done": True}).status_code == 404
"""


def test_generate_interrupt_and_resume_flask_todo_api(tmp_path: Path) -> None:
    goal = "build a flask todo api with tests"
    draft = {
        "steps": [
            {"id": "s1", "title": "Implement TODO API", "tool": "write_file",
             "args": {"path": "app.py", "content": APP},
             "verify": {"kind": "file_exists", "path": "app.py"}},
            {"id": "s2", "title": "Write API tests", "tool": "write_file",
             "args": {"path": "test_app.py", "content": TESTS},
             "verify": {"kind": "file_exists", "path": "test_app.py"}},
            {"id": "s3", "title": "Verify TODO API", "tool": "run_tests",
             "args": {"runner": "pytest", "args": ["-q"]}, "depends_on": ["s1", "s2"],
             "verify": {"kind": "exit_zero"}},
        ],
    }
    config = Config(data_dir=tmp_path / "data", step_timeout=30, max_replans=0)
    host = FakeHost(completions=[json.dumps(draft)])
    service = PlanService(config, router=LLMRouter(host, FakeHost()))
    workspace = tmp_path / "flask-project"
    plan = service.create(goal, workspace)
    events = EventBus()

    def interrupt(event) -> None:
        if event.name == "step.done" and event.payload.get("step_id") == "s1":
            raise KeyboardInterrupt

    events.subscribe("*", interrupt)
    paused = service.run(plan.id, yes=True, events=events)
    assert paused.status is PlanStatus.PAUSED and paused.steps[0].status is StepStatus.DONE
    assert (workspace / "app.py").read_text(encoding="utf-8") == APP
    original_mtime = (workspace / "app.py").stat().st_mtime_ns
    assert not (workspace / "test_app.py").exists()
    approved = RecordingPrompt(True)
    finished = service.resume(plan.id, yes=True, prompt=approved)
    assert finished.status is PlanStatus.DONE and finished.tool_calls == 3
    assert (workspace / "app.py").stat().st_mtime_ns == original_mtime
    assert (workspace / "test_app.py").read_text(encoding="utf-8") == TESTS
    assert finished.steps[2].result["exit_code"] == 0
    assert "1 passed" in finished.steps[2].result["stdout"]
    assert [request.tool for request in approved.requests] == ["run_tests"]
    assert service.memory.facts.all()[f"plan_summary:{plan.id}"].source_plan_id == plan.id
