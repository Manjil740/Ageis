"""Managed desktop shortcut entry point with cooperative shutdown."""

from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from forge.storage import FileLock
from forge.errors import LockTimeoutError


def main() -> int:
    root = Path(__file__).resolve().parent
    marker = root / ".forge-running"
    stop = root / ".forge-stop"
    try:
        lock = FileLock(root / ".forge-running.lock", timeout=0)
        lock.__enter__()
    except LockTimeoutError:
        print("Forge is already running.")
        return 1
    try:
        marker.write_text(str(os.getpid()), encoding="utf-8")
        stop.unlink(missing_ok=True)
        process = subprocess.Popen([sys.executable, "-m", "main", "assistant"], cwd=root,
                                   creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
        while process.poll() is None:
            if stop.exists():
                if os.name == "nt":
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
        lock.__exit__(None, None, None)


if __name__ == "__main__":
    raise SystemExit(main())
