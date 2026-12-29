"""Token-authenticated local TCP JSON-lines plan service."""

from __future__ import annotations

from collections.abc import Callable
import hmac
import json
from pathlib import Path
import secrets
import select
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
import time
from typing import Protocol

from forge.errors import ConfigError, ForgeError, ToolValidationError
from forge.planner.executor import ControlAction, check_control_action
from forge.service import PlanService, plan_summary
from forge.shield.consent import ConsentRequest
from forge.shield.classifier import Risk
from forge.storage import JsonObject, JsonValue
from forge.tools.schema import object_schema, validate_arguments


MAX_LINE_BYTES = 1024 * 1024
REQUEST_TIMEOUT = 120.0


class Channel(Protocol):
    def read(self, check: Callable[[], None] | None = None) -> JsonObject | None: ...
    def send(self, message: JsonObject) -> None: ...


def _invalid_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


class JsonLines:
    def __init__(self, connection: socket.socket) -> None:
        self.connection = connection
        self.buffer = bytearray()

    def read(self, check: Callable[[], None] | None = None) -> JsonObject | None:
        deadline = time.monotonic() + REQUEST_TIMEOUT
        while True:
            if check is not None:
                check()
            newline = self.buffer.find(b"\n")
            if newline >= 0:
                if newline > MAX_LINE_BYTES:
                    raise ToolValidationError("IPC request is too large")
                line = bytes(self.buffer[:newline])
                del self.buffer[:newline + 1]
                try:
                    value = json.loads(line.decode("utf-8"), parse_constant=_invalid_constant)
                except (UnicodeError, ValueError, RecursionError) as exc:
                    raise ToolValidationError("IPC requires a UTF-8 JSON object on each line") from exc
                if not isinstance(value, dict):
                    raise ToolValidationError("IPC request must be a JSON object")
                return value
            if len(self.buffer) > MAX_LINE_BYTES:
                raise ToolValidationError("IPC request is too large")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ToolValidationError("IPC request timed out")
            if not select.select([self.connection], [], [], min(0.1, remaining))[0]:
                continue
            chunk = self.connection.recv(4096)
            if not chunk:
                return None
            self.buffer.extend(chunk)

    def send(self, message: JsonObject) -> None:
        payload = json.dumps(message, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        self.connection.sendall(payload.encode("utf-8") + b"\n")


_TEXT: JsonObject = {"type": "string", "minLength": 1}
_YES: JsonObject = {"type": "boolean", "default": False}
_PLAN = object_schema({"plan_id": _TEXT}, required=("plan_id",))
_COMMANDS = {
    "new": object_schema({
        "goal": _TEXT, "workspace": _TEXT, "constraints": {"type": "array", "items": _TEXT, "default": []},
        "plan_only": {"type": "boolean", "default": False}, "yes": _YES,
    }, required=("goal",)),
    "run": object_schema({"plan_id": _TEXT, "yes": _YES}),
    "resume": object_schema({"plan_id": _TEXT, "yes": _YES}, required=("plan_id",)),
    "ls": object_schema(),
    "show": _PLAN,
    "pause": _PLAN,
    "abort": _PLAN,
}


class IPCSession:
    def __init__(self, service: PlanService, channel: Channel) -> None:
        self.service = service
        self.channel = channel

    def _authenticated(self, message: JsonObject) -> bool:
        token = message.get("token")
        if not self.service.config.ipc_token or not isinstance(token, str):
            return False
        try:
            return hmac.compare_digest(token.encode("utf-8"), self.service.config.ipc_token.encode("utf-8"))
        except UnicodeError:
            return False

    def _prompt(self, request_id: JsonValue, request: ConsentRequest) -> bool:
        nonce = secrets.token_hex(16)
        message: JsonObject = {
            "id": request_id, "event": "consent", "nonce": nonce,
            "request": {
                "plan_id": request.plan_id, "tool": request.tool, "risk": request.risk.value,
                "arguments": request.arguments, "preview": request.preview,
            },
        }

        def check() -> None:
            if request.plan_id is not None:
                check_control_action(self.service.controls.action(request.plan_id))

        try:
            self.channel.send(message)
            answer = self.channel.read(check)
        except (OSError, ToolValidationError):
            return False
        return (
            answer is not None and self._authenticated(answer)
            and answer.get("nonce") == nonce and answer.get("approve") is True
            and set(answer) == {"token", "nonce", "approve"}
        )

    def dispatch(self, request: JsonObject) -> JsonObject:
        raw_id = request.get("id")
        request_id = raw_id if type(raw_id) in (int, str) else None
        if not self._authenticated(request):
            return {"id": request_id, "ok": False, "error": "Authentication failed"}
        try:
            if set(request) - {"token", "id", "command", "args"}:
                raise ToolValidationError("Unknown IPC request fields")
            if raw_id is not None and request_id is None:
                raise ToolValidationError("IPC request id must be a string or integer")
            command = request.get("command")
            if not isinstance(command, str) or command not in _COMMANDS:
                raise ToolValidationError("Unknown IPC command")
            raw_args = request.get("args", {})
            if not isinstance(raw_args, dict):
                raise ToolValidationError("IPC arguments must be an object")
            args = validate_arguments(raw_args, _COMMANDS[command])
            data = self._command(command, args, request_id)
            return {"id": request_id, "ok": True, "data": data}
        except (ForgeError, OSError, ValueError) as exc:
            return {"id": request_id, "ok": False, "error": str(exc)}

    def _command(self, command: str, args: JsonObject, request_id: JsonValue) -> JsonValue:
        service = self.service
        plan_id = args.get("plan_id")

        def prompt(request: ConsentRequest) -> bool:
            return self._prompt(request_id, request)

        if command == "ls":
            return [plan_summary(plan) for plan in service.store.list_plans()]
        if command == "show":
            return service.store.load(str(plan_id)).to_dict()
        if command in {"pause", "abort"}:
            return service.stop(str(plan_id), ControlAction(command)).to_dict()
        if command == "new":
            from forge.assistant import app_query
            name = app_query(str(args["goal"]))
            if name is not None and not args["plan_only"]:
                from forge.desktop import open_visible
                if not prompt(ConsentRequest(None, "desktop_open", Risk.HIGH, {"application": name},
                                             "Move the visible pointer and keyboard to search for this installed app.")):
                    return {"direct": True, "message": "Desktop interaction declined."}
                return {"direct": True, "message": open_visible(name, service.config)}
            workspace = args.get("workspace")
            constraints = args["constraints"]
            assert isinstance(constraints, list)
            plan = service.create(str(args["goal"]), Path(workspace) if isinstance(workspace, str) else None,
                                  constraints=constraints)
            if args["plan_only"]:
                return plan.to_dict()
            return service.run(plan.id, yes=bool(args["yes"]), prompt=prompt).to_dict()
        if command == "resume":
            result = service.resume(str(plan_id), yes=bool(args["yes"]), prompt=prompt)
            return result.to_dict()
        return service.run(
            plan_id if isinstance(plan_id, str) else None, yes=bool(args["yes"]), prompt=prompt,
        ).to_dict()

    def serve(self) -> None:
        while True:
            try:
                request = self.channel.read()
                if request is None:
                    return
                response = self.dispatch(request)
                self.channel.send(response)
                if not self._authenticated(request):
                    return
            except ToolValidationError as exc:
                self.channel.send({"ok": False, "error": str(exc)})
                return
            except OSError:
                return


class _Handler(BaseRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(15)
        IPCSession(self.server.service, JsonLines(self.request)).serve()


class IPCServer(ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, service: PlanService, port: int | None = None) -> None:
        if not service.config.ipc_token:
            raise ConfigError("Set FORGE_IPC_TOKEN to a strong random token before starting IPC")
        self.service = service
        super().__init__(("127.0.0.1", service.config.ipc_port if port is None else port), _Handler)


def run_ipc(service: PlanService) -> int:
    try:
        with IPCServer(service) as server:
            print(f"Forge IPC listening on 127.0.0.1:{server.server_address[1]}. Press Ctrl+C to stop.", flush=True)
            server.serve_forever(poll_interval=0.25)
    except OSError as exc:
        raise ConfigError(f"Cannot start Forge IPC: {exc}") from exc
    return 0
