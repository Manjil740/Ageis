"""Risk tiers and the hard command denylist."""

from __future__ import annotations

from collections.abc import Sequence
import base64
import binascii
from enum import StrEnum
import re
import shlex

from forge.errors import PolicyViolationError, ToolValidationError


class Risk(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


_ORDER = {Risk.LOW: 0, Risk.MEDIUM: 1, Risk.HIGH: 2}


def classify(
    declared: Risk,
    requested: Risk | None = None,
    *,
    network: bool = False,
    outside_workspace: bool = False,
) -> Risk:
    if network or outside_workspace:
        return Risk.HIGH
    if requested is not None and _ORDER[requested] > _ORDER[declared]:
        return requested
    return declared


_BLOCKED_PROGRAMS = {
    "mkfs", "mkswap", "format", "diskpart", "reg", "regedit", "regedt32",
    "shutdown", "halt", "poweroff", "reboot", "restart-computer", "stop-computer",
    "clear-disk", "initialize-disk", "format-volume",
}
_USER_ONLY_PRIVILEGE_PROGRAMS = {
    "sudo", "sudoedit", "su", "doas", "pkexec", "gksu", "gksudo",
    "kdesu", "kdesudo", "runas", "gsudo",
}
_PRIVILEGE_MESSAGE = (
    "Administrator privileges are user-only. Explain why elevation is required, "
    "show the exact action and ask the user to authorize and perform it through "
    "trusted operating-system authentication."
)
_DELETE_PROGRAMS = {"rm", "del", "erase", "rd", "rmdir", "remove-item", "ri"}
_WRAPPERS = {
    "env", "command", "exec", "nohup", "time", "start", "busybox", "toybox", "xargs",
}
_POSIX_SHELLS = {"sh", "bash", "dash", "zsh", "fish"}
_SHELLS = {*_POSIX_SHELLS, "cmd", "powershell", "pwsh"}
_REGISTRY_PROGRAMS = {
    "set-itemproperty", "new-itemproperty", "remove-itemproperty",
    "get-itemproperty", "new-item", "set-item", "remove-item", "get-item",
}
_WRAPPER_VALUE_FLAGS = {
    "env": {"-u", "-C", "--unset", "--chdir"},
    "time": {"-f", "-o", "--format", "--output"},
    "xargs": {"-a", "-d", "-I", "-L", "-n", "-P", "-s", "--arg-file", "--delimiter",
              "--replace", "--max-lines", "--max-args", "--max-procs", "--max-chars"},
}
_SEPARATORS = {";", "&&", "||", "|", "&", "(", ")"}
_REGISTRY_PATH = re.compile(r"^(?:hklm|hkcu|hkcr|hku|hkcc|hkey_\w+):?[\\/]", re.I)
_DRIVE_ROOT = re.compile(r"^[a-z]:[\\/]*\*?$", re.I)
_FORK_BOMB = ":(){:|:&};:"


def _unquote(value: str) -> str:
    return value.strip().strip("\"'")


def _program(value: str) -> str:
    name = _unquote(value).replace("\\", "/").rsplit("/", 1)[-1].lower()
    for suffix in (".exe", ".com", ".bat", ".cmd"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _root_operand(value: str) -> bool:
    operand = _unquote(value)
    return bool(
        re.fullmatch(r"[/\\]+\*?", operand)
        or _DRIVE_ROOT.fullmatch(operand)
    )


def is_encoded_shell_flag(program: str, flag: str) -> bool:
    return program in {"powershell", "pwsh"} and flag.lower() in {
        "-e", "-ec", "-enc", "-encodedcommand",
    }


def is_shell_command_flag(program: str, flag: str) -> bool:
    flag = flag.lower()
    if program in _POSIX_SHELLS:
        return flag == "--command" or bool(re.fullmatch(r"-[a-z]*c[a-z]*", flag))
    if program == "cmd":
        return flag in {"/c", "/k"}
    if program in {"powershell", "pwsh"}:
        return flag in {"-c", "-command", "-commandwithargs"} or is_encoded_shell_flag(program, flag)
    return False


def decode_shell_payload(program: str, flag: str, payload: str) -> str:
    if not is_encoded_shell_flag(program, flag):
        return payload
    try:
        return base64.b64decode(payload, validate=True).decode("utf-16-le")
    except (binascii.Error, ValueError, UnicodeError) as exc:
        raise ToolValidationError("PowerShell encoded command is not valid UTF-16LE base64") from exc


def _inspect_program(program: str, operands: Sequence[str]) -> None:
    if program in _USER_ONLY_PRIVILEGE_PROGRAMS:
        raise PolicyViolationError(_PRIVILEGE_MESSAGE)
    if program in {"start-process", "start", "saps"}:
        arguments = [_unquote(arg).lower() for arg in operands]
        if any(
            arg in {"-verb:runas", "-verb=runas"}
            or arg == "-verb" and index + 1 < len(arguments) and arguments[index + 1] == "runas"
            for index, arg in enumerate(arguments)
        ):
            raise PolicyViolationError(_PRIVILEGE_MESSAGE)
    if program in _BLOCKED_PROGRAMS or program.startswith("mkfs."):
        raise PolicyViolationError(f"Command is denylisted: {program}")
    if program in _DELETE_PROGRAMS and any(_root_operand(arg) for arg in operands):
        raise PolicyViolationError("Deleting a filesystem root is forbidden")
    if program == "dd":
        for operand in operands:
            value = _unquote(operand).lower()
            if value.startswith(("of=/dev/", "of=\\\\.\\physicaldrive", "of=\\\\.\\harddisk")):
                raise PolicyViolationError("Writing directly to a device is forbidden")
    if program in _REGISTRY_PROGRAMS and any(
        _REGISTRY_PATH.match(_unquote(arg)) for arg in operands
    ):
        raise PolicyViolationError("Windows registry commands are forbidden")


def _inspect_tokens(tokens: Sequence[str], depth: int = 0) -> None:
    if depth > 8:
        raise PolicyViolationError("Command nesting exceeds the shield inspection limit")
    if not tokens:
        return
    segment: list[str] = []
    for token in [*tokens, ";"]:
        if token not in _SEPARATORS:
            segment.append(token)
            continue
        if segment:
            _inspect_segment(segment, depth)
            segment = []


def _inspect_segment(tokens: Sequence[str], depth: int) -> None:
    if depth > 8:
        raise PolicyViolationError("Command nesting exceeds the shield inspection limit")
    program = _program(tokens[0])
    operands = tokens[1:]
    _inspect_program(program, operands)
    if program in _WRAPPERS:
        _inspect_wrapper(program, operands, depth)
    elif program in _SHELLS:
        for index, token in enumerate(operands):
            if is_shell_command_flag(program, token):
                payload = " ".join(_unquote(item) for item in operands[index + 1 :])
                if is_encoded_shell_flag(program, token):
                    payload = decode_shell_payload(program, token, payload)
                _inspect_text(payload, depth + 1)
                break


def _inspect_wrapper(program: str, operands: Sequence[str], depth: int) -> None:
    index = 0
    while index < len(operands):
        token = operands[index]
        if token == "--":
            index += 1
            break
        if program == "env" and token in {"-S", "--split-string"} and index + 1 < len(operands):
            _inspect_text(_unquote(operands[index + 1]), depth + 1)
            return
        if program == "env" and token.startswith("--split-string="):
            _inspect_text(_unquote(token.split("=", 1)[1]), depth + 1)
            return
        if token in _WRAPPER_VALUE_FLAGS.get(program, set()):
            index += 2
            continue
        if token.startswith("-") or (program == "env" and "=" in token):
            index += 1
            continue
        if program == "start" and (not _unquote(token) or re.fullmatch(r"/[A-Za-z]+", token)):
            index += 1
            continue
        break
    if index < len(operands):
        _inspect_segment(operands[index:], depth + 1)


def _inspect_text(text: str, depth: int = 0) -> None:
    if depth > 8:
        raise PolicyViolationError("Command nesting exceeds the shield inspection limit")
    lexer = shlex.shlex(text, posix=False, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = text.split()
    _inspect_tokens(tokens, depth)


def enforce_command_denylist(command: str | Sequence[str]) -> None:
    """Block direct and plainly wrapped dangerous commands before approval."""
    text = command if isinstance(command, str) else " ".join(command)
    if _FORK_BOMB in re.sub(r"\s+", "", text):
        raise PolicyViolationError("Fork bombs are forbidden")
    if isinstance(command, str):
        _inspect_text(command)
    else:
        _inspect_tokens(command)
