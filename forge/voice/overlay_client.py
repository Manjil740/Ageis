"""Lazy, local stdio connection to the optional Qt voice overlay."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys

from forge.runtime import external_popen, python_executable
from forge.errors import VoiceError
from forge.voice.state import VoiceUpdate


class OverlayClient:
    def __init__(self, *, reduce_motion: bool = False, theme: str = "system") -> None:
        self.reduce_motion = reduce_motion
        self.theme = theme
        self._process: subprocess.Popen[str] | None = None
        self._last: VoiceUpdate | None = None
        self._disabled = False

    def __enter__(self) -> OverlayClient:
        if importlib.util.find_spec("PySide6") is None:
            raise VoiceError('Install the desktop extra with python -m pip install -e ".[desktop]" or use --no-overlay.')
        command = [python_executable(), "-m", "forge.ui.overlay", "--theme", self.theme]
        if self.reduce_motion:
            command.append("--reduce-motion")
        try:
            self._process = external_popen(
                command, stdin=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError as exc:
            raise VoiceError(f"Cannot start the desktop overlay: {exc}") from exc
        return self

    def send(self, update: VoiceUpdate) -> None:
        if self._last == update:
            return
        self._last = update
        if self._disabled or self._process is None or self._process.stdin is None:
            return
        try:
            if self._process.poll() is not None:
                raise BrokenPipeError("Overlay closed")
            self._process.stdin.write(json.dumps(update.to_dict(), ensure_ascii=False) + "\n")
            self._process.stdin.flush()
        except (OSError, BrokenPipeError):
            if self._process.stdin is not None:
                try:
                    self._process.stdin.close()
                except OSError:
                    pass
            self._disabled = True
            print("Forge overlay closed. Voice continues without the overlay.", file=sys.stderr)

    def __exit__(self, *args: object) -> None:
        process = self._process
        self._process = None
        if process is None:
            return
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
