"""Managed desktop shortcut entry point with cooperative shutdown."""

from __future__ import annotations

import os
from importlib.util import find_spec
from pathlib import Path
import signal
import subprocess
import sys
import time
from forge.storage import FileLock, read_json
from forge.errors import LockTimeoutError


def main() -> int:
    root = Path(__file__).resolve().parent
    startup = "--startup" in sys.argv[1:]
    silent = "--silent" in sys.argv[1:] or startup
    marker = root / ".forge-running"
    stop = root / ".forge-stop"
    show = root / ".forge-show"
    ready = root / ".forge-ready"
    try:
        lock = FileLock(root / ".forge-running.lock", timeout=0)
        lock.__enter__()
    except LockTimeoutError:
        if not silent and not show.is_symlink():
            try:
                show.touch(exist_ok=True)
            except OSError:
                pass
        return 0
    try:
        marker.write_text(str(os.getpid()), encoding="utf-8")
        stop.unlink(missing_ok=True)
        ready.unlink(missing_ok=True)
        background = find_spec("PySide6") is not None
        manifest = root / ".forge-install.json"
        if manifest.is_file():
            metadata = read_json(manifest)
            if isinstance(metadata, dict) and type(metadata.get("desktop_background")) is bool:
                background = metadata["desktop_background"]
        environment = os.environ.copy()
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
        marker.unlink(missing_ok=True)
        stop.unlink(missing_ok=True)
        show.unlink(missing_ok=True)
        ready.unlink(missing_ok=True)
        lock.__exit__(None, None, None)


if __name__ == "__main__":
    raise SystemExit(main())
