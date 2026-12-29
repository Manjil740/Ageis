"""Early Linux Qt platform checks with an optional virtualenv-local library."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import sys

from forge.errors import VoiceError


_cursor_library: ctypes.CDLL | None = None


def prepare_desktop_runtime() -> None:
    """Avoid Qt's fatal X11 startup error when its cursor dependency is missing."""
    global _cursor_library
    if _cursor_library is not None or not sys.platform.startswith("linux"):
        return
    platform = os.environ.get("QT_QPA_PLATFORM", "").split(":", 1)[0]
    if platform and platform != "xcb":
        return
    if not platform and os.environ.get("WAYLAND_DISPLAY"):
        return
    if not os.environ.get("DISPLAY"):
        raise VoiceError("No graphical display is available. Use forge voice --no-overlay on a headless system.")

    candidates = ["libxcb-cursor.so.0"]
    local = Path(sys.prefix) / "forge-native" / "usr" / "lib"
    candidates.extend(str(path) for path in local.glob("*/libxcb-cursor.so.0"))
    for candidate in candidates:
        try:
            _cursor_library = ctypes.CDLL(candidate, mode=ctypes.RTLD_GLOBAL)
            return
        except OSError:
            continue
    raise VoiceError(
        "Qt on X11 needs libxcb-cursor.so.0. On Debian/Ubuntu/Mint install libxcb-cursor0, "
        "or use forge voice --no-overlay."
    )
