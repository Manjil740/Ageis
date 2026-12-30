"""Native tray controls for a console-free, wake-activated Forge session."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import re
import webbrowser
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import subprocess
import sys
import threading

from forge.config import load_config
from forge.desktop import Application
from forge.errors import ForgeError, LockTimeoutError
from forge.storage import FileLock
from forge.planner.control import ControlCommand
from forge.voice.background import BackgroundAssistant
from forge.voice.overlay_client import OverlayClient
from forge.voice.state import VoiceState, VoiceUpdate


@dataclass
class _DialogRequest:
    text: str
    choices: list[str] | None = None
    answer: str | None = None
    finished: threading.Event = field(default_factory=threading.Event)


def run_background(root: Path) -> int:
    from forge.ui.native import prepare_desktop_runtime
    prepare_desktop_runtime()
    try:
        from PySide6.QtCore import QObject, Qt, QTimer, Signal
        from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPalette, QPixmap
        from PySide6.QtWidgets import QApplication, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget
    except ImportError as exc:
        raise ForgeError('Install Forge with the desktop option to enable background controls.') from exc

    config = load_config(base_dir=root)
    lock = FileLock(config.controls_dir / "background.lock", timeout=0)
    try:
        lock.__enter__()
    except LockTimeoutError:
        marker = root / ".forge-show"
        if not marker.is_symlink():
            try:
                marker.touch(exist_ok=True)
            except OSError:
                pass
        return 0

    logger = logging.getLogger("forge.voice.background")
    try:
        config.logs_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(config.logs_dir / "background.log", maxBytes=256_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    except OSError:
        handler = None

    app = QApplication([])
    app.setApplicationName("Forge")
    app.setQuitOnLastWindowClosed(False)

    class Bridge(QObject):
        update = Signal(object)
        notice = Signal(str, str)
        dialog = Signal(object)
        settings_ready = Signal(int, str)

    bridge = Bridge()
    panel = QWidget()
    panel.setWindowTitle("Forge")
    panel.setMinimumWidth(410)
    panel.resize(480, 445)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(20, 18, 20, 18)
    title = QLabel("Forge")
    title.setFont(QFont("", 18, QFont.Weight.DemiBold))
    status = QLabel("Starting local assistant…")
    status.setWordWrap(True)
    answer = QPlainTextEdit()
    answer.setReadOnly(True)
    answer.setPlaceholderText("Your responses will appear here.")
    request_input = QLineEdit()
    request_input.setAccessibleName("Request for Forge")
    request_input.setPlaceholderText("Ask Forge or describe a project")
    ask_button = QPushButton("Send")
    speak_button = QPushButton("Speak")
    mute_button = QPushButton()
    silence_button = QPushButton("Stop speaking")
    pause_button = QPushButton("Resume last project")
    abort_button = QPushButton("Abort project")
    settings_button = QPushButton("Settings")
    quit_button = QPushButton("Quit")
    layout.setSpacing(10)
    layout.addWidget(title)
    layout.addWidget(status)
    layout.addWidget(answer, 1)
    input_row = QHBoxLayout()
    input_row.addWidget(request_input, 1)
    input_row.addWidget(ask_button)
    layout.addLayout(input_row)
    for widgets in ((speak_button, mute_button, silence_button), (pause_button, abort_button), (settings_button, quit_button)):
        row = QHBoxLayout()
        for widget in widgets:
            row.addWidget(widget)
        layout.addLayout(row)

    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#222222"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(1, 1, 62, 62, 15, 15)
    painter.setPen(QColor("#ffffff"))
    painter.setFont(QFont("", 33, QFont.Weight.DemiBold))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "F")
    painter.end()
    icon = QIcon(pixmap)
    panel.setWindowIcon(icon)
    tray = QSystemTrayIcon(icon, app)
    tray.setToolTip("Forge — local assistant")
    menu = QMenu()
    show_action = QAction("Open Forge", menu)
    mute_action = QAction(menu)
    ask_action = QAction("Ask Forge", menu)
    settings_action = QAction("Settings", menu)
    quit_action = QAction("Quit Forge", menu)
    speak_action = QAction("Speak to Forge", menu)
    silence_action = QAction("Stop speaking", menu)
    pause_action = QAction("Resume last project", menu)
    abort_action = QAction("Abort project", menu)
    for action in (show_action, ask_action, speak_action, mute_action, silence_action, pause_action, abort_action, settings_action, quit_action):
        menu.addAction(action)
    tray.setContextMenu(menu)
    tray_available = QSystemTrayIcon.isSystemTrayAvailable()
    if not tray_available:
        app.setQuitOnLastWindowClosed(True)

    applied_dark: bool | None = None

    def apply_theme() -> None:
        nonlocal applied_dark
        preference = worker.config.interface_theme
        dark = preference == "dark" or preference == "system" and app.palette().color(QPalette.ColorRole.Window).lightness() < 128
        if dark == applied_dark:
            return
        applied_dark = dark
        background, foreground, surface, border = ("#171717", "#f8f8f8", "#252525", "#494949") if dark else ("#fafafa", "#161616", "#ffffff", "#d7d7d7")
        panel.setStyleSheet(f"QWidget {{background:{background};color:{foreground};}} "
                            f"QPlainTextEdit, QLineEdit {{background:{surface};border:1px solid {border};border-radius:10px;padding:9px;}} "
                            f"QPushButton {{background:{surface};border:1px solid {border};border-radius:10px;padding:9px;min-height:24px;}} "
                            f"QPushButton:hover, QPushButton:focus, QLineEdit:focus {{border:2px solid {foreground};}} "
                            f"QPushButton:disabled {{color:{'#8e8e8e' if dark else '#777777'};border-color:{border};}}")

    def choose_dialog(request: _DialogRequest) -> None:
        if request.finished.is_set():
            return
        dialog = QInputDialog(panel)
        if request.choices is None:
            dialog.setWindowTitle("Review voice request")
            dialog.setLabelText("Confirm or correct the request:")
            dialog.setTextValue(request.text)
        else:
            dialog.setWindowTitle("Choose an application")
            dialog.setLabelText(request.text)
            dialog.setComboBoxItems(request.choices)
            dialog.setComboBoxEditable(False)
        timer = QTimer(dialog)
        timer.timeout.connect(lambda: dialog.reject() if request.finished.is_set() else None)
        timer.start(100)
        approved = dialog.exec() == QInputDialog.DialogCode.Accepted
        if not request.finished.is_set():
            text = dialog.textValue().strip()
            request.answer = text if approved and text else None
            request.finished.set()

    def prompt(text: str, choices: list[str] | None = None) -> str | None:
        request = _DialogRequest(text, choices)
        bridge.dialog.emit(request)
        while not request.finished.wait(.15):
            if worker.stop.is_set() or (choices is None and (worker.muted.is_set() or worker.settings_open.is_set())):
                request.finished.set()
                return None
        return request.answer

    def select_application(choices: list[Application]) -> Application | None:
        selection = prompt("Choose an application", [item.name for item in choices])
        return next((item for item in choices if item.name == selection), None)

    worker = BackgroundAssistant(root, bridge.update.emit, prompt, select_application, bridge.notice.emit)
    overlay: OverlayClient | None = None
    overlay_signature: tuple[str, bool] | None = None
    last_update = VoiceUpdate(VoiceState.IDLE)

    def sync_overlay() -> None:
        nonlocal overlay, overlay_signature
        signature = (worker.config.interface_theme, worker.config.reduce_motion)
        if signature == overlay_signature:
            return
        if overlay is not None:
            overlay.__exit__(None, None, None)
        overlay_signature = signature
        try:
            overlay = OverlayClient(theme=signature[0], reduce_motion=signature[1])
            overlay.__enter__()
            overlay.send(last_update)
        except ForgeError:
            overlay = None

    sync_overlay()

    def display(update: VoiceUpdate) -> None:
        nonlocal last_update
        last_update = update
        status.setText(update.subtitle or update.state.value.capitalize())
        tray.setToolTip(f"Forge — {status.text()}")
        if overlay is not None:
            overlay.send(update)

    def notify(heading: str, detail: str) -> None:
        answer.setPlainText(f"{heading}\n\n{detail}")
        if heading == "Research progress":
            status.setText(detail[:200])
            return
        if heading in {"Memory updated", "Summary saved"}:
            from forge.ui.notice import notify as show_notice
            show_notice(heading, detail, theme=worker.config.interface_theme)
        elif tray_available:
            tray.showMessage(heading, detail[:200], QSystemTrayIcon.MessageIcon.Information, 4000)
        else:
            panel.show()

    def toggle_mute() -> None:
        worker.set_muted(not worker.muted.is_set())
        refresh()

    def refresh() -> None:
        muted = worker.muted.is_set()
        text = "Unmute microphone" if muted else "Mute microphone"
        mute_button.setText(text)
        mute_action.setText(text)
        paused = worker.settings_open.is_set()
        available = not muted and not paused and not worker.authorization_pending
        speak_button.setEnabled(available)
        speak_action.setEnabled(available)
        mute_button.setToolTip("Configured microphone is muted." if muted else "Pause wake listening and microphone capture.")
        silence_button.setEnabled(worker.speech_active.is_set())
        silence_action.setEnabled(worker.speech_active.is_set())
        active = worker.active_plan is not None
        command = worker.plan_control
        label = "Resume last project" if not active else "Resume project" if command is ControlCommand.PAUSE else "Pause project"
        pause_button.setText(label)
        pause_action.setText(label)
        pause_button.setEnabled(command is not ControlCommand.ABORT)
        pause_action.setEnabled(command is not ControlCommand.ABORT)
        abort_button.setEnabled(active and command is not ControlCommand.ABORT)
        abort_action.setEnabled(active and command is not ControlCommand.ABORT)

    def open_panel() -> None:
        panel.show()
        panel.raise_()
        panel.activateWindow()

    def ask_text() -> None:
        open_panel()
        request_input.setFocus()

    def submit_text() -> None:
        text = request_input.text().strip()
        if text:
            request_input.clear()
            worker.submit(text)
            status.setText("Request queued")

    def request_voice() -> None:
        if not worker.muted.is_set() and not worker.settings_open.is_set() and not worker.authorization_pending:
            worker.request_voice()
            status.setText("Voice request queued")

    def pause_or_resume() -> None:
        try:
            if worker.active_plan is None:
                worker.submit("Resume last project")
            else:
                command = ControlCommand.RUN if worker.plan_control is ControlCommand.PAUSE else ControlCommand.PAUSE
                worker.control_project(command)
                status.setText("Resume requested" if command is ControlCommand.RUN else "Pause requested")
        except ForgeError as exc:
            notify("Project control", str(exc))
        refresh()

    def abort_project() -> None:
        if worker.active_plan is None:
            return
        if QMessageBox.question(panel, "Abort project?", "Stop this project? Completed files and progress will remain saved.") != QMessageBox.StandardButton.Yes:
            return
        try:
            worker.control_project(ControlCommand.ABORT)
            status.setText("Abort requested")
        except ForgeError as exc:
            notify("Project control", str(exc))
        refresh()

    settings_process: subprocess.Popen | None = None
    settings_url: str | None = None

    def show_settings_url(pid: int, url: str) -> None:
        nonlocal settings_url
        if settings_process is None or settings_process.pid != pid or settings_process.poll() is not None:
            return
        settings_url = url
        if not webbrowser.open(url):
            notify("Settings", f"Open this local address in your browser:\n{url}")

    def open_settings() -> None:
        nonlocal settings_process, settings_url
        if settings_process is not None and settings_process.poll() is None:
            if settings_url is not None:
                show_settings_url(settings_process.pid, settings_url)
            return
        settings_url = None
        worker.settings_open.set()
        status.setText("Opening Settings…")
        refresh()
        try:
            settings_process = subprocess.Popen([sys.executable, "-u", "-m", "main", "settings", "--no-browser"], cwd=root,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except OSError as exc:
            worker.settings_open.clear()
            notify("Settings", str(exc))
            return

        def read_address(process: subprocess.Popen) -> None:
            if process.stdout is None:
                return
            found = False
            for line in process.stdout:
                match = re.fullmatch(r"Forge settings wizard: (http://127\.0\.0\.1:[0-9]{1,5}/[A-Za-z0-9_-]+/)\s*", line)
                if match and not found:
                    found = True
                    bridge.settings_ready.emit(process.pid, match[1])

        threading.Thread(target=read_address, args=(settings_process,), daemon=True, name="forge-settings-address").start()

    def quit_background() -> None:
        worker.shutdown()
        app.quit()

    def tick() -> None:
        nonlocal settings_process, settings_url
        if (root / ".forge-stop").exists():
            quit_background()
            return
        marker = root / ".forge-show"
        if marker.exists():
            marker.unlink(missing_ok=True)
            open_panel()
        if settings_process is not None and settings_process.poll() is not None:
            settings_process = None
            settings_url = None
            worker.settings_open.clear()
        refresh()
        apply_theme()
        if last_update.state is VoiceState.IDLE:
            sync_overlay()

    bridge.update.connect(display)
    bridge.notice.connect(notify)
    bridge.dialog.connect(choose_dialog)
    bridge.settings_ready.connect(show_settings_url)
    mute_button.clicked.connect(toggle_mute)
    mute_action.triggered.connect(toggle_mute)
    ask_button.clicked.connect(submit_text)
    request_input.returnPressed.connect(submit_text)
    ask_action.triggered.connect(ask_text)
    speak_button.clicked.connect(request_voice)
    speak_action.triggered.connect(request_voice)
    silence_button.clicked.connect(worker.stop_speaking)
    silence_action.triggered.connect(worker.stop_speaking)
    pause_button.clicked.connect(pause_or_resume)
    pause_action.triggered.connect(pause_or_resume)
    abort_button.clicked.connect(abort_project)
    abort_action.triggered.connect(abort_project)
    settings_button.clicked.connect(open_settings)
    settings_action.triggered.connect(open_settings)
    quit_button.clicked.connect(quit_background)
    quit_action.triggered.connect(quit_background)
    show_action.triggered.connect(open_panel)
    tray.activated.connect(lambda reason: open_panel() if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
    refresh()
    apply_theme()
    if tray_available:
        tray.show()
    else:
        panel.show()
    timer = QTimer(app)
    timer.timeout.connect(tick)
    timer.start(250)
    thread = threading.Thread(target=worker.run, daemon=True, name="forge-background")
    thread.start()
    try:
        return app.exec()
    finally:
        worker.shutdown()
        thread.join(timeout=3)
        tray.hide()
        if overlay is not None:
            overlay.__exit__(None, None, None)
        if handler is not None:
            logger.removeHandler(handler)
            handler.close()
        lock.__exit__(None, None, None)
