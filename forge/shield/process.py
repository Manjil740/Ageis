"""Keep AI-controlled commands under the ordinary user account."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import sys

from forge.errors import PolicyViolationError


def ensure_standard_user() -> None:
    if os.name == "nt":
        elevated = bool(ctypes.windll.shell32.IsUserAnAdmin())
    else:
        elevated = hasattr(os, "geteuid") and os.geteuid() == 0
    if elevated:
        raise PolicyViolationError("Forge must run as an ordinary user. Restart without administrator elevation.")


def unprivileged_argv(argv: list[str]) -> list[str]:
    ensure_standard_user()
    if sys.platform.startswith("linux"):
        helper = Path(__file__).with_name("unprivileged.py").resolve()
        return [sys.executable, "-I", str(helper), "--", *argv]
    return argv
