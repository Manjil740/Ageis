"""Short-lived native approval cards and bottom-left notifications."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Callable

from forge.shield.consent import ConsentRequest, console_prompt
from forge.i18n import tr


def desktop_available() -> bool:
    from importlib.util import find_spec
    return (os.name == "nt" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))) and find_spec("PySide6") is not None


def ask(request: ConsentRequest, *, graphical: bool = True, language: str = "en") -> bool:
    if not graphical or not desktop_available():
        return console_prompt(request, language=language)
    payload = {
        "kind": "approval", "title": tr(language, "Administrator permission" if request.tool == "privilege_request" else "Permission required"),
        "detail": tr(language, request.preview or request.tool), "language": language,
        "action": json.dumps(request.arguments, indent=2, ensure_ascii=False),
    }
    try:
        process = subprocess.run(
            [sys.executable, "-m", "forge.ui.notice"], input=json.dumps(payload),
            text=True, capture_output=True, timeout=305,
        )
        return process.returncode == 0 and process.stdout.strip() == "allow"
    except (OSError, subprocess.TimeoutExpired):
        return False


def notify(title: str, detail: str, *, graphical: bool = True, language: str = "en") -> None:
    print(f"{title} — {detail}", flush=True)
    if graphical and desktop_available():
        try:
            process = subprocess.Popen(
                [sys.executable, "-m", "forge.ui.notice"], stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
            )
            assert process.stdin is not None
            process.stdin.write(json.dumps({"kind": "toast", "title": title, "detail": detail, "language": language}))
            process.stdin.close()
        except OSError:
            pass


def main() -> int:
    payload = json.load(sys.stdin)
    from PySide6.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve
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
    card.setStyleSheet("""
        QFrame#card{background:#181f2d;border:1px solid #48566c;border-radius:21px}
        QLabel{color:#eff4ff;font-family:Arial;font-size:15px}
        QPlainTextEdit{color:#d0daec;background:#101622;border:1px solid #394458;border-radius:12px;padding:8px;font-family:monospace;font-size:12px}
        QPushButton{min-height:42px;padding:4px 14px;border-radius:12px;background:#273446;color:#edf4ff;border:1px solid #46536a;font-weight:600}
        QPushButton:hover{background:#37495d} QPushButton:focus{border:2px solid #a1eadb}
        QPushButton#allow{background:#9de8dd;color:#132525;border:none}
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
    title.setStyleSheet("font-size:20px;font-weight:700;color:#9de8dd")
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
    dialog.setFixedWidth(440)
    dialog.adjustSize()
    area = app.primaryScreen().availableGeometry()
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
