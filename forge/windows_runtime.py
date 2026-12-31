"""Build and manage the optional Windows-only frozen background listener."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from threading import Event

from forge.errors import ConfigError
from forge.runtime import WINDOWS_RUNTIME_DIR, WINDOWS_RUNTIME_EXE
from forge.storage import JsonObject, write_json


def runtime_executable(root: Path) -> Path:
    return root / WINDOWS_RUNTIME_DIR / WINDOWS_RUNTIME_EXE


def runtime_build_command(python: Path, root: Path, staging: Path, extras: Sequence[str]) -> list[str]:
    command = [str(python), "-m", "PyInstaller", "--noconfirm", "--clean", "--noupx",
               "--windowed", "--onedir", "--name", "Forge", "--paths", str(root),
               "--distpath", str(staging / "dist"), "--workpath", str(staging / "work"),
               "--specpath", str(staging), "--collect-submodules", "forge", "--collect-data", "forge",
               "--copy-metadata", "forge",
               "--hidden-import", "PySide6.QtCore", "--hidden-import", "PySide6.QtGui",
               "--hidden-import", "PySide6.QtWidgets"]
    if "voice" in extras:
        # Neural weights remain in the separate managed data directory. These
        # packages supply the inference libraries, VAD and native audio DLLs.
        command.extend(["--hidden-import", "sounddevice"])
        for package in ("_sounddevice_data", "faster_whisper", "ctranslate2", "onnxruntime", "av",
                        "tokenizers", "kokoro_onnx", "espeakng_loader", "phonemizer"):
            command.extend(["--collect-all", package])
    if "automation" in extras:
        command.extend(["--hidden-import", "pyautogui", "--collect-all", "rapidocr_onnxruntime"])
    if "piper" in extras:
        command.extend(["--collect-all", "piper_tts", "--hidden-import", "piper"])
    if "wake" in extras:
        command.extend(["--collect-all", "openwakeword"])
    if "nepali" in extras:
        command.extend(["--collect-all", "sherpa_onnx"])
    command.append(str(root / "forge_launch.py"))
    return command


def _fingerprint(root: Path, extras: Sequence[str]) -> str:
    digest = hashlib.sha256(json.dumps(sorted(set(extras))).encode("utf-8"))
    files = [root / "forge_launch.py", root / "main.py", root / "pyproject.toml"]
    files.extend(path for path in (root / "forge").rglob("*")
                 if path.is_file() and path.suffix in {".py", ".html", ".css", ".js"} and "__pycache__" not in path.parts)
    for path in sorted(files, key=str):
        if path.is_file():
            digest.update(path.relative_to(root).as_posix().encode("utf-8"))
            digest.update(path.read_bytes())
    # Installed dependency versions are encoded in their dist-info directory names.
    site_packages = root / ".venv" / "Lib" / "site-packages"
    for path in sorted(site_packages.glob("*.dist-info"), key=str):
        digest.update(path.name.encode("utf-8"))
    venv_config = root / ".venv" / "pyvenv.cfg"
    if venv_config.is_file():
        digest.update(venv_config.read_bytes())
    return digest.hexdigest()


def _verify_executable(root: Path, extras: Sequence[str], run, progress, cancel: Event) -> None:
    exe = runtime_executable(root)
    if exe.is_symlink() or not exe.is_file() or not (exe.parent / "_internal").is_dir():
        raise ConfigError("The Windows executable listener bundle is incomplete.")
    with exe.open("rb") as handle:
        if handle.read(2) != b"MZ":
            raise ConfigError("The executable listener is not a Windows executable.")
    arguments = [str(exe), "--self-test"]
    for feature in ("voice", "automation", "piper", "wake"):
        if feature in extras:
            arguments.append("--" + feature)
    run(arguments, root, progress, cancel)


def prepare_windows_runtime(root: Path, python: Path, extras: Sequence[str], manifest: JsonObject,
                            progress: Callable[[str], None], cancel: Event, run) -> None:
    """Build in staging, validate the executable, and replace only our own bundle."""
    target = root / WINDOWS_RUNTIME_DIR
    if target.is_symlink() or (target.exists() and manifest.get("owned_windows_runtime") is not True):
        raise ConfigError("The Windows runtime directory already contains unmanaged files.")
    fingerprint = _fingerprint(root, extras)
    if manifest.get("windows_runtime_fingerprint") == fingerprint and target.is_dir():
        try:
            _verify_executable(root, extras, run, progress, cancel)
        except ConfigError:
            if cancel.is_set():
                raise
            progress("Rebuilding the Windows executable listener after its readiness check failed.")
        else:
            progress("Reusing the existing Windows executable listener.")
            return

    progress("Building the optional Windows-only Forge.exe listener. This may take several minutes.")
    with tempfile.TemporaryDirectory(prefix="forge-executable-build-", dir=root) as directory:
        staging = Path(directory)
        run(runtime_build_command(python, root, staging, extras), root, progress, cancel)
        built = staging / "dist" / "Forge"
        if not (built / WINDOWS_RUNTIME_EXE).is_file() or not (built / "_internal").is_dir():
            raise ConfigError("PyInstaller did not produce a complete Windows listener bundle.")
        manifest["owned_windows_runtime"] = True
        manifest.pop("windows_runtime_fingerprint", None)
        write_json(root / ".forge-install.json", manifest)
        previous = staging / "previous"
        if target.exists():
            target.rename(previous)
        try:
            built.rename(target)
            _verify_executable(root, extras, run, progress, cancel)
        except BaseException:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            if previous.exists():
                previous.rename(target)
            raise
        manifest["windows_runtime_fingerprint"] = fingerprint
        write_json(root / ".forge-install.json", manifest)
    progress("Windows Forge.exe listener built and verified.")


def remove_windows_runtime(root: Path, manifest: JsonObject) -> None:
    if manifest.get("owned_windows_runtime") is True:
        target = root / WINDOWS_RUNTIME_DIR
        if target.is_symlink():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        manifest.pop("owned_windows_runtime", None)
        manifest.pop("windows_runtime_fingerprint", None)
