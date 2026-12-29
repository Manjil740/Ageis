from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

import pytest

from forge.config import Config
from forge.errors import ToolValidationError
from forge.shield.classifier import Risk
from forge.shield.consent import ConsentManager, ConsentRequest
from forge.storage import JsonObject
from forge.tools.registry import ToolRegistry, build_registry
from forge.tools.schema import object_schema
from forge.tools.types import ToolContext, ToolResult, ToolSpec
from tests.test_shield import RecordingPrompt


@pytest.fixture
def context(tmp_path: Path) -> ToolContext:
    workspace = tmp_path / "workspace with spaces"
    workspace.mkdir()
    return ToolContext(workspace, Config(data_dir=tmp_path / "data", step_timeout=15), "plan_tools")


@pytest.fixture
def registry() -> ToolRegistry:
    return build_registry()


@pytest.fixture
def prompt() -> RecordingPrompt:
    return RecordingPrompt()


@pytest.fixture
def consent(context: ToolContext, prompt: RecordingPrompt) -> ConsentManager:
    return ConsentManager(context.config, yes=True, prompt=prompt)


def test_catalog_is_single_source_of_truth(registry: ToolRegistry) -> None:
    expected = {
        "status", "system_info", "list_directory", "read_file", "write_file",
        "append_file", "patch_file", "delete_path", "make_dir", "execute_command",
        "python_syntax_check", "run_tests",
        "memory_store", "memory_search",
        "web_fetch",
        "plan_create", "plan_run", "plan_status", "plan_list", "plan_pause", "plan_resume", "plan_abort",
    }
    assert set(registry.names) == expected
    catalog = registry.catalog()
    assert json.loads(registry.render_catalog()) == catalog
    for entry in catalog:
        spec = registry.get(str(entry["name"]))
        assert entry["args_schema"] == spec.schema
        assert entry["risk"] == spec.risk.value
        assert entry["description"] == spec.description
    catalog[0]["args_schema"] = {}
    assert registry.catalog()[0]["args_schema"] != {}
    with pytest.raises(ToolValidationError, match="already registered"):
        registry.register(registry.get("status"))


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("unknown", {}),
        ("write_file", {"path": "a"}),
        ("write_file", {"path": "a", "content": 3}),
        ("list_directory", {"unexpected": True}),
        ("patch_file", {"path": "a", "find": "", "replace": "b"}),
        ("patch_file", {"path": "a", "find": "a", "replace": "b", "count": True}),
        ("execute_command", {"command": []}),
        ("execute_command", {"command": ["python", 3]}),
        ("execute_command", {"command": "python", "timeout": 0}),
        ("run_tests", {"runner": "nose"}),
    ],
)
def test_invalid_arguments_never_prompt(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager,
    prompt: RecordingPrompt, name: str, arguments: JsonObject,
) -> None:
    result = registry.dispatch(name, arguments, context, consent=consent)
    assert not result.ok
    assert result.meta["code"] == "invalid_arguments"
    assert set(result.to_dict()) == {"ok", "data", "error", "meta"}
    assert not prompt.requests
    assert not list(context.workspace.iterdir())


def test_defaults_are_applied_without_mutating_input(registry: ToolRegistry) -> None:
    arguments: JsonObject = {"path": "a", "content": "b"}
    validated = registry.validate_args("write_file", arguments)
    assert validated == {**arguments, "encoding": "utf-8", "parents": True}
    assert arguments == {"path": "a", "content": "b"}
    tests_args = registry.validate_args("run_tests", {})
    assert tests_args == {"runner": "pytest", "cwd": ".", "args": []}
    assert isinstance(tests_args["args"], list)
    tests_args["args"].append("-q")
    assert registry.validate_args("run_tests", {})["args"] == []


def test_status_and_system_info(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager, prompt: RecordingPrompt
) -> None:
    status = registry.dispatch("status", {}, context, consent=consent)
    assert status.ok and isinstance(status.data, dict)
    assert status.data["workspace"] == str(context.workspace)
    assert status.data["plan_id"] == "plan_tools"
    system = registry.dispatch("system_info", {}, context, consent=consent)
    assert system.ok and isinstance(system.data, dict)
    assert system.data["python_executable"] == sys.executable
    assert not prompt.requests


def test_text_operations_preserve_content_and_line_endings(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager
) -> None:
    path = "src/example.txt"
    content = "old नमस्ते\r\nold\r\n"
    result = registry.dispatch("write_file", {"path": path, "content": content}, context, consent=consent)
    assert result.ok, result.error
    assert (context.workspace / path).read_bytes() == content.encode("utf-8")

    result = registry.dispatch("read_file", {"path": path}, context, consent=consent)
    assert result.ok and isinstance(result.data, dict)
    assert result.data["content"] == content

    mismatch = registry.dispatch(
        "patch_file", {"path": path, "find": "old", "replace": "new"}, context, consent=consent
    )
    assert not mismatch.ok
    assert "expected 1 occurrences, found 2" in str(mismatch.error)
    assert (context.workspace / path).read_bytes() == content.encode("utf-8")

    patched = registry.dispatch(
        "patch_file", {"path": path, "find": "old", "replace": "new", "count": 2},
        context, consent=consent,
    )
    assert patched.ok and isinstance(patched.data, dict)
    assert patched.data["replacements"] == 2
    appended = registry.dispatch(
        "append_file", {"path": path, "content": "done\n"}, context, consent=consent
    )
    assert appended.ok
    assert (context.workspace / path).read_bytes() == (content.replace("old", "new") + "done\n").encode()
    assert not list((context.workspace / "src").glob("*.tmp"))


def test_make_dir_list_directory_and_append_missing(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager
) -> None:
    assert registry.dispatch("make_dir", {"path": "nested/dir"}, context, consent=consent).ok
    assert registry.dispatch(
        "append_file", {"path": "created.txt", "content": "hello"}, context, consent=consent
    ).ok
    result = registry.dispatch("list_directory", {}, context, consent=consent)
    assert result.ok and isinstance(result.data, dict)
    entries = result.data["entries"]
    assert isinstance(entries, list)
    assert [(entry["name"], entry["kind"]) for entry in entries] == [
        ("created.txt", "file"), ("nested", "directory")
    ]


def test_write_can_disable_missing_parent_creation(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager
) -> None:
    result = registry.dispatch(
        "write_file", {"path": "missing/a", "content": "a", "parents": False},
        context, consent=consent,
    )
    assert not result.ok
    assert not (context.workspace / "missing").exists()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Named pipes differ on Windows")
def test_read_file_rejects_fifo(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager
) -> None:
    os.mkfifo(context.workspace / "pipe")
    result = registry.dispatch("read_file", {"path": "pipe"}, context, consent=consent)
    assert not result.ok and "regular file" in str(result.error)


def test_write_permission_denial_preserves_existing_file(
    registry: ToolRegistry, context: ToolContext
) -> None:
    target = context.workspace / "file.txt"
    target.write_text("old", encoding="utf-8")
    prompt = RecordingPrompt(False)
    result = registry.dispatch(
        "write_file", {"path": "file.txt", "content": "new"}, context,
        consent=ConsentManager(context.config, prompt=prompt),
    )
    assert not result.ok and result.meta["code"] == "consent_denied"
    assert target.read_text(encoding="utf-8") == "old"
    assert "-old" in prompt.requests[0].preview
    assert "+new" in prompt.requests[0].preview
    assert prompt.requests[0].arguments["path"] == str(target)


def test_delete_directory_requires_explicit_recursion(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager, prompt: RecordingPrompt
) -> None:
    directory = context.workspace / "dir"
    directory.mkdir()
    (directory / "a").write_text("a", encoding="utf-8")
    result = registry.dispatch("delete_path", {"path": "dir"}, context, consent=consent)
    assert not result.ok
    assert directory.exists()
    result = registry.dispatch(
        "delete_path", {"path": "dir", "recursive": True}, context, consent=consent
    )
    assert result.ok
    assert not directory.exists()
    assert len(prompt.requests) == 2
    assert all(request.risk is Risk.HIGH for request in prompt.requests)
    missing = registry.dispatch(
        "delete_path", {"path": "dir", "missing_ok": True}, context, consent=consent
    )
    assert missing.ok and isinstance(missing.data, dict)
    assert missing.data["deleted"] is False


def test_declared_risk_cannot_be_downgraded(registry: ToolRegistry, context: ToolContext) -> None:
    target = context.workspace / "keep"
    target.write_text("keep", encoding="utf-8")
    prompt = RecordingPrompt(False)
    result = registry.dispatch(
        "delete_path", {"path": "keep"}, context,
        consent=ConsentManager(context.config, yes=True, prompt=prompt),
        requested_risk="low",
    )
    assert result.meta == {"code": "consent_denied", "risk": "high"}
    assert target.is_file()
    assert prompt.requests[0].risk is Risk.HIGH


def test_network_metadata_forces_high_risk(registry: ToolRegistry, context: ToolContext) -> None:
    calls = 0

    def handler(ctx: ToolContext, args: JsonObject) -> ToolResult:
        nonlocal calls
        calls += 1
        return ToolResult.success()

    registry.register(
        ToolSpec("network_test", "A fake network operation.", object_schema(), Risk.LOW, handler, network=True)
    )
    prompt = RecordingPrompt(False)
    result = registry.dispatch(
        "network_test", {}, context, consent=ConsentManager(context.config, yes=True, prompt=prompt)
    )
    assert result.meta["code"] == "consent_denied"
    assert prompt.requests[0].risk is Risk.HIGH
    assert calls == 0
    assert next(entry for entry in registry.catalog() if entry["name"] == "network_test")["risk"] == "high"


def test_prompt_cannot_mutate_prepared_arguments(registry: ToolRegistry, context: ToolContext) -> None:
    def prompt(request: ConsentRequest) -> bool:
        request.arguments["content"] = "changed"
        return True

    result = registry.dispatch(
        "write_file", {"path": "a", "content": "original"}, context,
        consent=ConsentManager(context.config, prompt=prompt),
    )
    assert result.ok
    assert (context.workspace / "a").read_text(encoding="utf-8") == "original"


def test_command_captures_output_and_working_directory(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager, prompt: RecordingPrompt
) -> None:
    command = [sys.executable, "-c", "import os,sys; print(os.getcwd()); print('error text',file=sys.stderr)"]
    result = registry.dispatch("execute_command", {"command": command, "timeout": 5}, context, consent=consent)
    assert result.ok and isinstance(result.data, dict), result.error
    assert result.data["stdout"].strip() == str(context.workspace)
    assert result.data["stderr"].strip() == "error text"
    assert result.data["exit_code"] == 0
    assert result.data["timed_out"] is False
    assert prompt.requests[0].arguments["command"] == command
    assert "Command:" in prompt.requests[0].preview


def test_command_string_with_quoted_arguments(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager
) -> None:
    argv = [sys.executable, "-c", "print('hello world')"]
    command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
    result = registry.dispatch("execute_command", {"command": command}, context, consent=consent)
    assert result.ok and isinstance(result.data, dict), result.error
    assert result.data["stdout"].strip() == "hello world"


def test_command_nonzero_exit(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager
) -> None:
    argv = [sys.executable, "-c", "import sys; print('failed', file=sys.stderr); sys.exit(7)"]
    result = registry.dispatch("execute_command", {"command": argv}, context, consent=consent)
    assert not result.ok and isinstance(result.data, dict)
    assert result.data["exit_code"] == 7
    assert "failed" in result.data["stderr"]
    assert result.meta["code"] == "nonzero_exit"


def test_command_timeout_captures_partial_output(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager
) -> None:
    argv = [sys.executable, "-c", "import time; print('starting', flush=True); time.sleep(20)"]
    started = time.monotonic()
    result = registry.dispatch(
        "execute_command", {"command": argv, "timeout": 0.5}, context, consent=consent
    )
    assert time.monotonic() - started < 8
    assert not result.ok and isinstance(result.data, dict)
    assert result.data["timed_out"] is True
    assert "starting" in result.data["stdout"]
    assert result.meta["code"] == "timeout"


def test_command_timeout_stops_child_process(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager
) -> None:
    child = "import time; from pathlib import Path; time.sleep(1.2); Path('late-marker').touch()"
    parent = (
        "import subprocess,sys,time; "
        f"subprocess.Popen([sys.executable,'-c',{child!r}]); "
        "print('spawned',flush=True); time.sleep(20)"
    )
    result = registry.dispatch(
        "execute_command", {"command": [sys.executable, "-c", parent], "timeout": 0.5},
        context, consent=consent,
    )
    assert result.meta["code"] == "timeout"
    assert isinstance(result.data, dict) and "spawned" in result.data["stdout"]
    time.sleep(1.0)
    assert not (context.workspace / "late-marker").exists()


def test_command_timeout_cannot_exceed_configured_budget(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager, prompt: RecordingPrompt
) -> None:
    result = registry.dispatch(
        "execute_command", {"command": [sys.executable, "-V"], "timeout": 16},
        context, consent=consent,
    )
    assert result.meta["code"] == "invalid_arguments"
    assert not prompt.requests


def test_command_workspace_paths_checked_before_prompt(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager,
    prompt: RecordingPrompt, tmp_path: Path,
) -> None:
    for arguments in (
        {"command": [sys.executable, "-V"], "cwd": str(tmp_path)},
        {"command": [sys.executable, str(tmp_path / "outside.py")]},
        {"command": [sys.executable, "../outside.py"]},
        {"command": ["bash", "-lc", "cat ../outside.txt"]},
        {"command": ["env", "-S", "cat ../outside.txt"]},
        {"command": ["curl", (tmp_path / "outside.txt").as_uri()]},
    ):
        result = registry.dispatch("execute_command", arguments, context, consent=consent)
        assert result.meta["code"] == "blocked", result
    assert not prompt.requests


def test_command_denied_does_not_run(registry: ToolRegistry, context: ToolContext) -> None:
    command = [sys.executable, "-c", "from pathlib import Path; Path('marker').touch()"]
    prompt = RecordingPrompt(False)
    result = registry.dispatch(
        "execute_command", {"command": command}, context,
        consent=ConsentManager(context.config, yes=True, prompt=prompt),
    )
    assert not result.ok and result.meta["code"] == "consent_denied"
    assert not (context.workspace / "marker").exists()


def test_python_syntax_check_never_executes_code(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager, prompt: RecordingPrompt
) -> None:
    (context.workspace / "a.py").write_text(
        "from pathlib import Path\nPath('marker').touch()\n", encoding="utf-8"
    )
    result = registry.dispatch("python_syntax_check", {}, context, consent=consent)
    assert result.ok and isinstance(result.data, dict)
    assert result.data["checked"] == 1
    assert not (context.workspace / "marker").exists()
    assert not (context.workspace / "__pycache__").exists()
    assert not prompt.requests
    (context.workspace / "b.py").write_text("return 1\n", encoding="utf-8")
    failed = registry.dispatch("python_syntax_check", {}, context, consent=consent)
    assert not failed.ok and isinstance(failed.data, dict)
    assert isinstance(failed.data["errors"], list) and len(failed.data["errors"]) == 1


@pytest.mark.parametrize("runner", ["pytest", "unittest"])
def test_run_tests_is_high_risk_and_runs_local_tests(
    registry: ToolRegistry, context: ToolContext, consent: ConsentManager,
    prompt: RecordingPrompt, runner: str,
) -> None:
    (context.workspace / "test_example.py").write_text(
        "import unittest\n\nclass Demo(unittest.TestCase):\n    def test_working(self):\n        self.assertEqual(2 + 2, 4)\n",
        encoding="utf-8",
    )
    result = registry.dispatch("run_tests", {"runner": runner}, context, consent=consent)
    assert result.ok and isinstance(result.data, dict), result
    assert result.data["exit_code"] == 0
    assert prompt.requests[-1].risk is Risk.HIGH
    assert prompt.requests[-1].arguments["command"][:3] == [sys.executable, "-m", runner]
