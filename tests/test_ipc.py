from __future__ import annotations

import json
from pathlib import Path

import pytest

from forge.config import Config
from forge.errors import ConfigError, ToolValidationError
from forge.llm.router import LLMRouter
from forge.planner.schema import Plan, PlanStatus, Step
from forge.service import PlanService
from forge.ui.ipc import IPCServer, IPCSession, JsonLines
from tests.fake_host import FakeHost


class Channel:
    def __init__(self, *, approve: bool = False, token: str = "secret") -> None:
        self.approve = approve
        self.token = token
        self.wrong_nonce = False
        self.sent = []

    def send(self, message):
        self.sent.append(message)

    def read(self, check=None):
        if check:
            check()
        nonce = "stale" if self.wrong_nonce else self.sent[-1]["nonce"]
        return {"token": self.token, "nonce": nonce, "approve": self.approve}


def _service(root: Path, *, token: str = "secret") -> PlanService:
    config = Config(data_dir=root / "data", ipc_token=token)
    host = FakeHost(completions=['{"steps":[{"id":"s1","title":"Status","tool":"status"}]}'])
    return PlanService(config, router=LLMRouter(host, FakeHost()))


def test_ipc_authentication_and_plan_commands(tmp_path: Path) -> None:
    service = _service(tmp_path)
    session = IPCSession(service, Channel())
    unauthorized = session.dispatch({"token": "wrong", "command": "new", "args": {"goal": "bad"}})
    assert not unauthorized["ok"] and not service.store.list_plans()
    response = session.dispatch({
        "token": "secret", "id": "1", "command": "new",
        "args": {"goal": "Inspect", "workspace": str(tmp_path / "workspace"), "plan_only": True},
    })
    assert response["ok"] and response["id"] == "1"
    plan_id = response["data"]["id"]
    request = {"token": "secret", "args": {"plan_id": plan_id}}
    assert session.dispatch({**request, "command": "show"})["data"]["status"] == "ready"
    assert session.dispatch({"token": "secret", "command": "ls"})["data"][0]["id"] == plan_id
    assert session.dispatch({**request, "command": "pause"})["data"]["status"] == "paused"
    assert session.dispatch({**request, "command": "resume"})["data"]["status"] == "done"
    assert not session.dispatch({"token": "secret", "command": "shell"})["ok"]


def test_ipc_high_risk_requires_authenticated_nonce_even_with_yes(tmp_path: Path) -> None:
    service = _service(tmp_path)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    scratch = workspace / "scratch.txt"
    scratch.write_text("temporary", encoding="utf-8")
    plan = service.store.create(Plan("plan_ipc_consent", "Clean test file", workspace, [
        Step("s1", "Delete scratch", tool="delete_path", args={"path": "scratch.txt"}),
    ], status=PlanStatus.READY))
    channel = Channel(approve=True, token="wrong")
    session = IPCSession(service, channel)
    request = {"token": "secret", "args": {"plan_id": plan.id, "yes": True}}
    result = session.dispatch({**request, "command": "run"})
    assert result["data"]["status"] == "paused" and scratch.exists()
    assert channel.sent[0]["request"]["risk"] == "high"
    channel.token = "secret"
    channel.wrong_nonce = True
    result = session.dispatch({**request, "command": "resume"})
    assert result["data"]["status"] == "paused" and scratch.exists()
    channel.wrong_nonce = False
    result = session.dispatch({**request, "command": "resume"})
    assert result["data"]["status"] == "done" and not scratch.exists()


def test_ipc_application_launch_uses_visible_path_with_consent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(tmp_path)
    channel = Channel()
    calls = []
    monkeypatch.setattr("forge.desktop.open_visible", lambda name, config: calls.append(name) or "Opened application")
    session = IPCSession(service, channel)
    request = {"token": "secret", "command": "new", "args": {"goal": "open TLauncher", "yes": True}}
    assert session.dispatch(request)["data"]["message"] == "Desktop interaction declined."
    assert calls == []
    channel.approve = True
    assert session.dispatch(request)["data"]["message"] == "Opened application"
    assert calls == ["TLauncher"] and not service.store.list_plans()


def test_ipc_rejects_empty_token_before_opening_socket(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="FORGE_IPC_TOKEN"):
        IPCServer(_service(tmp_path, token=""))


def test_json_lines_fragmented_messages_and_invalid_input(monkeypatch: pytest.MonkeyPatch) -> None:
    class Socket:
        def __init__(self):
            self.chunks = iter([b'{"command":', b'"ls"}\n{"id":2}\n', b'not-json\n'])
            self.sent = b""
        def recv(self, size):
            return next(self.chunks, b"")
        def sendall(self, data):
            self.sent += data

    fake = Socket()
    monkeypatch.setattr("forge.ui.ipc.select.select", lambda reads, *_: (reads, [], []))
    channel = JsonLines(fake)
    assert channel.read() == {"command": "ls"}
    assert channel.read() == {"id": 2}
    channel.send({"ok": True})
    assert json.loads(fake.sent) == {"ok": True}
    with pytest.raises(ToolValidationError, match="JSON"):
        channel.read()
