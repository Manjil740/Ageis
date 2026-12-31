"""Managed desktop shortcut entry point with cooperative shutdown."""

from __future__ import annotations

import os
import sys

# Windowed PyInstaller applications have no standard streams by default.
if getattr(sys, "frozen", False):
    if sys.stdin is None:
        sys.stdin = open(os.devnull, "r", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

from importlib.util import find_spec
from pathlib import Path
import signal
import subprocess
import time
from forge.storage import FileLock, read_json
from forge.errors import ForgeError, LockTimeoutError
from forge.diagnostics import note_launcher
from forge.runtime import acquire_managed_session, frozen_install_root, python_executable, windows_frozen


def _frozen_self_test(root: Path) -> int:
    """Exercise the actual Windows package without listening or showing a window."""
    from contextlib import redirect_stdout, redirect_stderr
    from dataclasses import replace
    import traceback
    from forge.config import load_config
    from forge.shield.process import ensure_standard_user

    config = replace(load_config(base_dir=root), conversation_language="en", interface_language="en", voice_stt_language="preferred")
    config.logs_dir.mkdir(parents=True, exist_ok=True)
    with (config.logs_dir / "launcher.log").open("a", encoding="utf-8") as log, redirect_stdout(log), redirect_stderr(log):
        try:
            ensure_standard_user()
            python_executable()
            from forge.ui.background import run_background
            from PySide6.QtWidgets import QApplication, QWidget
            app = QApplication([])
            widget = QWidget()
            widget.close()
            if "--voice" in sys.argv:
                import sounddevice
                import faster_whisper
                import kokoro_onnx
                from forge.voice.local import LocalVoice, resample_audio
                voice = LocalVoice(config, lambda _: None)
                voice._audio_backend()
                if voice.models.whisper_ready() and voice.models.language_ready("en", config.voice_tts_engine):
                    samples, rate = voice.synthesize("Hello from Forge.")
                    if not voice.transcribe(resample_audio(samples, rate, 16000)):
                        raise ForgeError("The frozen voice pipeline did not recognize its synthetic speech sample.")
            if "--automation" in sys.argv:
                import pyautogui
                from rapidocr_onnxruntime import RapidOCR
            if "--piper" in sys.argv:
                try:
                    import piper_tts
                except ImportError:
                    import piper
            if "--wake" in sys.argv:
                import openwakeword
            app.quit()
            print("Windows frozen listener self-test passed.", flush=True)
            return 0
        except Exception:
            traceback.print_exc()
            return 1


def _run_frozen_background(root: Path, startup: bool, silent: bool) -> int:
    from contextlib import redirect_stdout, redirect_stderr
    import traceback
    from forge.config import load_config
    from forge.shield.process import ensure_standard_user

    config = load_config(base_dir=root)
    config.logs_dir.mkdir(parents=True, exist_ok=True)
    with (config.logs_dir / "launcher.log").open("a", encoding="utf-8") as log, redirect_stdout(log), redirect_stderr(log):
        session_lock = None
        session_path = None
        try:
            ensure_standard_user()
            python = python_executable()
            os.chdir(root)
            os.environ["PATH"] = str(Path(python).parent) + os.pathsep + os.environ.get("PATH", "")
            os.environ["FORGE_LOGIN_START"] = "1" if startup else "0"
            os.environ["FORGE_SILENT_START"] = "1" if silent else "0"
            session_lock, session_path = acquire_managed_session(root, "background")
            from forge.ui.background import run_background
            return run_background(root)
        except Exception:
            traceback.print_exc()
            return 1
        finally:
            if session_lock is not None:
                session_lock.__exit__(None, None, None)
            if session_path is not None:
                session_path.unlink(missing_ok=True)


def main() -> int:
    frozen = windows_frozen()
    root = frozen_install_root() if frozen else Path(__file__).resolve().parent
    if "--self-test" in sys.argv[1:]:
        if not frozen:
            print("The executable listener self-test is available only in the Windows Forge.exe build.", file=sys.stderr)
            return 1
        return _frozen_self_test(root)
    startup = "--startup" in sys.argv[1:]
    silent = "--silent" in sys.argv[1:] or startup
    if not frozen and os.name == "nt" and (root / ".forge-install.json").is_file():
        metadata = read_json(root / ".forge-install.json")
        features = metadata.get("features", {}) if isinstance(metadata, dict) else {}
        if isinstance(features, dict) and features.get("windows_executable") is True:
            from forge.windows_runtime import runtime_executable
            exe = runtime_executable(root)
            if not exe.is_file():
                raise ForgeError("Repair the missing Windows executable listener using install.py.")
            subprocess.Popen([str(exe), *(["--startup"] if startup else ["--silent"] if silent else [])],
                             cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            return 0
    marker = root / ".forge-running"
    stop = root / ".forge-stop"
    show = root / ".forge-show"
    ready = root / ".forge-ready"
    try:
        lock = FileLock(root / ".forge-running.lock", timeout=0)
        lock.__enter__()
    except LockTimeoutError:
        note_launcher(root, "launcher.duplicate suppressed; existing listener retained")
        if not silent and not show.is_symlink():
            try:
                show.touch(exist_ok=True)
            except OSError:
                pass
        return 0
    try:
        marker.write_text(str(os.getpid()), encoding="utf-8")
        note_launcher(root, f"launcher.started frozen={frozen} startup={startup} silent={silent}")
        stop.unlink(missing_ok=True)
        ready.unlink(missing_ok=True)
        if frozen:
            return _run_frozen_background(root, startup, silent)
        background = find_spec("PySide6") is not None
        manifest = root / ".forge-install.json"
        if manifest.is_file():
            metadata = read_json(manifest)
            if isinstance(metadata, dict) and type(metadata.get("desktop_background")) is bool:
                background = metadata["desktop_background"]
        environment = os.environ.copy()
        environment["FORGE_MANAGED_LAUNCH"] = "1"
        environment["FORGE_LOGIN_START"] = "1" if startup else "0"
        environment["FORGE_SILENT_START"] = "1" if silent else "0"
        if not background and silent:
            return 1
        from contextlib import nullcontext
        if background:
            from forge.config import load_config
            logs = load_config(base_dir=root).logs_dir
            logs.mkdir(parents=True, exist_ok=True)
            stream = (logs / "launcher.log").open("a", encoding="utf-8")
        else:
            stream = nullcontext(None)
        # The shortcut uses pythonw to hide the supervisor. Child processes use
        # console Python with CREATE_NO_WINDOW so piped stdio works reliably.
        executable = Path(sys.executable)
        if os.name == "nt" and executable.name.casefold() == "pythonw.exe":
            executable = executable.with_name("python.exe")
        with stream as error_output:
            process = subprocess.Popen([str(executable), "-m", "main", "background" if background else "assistant"], cwd=root, env=environment,
                                       stdin=subprocess.DEVNULL if background else None,
                                       stdout=subprocess.DEVNULL if background else None,
                                       stderr=error_output,
                                       creationflags=(subprocess.CREATE_NO_WINDOW if background else subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0)
        while process.poll() is None:
            if stop.exists():
                if background:
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                        process.wait(timeout=3)
                    break
                elif os.name == "nt":
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    process.wait(timeout=3)
                break
            time.sleep(0.2)
        return int(process.returncode or 0)
    finally:
        note_launcher(root, "launcher.stopped")
        marker.unlink(missing_ok=True)
        stop.unlink(missing_ok=True)
        show.unlink(missing_ok=True)
        ready.unlink(missing_ok=True)
        lock.__exit__(None, None, None)


if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        import multiprocessing
        multiprocessing.freeze_support()
    raise SystemExit(main())
