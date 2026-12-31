"""Short-lived native approval cards and bottom-left notifications."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Callable

from forge.runtime import external_popen, external_run, python_executable
from forge.shield.consent import ConsentRequest, console_prompt
from forge.i18n import tr


def desktop_available() -> bool:
    from importlib.util import find_spec
    return (os.name == "nt" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))) and find_spec("PySide6") is not None


def ask(request: ConsentRequest, *, graphical: bool = True, language: str = "en",
        theme: str = "system", cancel: Callable[[], bool] | None = None) -> bool:
    if cancel is not None and cancel():
        return False
    if not graphical or not desktop_available():
        # The background app has no terminal to accept an interactive answer.
        return False if cancel is not None else console_prompt(request, language=language)
    payload = {
        "kind": "approval", "title": tr(language, "Administrator permission" if request.tool == "privilege_request" else "Permission required"),
        "detail": tr(language, request.preview or request.tool), "language": language, "theme": theme,
        "action": json.dumps(request.arguments, indent=2, ensure_ascii=False),
    }
    command = [python_executable(), "-m", "forge.ui.notice"]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    if cancel is None:
        try:
            process = external_run(command, input=json.dumps(payload), text=True, capture_output=True,
                                     timeout=305, creationflags=flags)
            return process.returncode == 0 and process.stdout.strip() == "allow"
        except (OSError, subprocess.TimeoutExpired):
            return False
    try:
        process = external_popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   text=True, creationflags=flags)
    except OSError:
        return False
    deadline = time.monotonic() + 300
    data = json.dumps(payload)
    try:
        while not cancel() and time.monotonic() < deadline:
            try:
                output, _ = process.communicate(input=data, timeout=.2)
                return process.returncode == 0 and output.strip() == "allow" and not cancel()
            except subprocess.TimeoutExpired:
                data = None
        return False
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()


def notify(title: str, detail: str, *, graphical: bool = True, language: str = "en", theme: str = "system") -> None:
    print(f"{title} — {detail}", flush=True)
    if graphical and desktop_available():
        try:
            process = external_popen(
                [python_executable(), "-m", "forge.ui.notice"], stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            assert process.stdin is not None
            process.stdin.write(json.dumps({"kind": "toast", "title": title, "detail": detail, "language": language, "theme": theme}))
            process.stdin.close()
        except OSError:
            pass


def main() -> int:
    payload = json.load(sys.stdin)
    from PySide6.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve
    from PySide6.QtGui import QPalette, QCursor
    from PySide6.QtWidgets import QApplication, QDialog, QFrame, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QPlainTextEdit
    app = QApplication([])
    language = str(payload.get("language", "en"))
    approval = payload.get("kind") == "approval"
    dialog = QDialog()
    flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
    if not approval:
        flags |= Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.WindowTransparentForInput
    dialog.setWindowFlags(flags)
    dialog.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    outer = QVBoxLayout(dialog)
    outer.setContentsMargins(8, 8, 8, 8)
    card = QFrame()
    card.setObjectName("card")
    theme = payload.get("theme", "system")
    dark = theme == "dark" or theme == "system" and app.palette().color(QPalette.ColorRole.Window).lightness() < 128
    surface, field, raised, border, text, accent, accent_text = (
        ("#191919", "#121212", "#282828", "#494949", "#f5f5f5", "#f5f5f5", "#171717") if dark else
        ("#ffffff", "#f5f5f5", "#ededed", "#d4d4d4", "#171717", "#171717", "#ffffff"))
    card.setStyleSheet(f"""
        QFrame#card{{background:{surface};border:1px solid {border};border-radius:21px}}
        QLabel{{color:{text};font-size:15px}}
        QPlainTextEdit{{color:{text};background:{field};border:1px solid {border};border-radius:12px;padding:8px;font-family:monospace;font-size:12px}}
        QPushButton{{min-height:42px;padding:4px 14px;border-radius:12px;background:{raised};color:{text};border:1px solid {border};font-weight:600}}
        QPushButton:hover,QPushButton:focus{{border:2px solid {text}}}
        QPushButton#allow{{background:{accent};color:{accent_text};border:none}}
    """)
    if language in {"ne", "hi", "zh"}:
        family = '"Noto Sans Devanagari", "Nirmala UI", Arial' if language in {"ne", "hi"} else '"Noto Sans CJK SC", "Microsoft YaHei", Arial'
        card.setStyleSheet(card.styleSheet() + f" QLabel, QPushButton {{font-family:{family};}}")
    outer.addWidget(card)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(22, 19, 22, 19)
    title = QLabel(str(payload.get("title", "Forge"))[:160])
    title.setWordWrap(True)
    title.setTextFormat(Qt.TextFormat.PlainText)
    title.setStyleSheet(f"font-size:20px;font-weight:700;color:{text}")
    detail = QLabel(str(payload.get("detail", ""))[:1600])
    detail.setWordWrap(True)
    detail.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(title)
    layout.addWidget(detail)
    if approval:
        action = QPlainTextEdit(str(payload.get("action", ""))[:8000])
        action.setReadOnly(True)
        action.setFixedHeight(115)
        layout.addWidget(action)
        buttons = QHBoxLayout()
        language = str(payload.get("language", "en"))
        deny, allow = QPushButton(tr(language, "Deny")), QPushButton(tr(language, "Allow"))
        allow.setObjectName("allow")
        deny.clicked.connect(dialog.reject)
        allow.clicked.connect(dialog.accept)
        buttons.addWidget(deny)
        buttons.addWidget(allow)
        layout.addLayout(buttons)
        deny.setDefault(True)
        deny.setFocus()
        QTimer.singleShot(300000, dialog.reject)
    else:
        QTimer.singleShot(4500, dialog.reject)
    screen = app.screenAt(QCursor.pos()) or app.primaryScreen()
    area = screen.availableGeometry()
    dialog.setFixedWidth(min(440, max(260, area.width() - 36)))
    dialog.adjustSize()
    dialog.move(area.left() + 18, area.bottom() - dialog.height() - 18)
    dialog.setWindowOpacity(0)
    animation = QPropertyAnimation(dialog, b"windowOpacity", dialog)
    animation.setDuration(180)
    animation.setStartValue(0.0)
    animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    animation.start()
    result = dialog.exec()
    print("allow" if approval and result == QDialog.DialogCode.Accepted else "deny")
    return 0


if __name__ == "__main__":
    from forge.ui.native import prepare_desktop_runtime
    prepare_desktop_runtime()
    raise SystemExit(main())
