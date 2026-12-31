"""Approved command execution with a confined working directory."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import locale
import os
from pathlib import Path, PureWindowsPath
import re
import shlex
import signal
import subprocess
import time
from urllib.parse import urlsplit
from urllib.request import url2pathname

from forge.runtime import external_popen, external_run
from forge.errors import PolicyViolationError, ToolValidationError
from forge.shield.classifier import (
    Risk, decode_shell_payload, enforce_command_denylist, is_encoded_shell_flag,
    is_shell_command_flag,
)
from forge.shield.process import unprivileged_argv
from forge.storage import JsonObject, JsonValue
from forge.tools.schema import object_schema
from forge.tools.types import PathRule, ToolContext, ToolResult, ToolSpec


_SHELL_PROGRAMS = {"sh", "bash", "dash", "zsh", "fish", "cmd", "powershell", "pwsh"}
_SCRIPT_FLAGS = {"-c", "-e", "--eval", "--execute"}
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_CONTROL = {";", "&&", "||", "|", "&", "(", ")", "<", ">", ">>"}


def _split_windows(command: str) -> list[str]:
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    split = shell32.CommandLineToArgvW
    split.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    split.restype = ctypes.POINTER(wintypes.LPWSTR)
    free = kernel32.LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    count = ctypes.c_int()
    pointer = split(command, ctypes.byref(count))
    if not pointer:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return [pointer[index] for index in range(count.value)]
    finally:
        free(ctypes.cast(pointer, ctypes.c_void_p))


def _command_argv(command: JsonValue) -> list[str]:
    if isinstance(command, str):
        enforce_command_denylist(command)
        try:
            argv = _split_windows(command.strip()) if os.name == "nt" else shlex.split(command)
        except ValueError as exc:
            raise ToolValidationError(f"Cannot parse command: {exc}") from exc
    elif isinstance(command, list) and all(isinstance(item, str) for item in command):
        argv = list(command)
    else:
        raise ToolValidationError("command must be a string or an array of strings")
    if not argv or not argv[0].strip() or any("\x00" in arg for arg in argv):
        raise ToolValidationError("Command requires a non-empty executable and no NUL characters")
    enforce_command_denylist(argv)
    return argv


def _program_name(value: str) -> str:
    name = value.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith((".exe", ".com", ".cmd", ".bat")) else name


def _check_path_operand(context: ToolContext, cwd: Path, value: str) -> None:
    if not value:
        return
    if value.startswith("-"):
        if "=" not in value:
            return
        value = value.split("=", 1)[1]
    elif "=" in value and not value.startswith(("/", "\\")):
        name, suffix = value.split("=", 1)
        if name.isidentifier():
            value = suffix
    if not value:
        return
    if _URL.match(value):
        url = urlsplit(value)
        if url.scheme.lower() != "file":
            return
        if url.netloc not in ("", "localhost"):
            raise PolicyViolationError("Remote file URLs are outside the workspace")
        value = url2pathname(url.path)

    if os.name == "nt" and re.fullmatch(r"/[A-Za-z][A-Za-z0-9_-]*", value):
        # Native Windows programs use slash-prefixed switches.
        return
    windows_path = PureWindowsPath(value)
    native = Path(value)
    candidate = cwd / native
    try:
        existing_entry = candidate.exists() or candidate.is_symlink()
    except OSError:
        existing_entry = False
    path_like = (
        native.is_absolute()
        or bool(windows_path.drive)
        or "/" in value
        or "\\" in value
        or value in {".", ".."}
        or existing_entry
    )
    if path_like:
        if os.name != "nt" and "\\" in value and existing_entry:
            # POSIX subprocesses can also address a literal backslash in a filename.
            actual = candidate.resolve(strict=False)
            if not actual.is_relative_to(context.workspace):
                raise PolicyViolationError(f"Command operand escapes the workspace: {value}")
        if windows_path.drive or (os.name == "nt" and windows_path.root) or native.is_absolute():
            # Preserve drive-relative and foreign path syntax for the jail to check.
            context.jail.resolve(value, for_write=True)
        else:
            normalized = value.replace("\\", "/") if os.name != "nt" else value
            context.jail.resolve(cwd / Path(normalized), for_write=True)


def _check_shell_payload(context: ToolContext, cwd: Path, payload: str, depth: int) -> None:
    if depth > 8:
        raise ToolValidationError("Shell command nesting is too deep to inspect")
    lexer = shlex.shlex(payload, posix=os.name != "nt", punctuation_chars=";&|()<>")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError as exc:
        raise ToolValidationError(f"Cannot inspect shell command: {exc}") from exc

    segment: list[str] = []
    for token in [*tokens, ";"]:
        if token in _CONTROL - {"<", ">", ">>"}:
            if segment:
                _check_command_paths(context, cwd, segment, depth=depth + 1)
                segment = []
        elif token not in {"<", ">", ">>"}:
            segment.append(token.strip("\"'"))


def _check_command_paths(
    context: ToolContext, cwd: Path, argv: Sequence[str], *, depth: int = 0
) -> None:
    if not argv:
        return
    executable = Path(argv[0])
    if not executable.is_absolute() and ("/" in argv[0] or "\\" in argv[0]):
        _check_path_operand(context, cwd, argv[0])
    program = _program_name(argv[0])
    interpreter = (
        program in _SHELL_PROGRAMS
        or program.startswith("python")
        or program in {"node", "ruby", "perl"}
    )
    operands = list(argv[1:])
    index = 0
    while index < len(operands):
        value = operands[index]
        if program == "env" and value in {"-S", "--split-string"} and index + 1 < len(operands):
            _check_shell_payload(context, cwd, operands[index + 1], depth)
            index += 2
            continue
        if program == "env" and value.startswith("--split-string="):
            _check_shell_payload(context, cwd, value.split("=", 1)[1], depth)
            index += 1
            continue
        if is_shell_command_flag(program, value) and index + 1 < len(operands):
            payload = operands[index + 1]
            if program in {"cmd", "powershell", "pwsh"}:
                payload = " ".join(operands[index + 1 :])
            payload = decode_shell_payload(program, value, payload)
            _check_shell_payload(context, cwd, payload, depth)
            if program in {"cmd", "powershell", "pwsh"}:
                break
            index += 2
            continue
        if interpreter and value.lower() in _SCRIPT_FLAGS and index + 1 < len(operands):
            index += 2
            continue
        _check_path_operand(context, cwd, value)
        index += 1


def _timeout(context: ToolContext, args: JsonObject) -> float:
    value = args.get("timeout", context.config.step_timeout)
    if type(value) not in (int, float) or value <= 0:
        raise ToolValidationError("Command timeout must be a positive number")
    if value > context.config.step_timeout:
        raise ToolValidationError(
            f"Timeout exceeds FORGE_STEP_TIMEOUT ({context.config.step_timeout}s)"
        )
    return float(value)


def prepare_command(context: ToolContext, args: JsonObject) -> JsonObject:
    argv = _command_argv(args["command"])
    cwd = context.jail.resolve(str(args["cwd"]), for_write=True)
    if not cwd.is_dir():
        raise ToolValidationError(f"Command working directory does not exist: {cwd}")
    _check_command_paths(context, cwd, argv)
    return {**args, "command": argv, "cwd": str(cwd), "timeout": _timeout(context, args)}


def command_preview(context: ToolContext, args: JsonObject) -> str:
    argv = _command_argv(args["command"])
    display = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
    preview = f"Working directory: {args['cwd']}\nCommand: {display}"
    program = _program_name(argv[0])
    for index, flag in enumerate(argv[1:-1], start=1):
        if is_encoded_shell_flag(program, flag):
            preview += f"\nDecoded command: {decode_shell_payload(program, flag, argv[index + 1])}"
            break
    return preview


def _decode(output: bytes | None) -> str:
    if output is None:
        return ""
    try:
        return output.decode("utf-8")
    except UnicodeDecodeError:
        return output.decode(locale.getpreferredencoding(False), errors="replace")


def _kill_process_tree(process: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", "C:\\Windows")) / "System32" / "taskkill.exe"
        try:
            external_run(
                [str(taskkill), "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=3, check=False, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        if process.poll() is None:
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            if process.poll() is None:
                process.kill()


def _communicate(
    process: subprocess.Popen[bytes],
    timeout: float,
    check_control: Callable[[], object] | None,
) -> tuple[bytes, bytes]:
    if check_control is None:
        return process.communicate(timeout=timeout)
    deadline = time.monotonic() + timeout
    while True:
        check_control()
        remaining = max(0.001, deadline - time.monotonic())
        try:
            return process.communicate(timeout=min(0.12, remaining))
        except subprocess.TimeoutExpired:
            if time.monotonic() >= deadline:
                raise


def execute_command(context: ToolContext, args: JsonObject) -> ToolResult:
    # Recheck immediately before spawning, after the human approval prompt.
    prepared = prepare_command(context, args)
    argv = _command_argv(prepared["command"])
    cwd = Path(str(prepared["cwd"]))
    timeout = float(prepared["timeout"])
    if context.remaining_wall_seconds is not None:
        timeout = min(timeout, context.remaining_wall_seconds())
        if timeout <= 0:
            return ToolResult.failure("Wall time expired before command spawn", meta={"code": "timeout"})

    process = external_popen(
        unprivileged_argv(argv),
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        start_new_session=os.name != "nt",
        creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if os.name == "nt" else 0,
    )
    timed_out = False
    try:
        stdout, stderr = _communicate(process, timeout, context.check_control)
    except subprocess.TimeoutExpired as initial:
        timed_out = True
        _kill_process_tree(process)
        try:
            stdout, stderr = process.communicate(timeout=3)
        except subprocess.TimeoutExpired as final:
            stdout = final.output if final.output is not None else initial.output
            stderr = final.stderr if final.stderr is not None else initial.stderr
            if process.poll() is None:
                process.kill()
            process.wait(timeout=3)
    except BaseException:
        _kill_process_tree(process)
        process.wait(timeout=3)
        raise

    data: JsonObject = {
        "command": argv,
        "cwd": str(cwd),
        "stdout": _decode(stdout),
        "stderr": _decode(stderr),
        "exit_code": process.returncode,
        "timed_out": timed_out,
    }
    if timed_out:
        return ToolResult.failure(f"Command timed out after {timeout:g}s", data=data, meta={"code": "timeout"})
    if process.returncode != 0:
        return ToolResult.failure(
            f"Command exited with code {process.returncode}", data=data, meta={"code": "nonzero_exit"}
        )
    return ToolResult.success(data)


COMMAND_SCHEMA = object_schema(
    {
        "command": {
            "oneOf": [
                {"type": "string", "minLength": 1},
                {"type": "array", "items": {"type": "string"}, "minItems": 1},
            ]
        },
        "cwd": {"type": "string", "minLength": 1, "default": "."},
        "timeout": {"type": "number", "exclusiveMinimum": 0},
    },
    required=("command",),
)

TOOLS = (
    ToolSpec(
        "execute_command", "Run an approved executable with captured output and a timeout.",
        COMMAND_SCHEMA, Risk.HIGH, execute_command,
        paths=(PathRule("cwd", for_write=True),),
        prepare=prepare_command, preview=command_preview,
    ),
)
