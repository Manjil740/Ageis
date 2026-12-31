"""Managed runtime paths and subprocess launching for the optional Windows bundle."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from threading import RLock
from uuid import uuid4

from forge.errors import ForgeError
from forge.storage import FileLock, read_json


WINDOWS_RUNTIME_DIR = "forge-runtime"
WINDOWS_RUNTIME_EXE = "Forge.exe"
_LAUNCH_LOCK = RLock()


def windows_frozen() -> bool:
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def frozen_install_root() -> Path:
    executable = Path(sys.executable).resolve()
    if executable.parent.name.casefold() != WINDOWS_RUNTIME_DIR.casefold():
        raise ForgeError("Run the Forge executable from its managed installation folder.")
    return executable.parent.parent


def python_executable() -> str:
    """Return real Python for CLI helpers and generated program tests."""
    if windows_frozen():
        python = frozen_install_root() / ".venv" / "Scripts" / "python.exe"
        if not python.is_file():
            raise ForgeError("The managed Python tools are missing. Repair Forge using install.py.")
        return str(python)
    return sys.executable


def acquire_managed_session(root: Path, command: str) -> tuple[FileLock, Path]:
    """Register a session before it can use an installation being changed."""
    with FileLock(root / ".forge-session-gate.lock", timeout=1):
        manifest_path = root / ".forge-install.json"
        if not manifest_path.is_file() or (root / ".forge-sessions").is_symlink():
            raise ForgeError("The managed installation is no longer available")
        manifest = read_json(manifest_path)
        if not isinstance(manifest, dict):
            raise ForgeError("The managed installation manifest is invalid.")
        if manifest.get("status") != "installed" and command not in {"setup", "doctor"}:
            raise ForgeError("Forge is being installed or repaired. Finish installation before starting it.")
        path = root / ".forge-sessions" / (uuid4().hex + ".lock")
        lock = FileLock(path, timeout=0)
        lock.__enter__()
        return lock, path


def _clean_child_environment(environment: dict[str, str] | None) -> dict[str, str]:
    env = dict(os.environ if environment is None else environment)
    bundle = os.path.normcase(os.path.abspath(str(sys._MEIPASS)))
    paths = []
    for entry in env.get("PATH", "").split(os.pathsep):
        try:
            bundled = os.path.commonpath((bundle, os.path.normcase(os.path.abspath(entry)))) == bundle
        except ValueError:
            bundled = False
        if not bundled:
            paths.append(entry)
    if "PATH" in env:
        env["PATH"] = os.pathsep.join(paths)
    for key in list(env):
        if key.startswith("_PYI_") or key == "_MEIPASS2":
            del env[key]
    return env


def external_popen(*args, **kwargs):
    """Launch a real external process without inheriting bundled Windows DLL paths."""
    if not windows_frozen():
        return subprocess.Popen(*args, **kwargs)
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_directory = kernel.GetDllDirectoryW
    get_directory.argtypes = [wintypes.DWORD, wintypes.LPWSTR]
    get_directory.restype = wintypes.DWORD
    set_directory = kernel.SetDllDirectoryW
    set_directory.argtypes = [wintypes.LPCWSTR]
    set_directory.restype = wintypes.BOOL
    kwargs["env"] = _clean_child_environment(kwargs.get("env"))
    with _LAUNCH_LOCK:
        size = get_directory(0, None)
        previous = ctypes.create_unicode_buffer(max(1, size + 1))
        if size:
            get_directory(len(previous), previous)
        if not set_directory(None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return subprocess.Popen(*args, **kwargs)
        finally:
            set_directory(previous.value or None)


def external_run(*args, **kwargs):
    """Use ordinary subprocess.run semantics and restore DLL paths after spawn."""
    if not windows_frozen():
        return subprocess.run(*args, **kwargs)
    input = kwargs.pop("input", None)
    capture_output = kwargs.pop("capture_output", False)
    timeout = kwargs.pop("timeout", None)
    check = kwargs.pop("check", False)
    if input is not None:
        if kwargs.get("stdin") is not None:
            raise ValueError("stdin and input arguments cannot both be used")
        kwargs["stdin"] = subprocess.PIPE
    if capture_output:
        if kwargs.get("stdout") is not None or kwargs.get("stderr") is not None:
            raise ValueError("capture_output cannot be combined with stdout or stderr")
        kwargs["stdout"] = kwargs["stderr"] = subprocess.PIPE
    with external_popen(*args, **kwargs) as process:
        try:
            stdout, stderr = process.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            process.kill()
            error.output, error.stderr = process.communicate()
            raise
        except BaseException:
            process.kill()
            raise
        result = subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
        if check:
            result.check_returncode()
        return result
