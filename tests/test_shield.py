from __future__ import annotations

import base64
from dataclasses import dataclass, field
import os
from pathlib import Path

import pytest

from forge.config import Config
from forge.errors import CorruptDataError, PolicyViolationError
from forge.shield.classifier import Risk, classify, enforce_command_denylist
from forge.shield.consent import ConsentManager, ConsentRequest, console_prompt
from forge.shield.sandbox import WorkspaceJail, is_system_path
from forge.storage import read_json, write_json
from forge.tools.registry import build_registry
from forge.tools.types import ToolContext


@dataclass(slots=True)
class RecordingPrompt:
    approved: bool = True
    requests: list[ConsentRequest] = field(default_factory=list)

    def __call__(self, request: ConsentRequest) -> bool:
        self.requests.append(request)
        return self.approved


@pytest.fixture
def context(tmp_path: Path) -> ToolContext:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return ToolContext(workspace, Config(data_dir=tmp_path / "data"), "plan_test")


def test_risk_can_only_be_raised() -> None:
    assert classify(Risk.HIGH, Risk.LOW) is Risk.HIGH
    assert classify(Risk.LOW, Risk.MEDIUM) is Risk.MEDIUM
    assert classify(Risk.LOW, network=True) is Risk.HIGH
    assert classify(Risk.MEDIUM, outside_workspace=True) is Risk.HIGH


def test_medium_approval_is_persisted_per_plan_and_tool(context: ToolContext) -> None:
    first = RecordingPrompt()
    manager = ConsentManager(context.config, prompt=first)
    request = ConsentRequest(context.plan_id, "write_file", Risk.MEDIUM, {})
    assert manager.authorize(request)
    assert manager.authorize(request)
    assert len(first.requests) == 1
    assert read_json(context.config.data_dir / "approvals" / "plan_test.json") == {
        "version": 1, "plan_id": "plan_test", "medium_tools": ["write_file"]
    }

    second = RecordingPrompt()
    resumed = ConsentManager(context.config, prompt=second)
    assert resumed.authorize(request)
    assert resumed.authorize(ConsentRequest(context.plan_id, "patch_file", Risk.MEDIUM, {}))
    assert resumed.authorize(ConsentRequest("another_plan", "write_file", Risk.MEDIUM, {}))
    assert len(second.requests) == 2


def test_yes_never_autoapproves_high_and_can_remember_medium(context: ToolContext) -> None:
    prompt = RecordingPrompt(approved=False)
    manager = ConsentManager(context.config, yes=True, prompt=prompt)
    assert manager.authorize(ConsentRequest(context.plan_id, "read_file", Risk.LOW, {}))
    medium = ConsentRequest(context.plan_id, "write_file", Risk.MEDIUM, {})
    assert manager.authorize(medium)
    assert ConsentManager(context.config, prompt=prompt).authorize(medium)
    high = ConsentRequest(context.plan_id, "execute_command", Risk.HIGH, {})
    assert not manager.authorize(high)
    assert not manager.authorize(high)
    assert prompt.requests == [high, high]


def test_high_approval_never_persists(context: ToolContext) -> None:
    prompt = RecordingPrompt()
    request = ConsentRequest(context.plan_id, "delete_path", Risk.HIGH, {})
    assert ConsentManager(context.config, prompt=prompt).authorize(request)
    assert ConsentManager(context.config, yes=True, prompt=prompt).authorize(request)
    assert len(prompt.requests) == 2
    assert not (context.config.data_dir / "approvals").exists()


def test_string_risk_cannot_bypass_high_consent(context: ToolContext) -> None:
    prompt = RecordingPrompt(False)
    request = ConsentRequest(context.plan_id, "execute_command", "high", {})
    assert not ConsentManager(context.config, yes=True, prompt=prompt).authorize(request)
    assert len(prompt.requests) == 1


def test_denied_medium_is_not_remembered(context: ToolContext) -> None:
    prompt = RecordingPrompt(approved=False)
    manager = ConsentManager(context.config, prompt=prompt)
    request = ConsentRequest(context.plan_id, "append_file", Risk.MEDIUM, {})
    assert not manager.authorize(request)
    prompt.approved = True
    assert manager.authorize(request)
    assert manager.authorize(request)
    assert len(prompt.requests) == 2


def test_low_autoapproval_config_can_be_disabled(tmp_path: Path) -> None:
    prompt = RecordingPrompt(approved=False)
    config = Config(data_dir=tmp_path, auto_approve_low=False)
    request = ConsentRequest("plan", "status", Risk.LOW, {})
    assert not ConsentManager(config, prompt=prompt).authorize(request)
    assert ConsentManager(config, yes=True, prompt=prompt).authorize(request)
    assert len(prompt.requests) == 1


def test_corrupt_approval_store_fails_closed(context: ToolContext) -> None:
    path = context.config.data_dir / "approvals" / "plan_test.json"
    write_json(path, {"version": 1, "plan_id": "another_plan", "medium_tools": ["write_file"]})
    manager = ConsentManager(context.config, yes=True)
    with pytest.raises(CorruptDataError):
        manager.authorize(ConsentRequest(context.plan_id, "write_file", Risk.MEDIUM, {}))


def test_invalid_plan_id_cannot_escape_approval_directory(context: ToolContext) -> None:
    with pytest.raises(PolicyViolationError):
        ConsentManager(context.config, yes=True).authorize(
            ConsentRequest("../outside", "write_file", Risk.MEDIUM, {})
        )


def test_console_consent_eof_denies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def unavailable(prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", unavailable)
    request = ConsentRequest("plan", "execute_command", Risk.HIGH, {"command": ["echo", "test"]})
    assert not console_prompt(request)
    assert "echo" in capsys.readouterr().out


def test_console_escapes_terminal_control_characters(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt: "no")
    request = ConsentRequest("plan", "execute_command", Risk.HIGH, {}, "\x1b[2J")
    assert not console_prompt(request)
    assert "\x1b" not in capsys.readouterr().out


@pytest.mark.parametrize("value", ["../outside", "sub/../file", r"sub\..\file", "", "a\x00b"])
def test_reject_parent_traversal_and_invalid_paths(context: ToolContext, value: str) -> None:
    with pytest.raises(PolicyViolationError):
        context.jail.resolve(value)


def test_absolute_outside_path_rejected(context: ToolContext, tmp_path: Path) -> None:
    for path in (tmp_path / "outside.txt", tmp_path / "missing"):
        with pytest.raises(PolicyViolationError, match="outside"):
            context.jail.resolve(path)
    inside = context.workspace / "inside.txt"
    assert context.jail.resolve(inside) == inside


def _link(path: Path, target: Path, directory: bool = False) -> None:
    try:
        path.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Host cannot create symlinks: {exc}")


def test_symlink_escape_rejected_before_consent(context: ToolContext, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    sensitive = outside / "data.txt"
    sensitive.write_text("unchanged", encoding="utf-8")
    _link(context.workspace / "escape", outside, directory=True)
    _link(context.workspace / "file", sensitive)
    prompt = RecordingPrompt()
    consent = ConsentManager(context.config, yes=True, prompt=prompt)
    registry = build_registry()
    for tool, args in (
        ("read_file", {"path": "file"}),
        ("write_file", {"path": "escape/data.txt", "content": "changed"}),
        ("delete_path", {"path": "file"}),
        ("make_dir", {"path": "escape/new"}),
    ):
        result = registry.dispatch(tool, args, context, consent=consent)
        assert result.meta["code"] == "blocked"
        assert not result.ok
    assert prompt.requests == []
    assert sensitive.read_text(encoding="utf-8") == "unchanged"
    assert not (outside / "new").exists()


def test_path_is_rechecked_after_human_consent(context: ToolContext, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")
    target = context.workspace / "target.txt"

    def prompt(request: ConsentRequest) -> bool:
        _link(target, outside)
        return True

    result = build_registry().dispatch(
        "write_file", {"path": "target.txt", "content": "overwrite"}, context,
        consent=ConsentManager(context.config, prompt=prompt),
    )
    assert result.meta["code"] == "blocked"
    assert outside.read_text(encoding="utf-8") == "keep"


def test_internal_symlink_delete_does_not_remove_target(context: ToolContext) -> None:
    target = context.workspace / "target.txt"
    target.write_text("keep", encoding="utf-8")
    link = context.workspace / "link.txt"
    _link(link, target)
    assert context.jail.resolve(link) == target
    registry = build_registry()
    result = registry.dispatch(
        "delete_path", {"path": "link.txt"}, context,
        consent=ConsentManager(context.config, prompt=RecordingPrompt()),
    )
    assert result.ok
    assert target.read_text(encoding="utf-8") == "keep"
    assert not link.is_symlink()


def test_recursive_delete_does_not_follow_external_symlink(context: ToolContext, tmp_path: Path) -> None:
    directory = context.workspace / "tree"
    directory.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "preserve.txt").write_text("keep", encoding="utf-8")
    _link(directory / "escape", outside, directory=True)
    result = build_registry().dispatch(
        "delete_path", {"path": "tree", "recursive": True}, context,
        consent=ConsentManager(context.config, prompt=RecordingPrompt()),
    )
    assert result.ok
    assert not directory.exists()
    assert (outside / "preserve.txt").read_text(encoding="utf-8") == "keep"


def test_runtime_state_inside_workspace_is_protected(tmp_path: Path) -> None:
    workspace = tmp_path / "project"
    workspace.mkdir()
    config = Config(data_dir=workspace / "data")
    context = ToolContext(workspace, config, "plan_test")
    registry = build_registry()
    prompt = RecordingPrompt()
    consent = ConsentManager(config, yes=True, prompt=prompt)
    write_json(config.settings_path, {"sentinel": True})
    for tool, arguments in (
        ("read_file", {"path": "data/settings.json"}),
        ("write_file", {"path": "data/approvals/plan_test.json", "content": "{}"}),
        ("delete_path", {"path": "data", "recursive": True}),
    ):
        result = registry.dispatch(tool, arguments, context, consent=consent)
        assert result.meta["code"] == "blocked", result
    assert not prompt.requests
    assert read_json(config.settings_path) == {"sentinel": True}
    assert registry.dispatch(
        "write_file", {"path": "data/output.txt", "content": "project data"},
        context, consent=consent,
    ).ok


def test_root_and_system_writes_blocked(context: ToolContext) -> None:
    registry = build_registry()
    prompt = RecordingPrompt()
    result = registry.dispatch(
        "delete_path", {"path": ".", "recursive": True}, context,
        consent=ConsentManager(context.config, yes=True, prompt=prompt),
    )
    assert result.meta["code"] == "blocked"
    assert not prompt.requests
    with pytest.raises(PolicyViolationError):
        WorkspaceJail(Path(context.workspace.anchor))
    system = Path(os.environ["SystemRoot"]) if os.name == "nt" else Path("/etc")
    assert is_system_path(system)
    jail = WorkspaceJail(system)
    with pytest.raises(PolicyViolationError, match="system directories"):
        jail.resolve("forge-test-file", for_write=True)


@pytest.mark.parametrize(
    "command",
    [
        ["rm", "-rf", "/"],
        ["rm", "--recursive", "--force", "/*"],
        ["sudo", "/bin/rm", "-r", "-f", "/"],
        ["sudo", "-u", "root", "rm", "-rf", "/"],
        ["busybox", "rm", "-rf", "/"],
        ["env", "-S", "rm -rf /"],
        ["bash", "-lc", "rm -rf /"],
        ["bash", "-c", "echo test && rm -rf /"],
        ["del", "/f", "/s", "/q", "C:\\"],
        "del /f /s /q C:\\",
        ["cmd.exe", "/C", "del /f /s /q C:\\"],
        ["powershell.exe", "-Command", "Remove-Item -Recurse -Force C:\\"],
        ["mkfs.ext4", "/dev/sda"],
        ["dd", "if=input", "of=/dev/sda"],
        ["reg.exe", "delete", r"HKLM\Software"],
        ["powershell", "-Command", r"Set-ItemProperty HKLM:\Software key value"],
        ["format.com", "C:"],
        ["Shutdown.exe", "/s"],
        ":(){:|:&};:",
    ],
)
def test_denylisted_commands_are_blocked(command: str | list[str]) -> None:
    with pytest.raises(PolicyViolationError):
        enforce_command_denylist(command)


def test_encoded_powershell_denylist() -> None:
    payload = base64.b64encode("shutdown /s".encode("utf-16-le")).decode("ascii")
    with pytest.raises(PolicyViolationError):
        enforce_command_denylist(["powershell", "-EncodedCommand", payload])


def test_denylist_does_not_block_inert_command_arguments() -> None:
    enforce_command_denylist(["env", "echo", "shutdown"])
    enforce_command_denylist(["env", "echo", "sudo"])
    enforce_command_denylist(["echo", "Please run sudo yourself"])


@pytest.mark.parametrize("command", [
    ["sudo", "apt", "update"],
    ["sudo", "--version"],
    ["/usr/bin/sudoedit", "settings"],
    ["env", "sudo", "flatpak", "update"],
    ["bash", "-c", "echo update && sudo apt update"],
    ["sh", "-c", "/usr/bin/pkexec apt update"],
    ["doas", "apt", "update"],
    ["su", "-c", "id"],
    ["runas.exe", "/user:Administrator", "cmd.exe"],
    ["powershell.exe", "-Command", "Start-Process -FilePath cmd.exe -Verb RunAs"],
    ["powershell", "-Command", "Start-Process cmd.exe -Verb:RunAs"],
    ["powershell", "-Command", "saps cmd.exe -Verb RunAs"],
    ["powershell", "-EncodedCommand", base64.b64encode(
        "Start-Process cmd.exe -Verb RunAs".encode("utf-16-le")
    ).decode("ascii")],
])
def test_administrator_elevation_is_user_only(command: list[str]) -> None:
    with pytest.raises(PolicyViolationError, match="Administrator privileges are user-only"):
        enforce_command_denylist(command)


def test_sudo_blocked_before_execution_even_with_general_consent(context: ToolContext) -> None:
    prompt = RecordingPrompt(True)
    result = build_registry().dispatch(
        "execute_command", {"command": ["sudo", "flatpak", "update"]}, context,
        consent=ConsentManager(context.config, yes=True, prompt=prompt),
    )
    assert not result.ok and result.meta["code"] == "blocked"
    assert "Administrator privileges are user-only" in result.error
    assert not prompt.requests


def test_registry_blocks_denylist_before_consent(context: ToolContext) -> None:
    prompt = RecordingPrompt()
    registry = build_registry()
    result = registry.dispatch(
        "execute_command", {"command": ["rm", "-rf", "/"]}, context,
        consent=ConsentManager(context.config, yes=True, prompt=prompt),
    )
    assert not result.ok
    assert result.meta["code"] == "blocked"
    assert not prompt.requests
