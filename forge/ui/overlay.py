"""Compact, click-through voice status and subtitle overlay."""

from __future__ import annotations

import argparse
import json
import math
import sys
from threading import Thread

from forge.errors import VoiceError
from forge.voice.state import VoiceState, VoiceUpdate
from forge.i18n import tr

try:
    from PySide6.QtCore import QEasingCurve, QElapsedTimer, QObject, QPoint, QPropertyAnimation, QRectF, Qt, QTimer, Signal, Slot
    from PySide6.QtGui import QColor, QCursor, QFont, QFontDatabase, QPainter, QPalette
    from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QStyle, QVBoxLayout, QWidget
except ImportError as exc:
    raise VoiceError('Install the desktop extra with python -m pip install -e ".[desktop]"') from exc


def _colors(theme: str) -> tuple[str, str, str, str]:
    dark = theme == "dark" or theme == "system" and QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128
    return ("#191919", "#232323", "#434343", "#f5f5f5") if dark else ("#ffffff", "#f7f7f7", "#d7d7d7", "#1b1b1b")


_LABELS = {
    VoiceState.IDLE: "Ready",
    VoiceState.LISTENING: "Listening",
    VoiceState.TRANSCRIBING: "Transcribing",
    VoiceState.REVIEWING: "Review goal",
    VoiceState.THINKING: "Thinking",
    VoiceState.SPEAKING: "Speaking",
    VoiceState.ERROR: "Voice error",
}


class Waveform(QWidget):
    """Paint five rounded bars; animate only while a voice operation is active."""

    def __init__(self, parent: QWidget | None = None, *, reduce_motion: bool = False, color: str = "#1b1b1b") -> None:
        super().__init__(parent)
        self._color = color
        self.setFixedSize(42, 28)
        self.setAccessibleName("Voice activity")
        self._state = VoiceState.IDLE
        self._target = 0.0
        self._level = 0.0
        self._reduce_motion = reduce_motion
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    @property
    def animating(self) -> bool:
        return self._timer.isActive()

    def set_update(self, update: VoiceUpdate) -> None:
        changed = self._state != update.state
        self._state = update.state
        self._target = update.level
        active = update.state in {
            VoiceState.LISTENING, VoiceState.SPEAKING, VoiceState.TRANSCRIBING, VoiceState.THINKING,
        }
        if active and not self._reduce_motion:
            if not self._timer.isActive():
                self._clock.start()
                self._timer.start()
        else:
            self._timer.stop()
            self._level = 0.0
        if changed or not self.animating:
            self.update()

    def _tick(self) -> None:
        self._level += (self._target - self._level) * 0.23
        self.update()

    def paintEvent(self, event: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        color = QColor(self._color)
        seconds = self._clock.elapsed() / 1000 if self._clock.isValid() else 0.0
        center = self.height() / 2
        for index in range(5):
            distance = abs(index - 2)
            base = (12.0, 17.0, 22.0)[2 - distance]
            if self._state in {VoiceState.LISTENING, VoiceState.SPEAKING}:
                ripple = 0.5 + 0.5 * math.sin(seconds * (6.5 + index * 0.45) + index * 0.9)
                height = 6.0 + (base - 6.0) * (0.28 + self._level * 0.72) * (0.45 + ripple * 0.55)
            elif self._state in {VoiceState.TRANSCRIBING, VoiceState.THINKING}:
                height = 7.0 + (base - 7.0) * (0.5 + 0.5 * math.sin(seconds * 4.0 - index * 0.65))
            else:
                height = 7.0
            if self._reduce_motion:
                height = base * 0.72
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(5.5 + index * 7.0, center - height / 2, 4.4, height), 2.2, 2.2)
        painter.end()


class VoiceOverlay(QWidget):
    def __init__(self, *, reduce_motion: bool = False, theme: str = "system") -> None:
        super().__init__()
        surface, subtitle_surface, border, foreground = _colors(theme)
        flags = (
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.WindowTransparentForInput
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAccessibleName("Forge voice status and subtitles")
        self.setWindowTitle("Forge voice")
        self._reduce_motion = reduce_motion
        self._screen = None
        self._last = VoiceUpdate(VoiceState.IDLE)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.finished.connect(self._finish_fade)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(8)
        root.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)

        self.pill = QFrame(self)
        self.pill.setObjectName("voicePill")
        self.pill.setStyleSheet(
            f"QFrame#voicePill {{ background: {surface}; border: 1px solid {border}; border-radius: 25px; }}"
        )
        self.pill.setFixedHeight(50)
        self.pill.setMinimumWidth(174)
        pill_layout = QHBoxLayout(self.pill)
        pill_layout.setContentsMargins(15, 9, 16, 9)
        pill_layout.setSpacing(10)
        self.wave = Waveform(self.pill, reduce_motion=reduce_motion, color=foreground)
        self.status_label = QLabel("Ready", self.pill)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setStyleSheet(f"color: {foreground}; background: transparent;")
        font = QFont(QApplication.font())
        if "Inter" in QFontDatabase.families():
            font.setFamily("Inter")
        font.setPointSizeF(max(11.0, font.pointSizeF()))
        font.setWeight(QFont.Weight.DemiBold)
        self.status_label.setFont(font)
        pill_layout.addWidget(self.wave)
        pill_layout.addWidget(self.status_label)
        root.addWidget(self.pill, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.subtitle_frame = QFrame(self)
        self.subtitle_frame.setObjectName("subtitleBubble")
        self.subtitle_frame.setStyleSheet(
            f"QFrame#subtitleBubble {{ background: {subtitle_surface}; border: 1px solid {border}; border-radius: 20px; }}"
        )
        subtitle_layout = QVBoxLayout(self.subtitle_frame)
        subtitle_layout.setContentsMargins(20, 12, 20, 12)
        self.subtitle_label = QLabel("", self.subtitle_frame)
        self.subtitle_label.setTextFormat(Qt.TextFormat.PlainText)
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle_font = QFont(font)
        subtitle_font.setWeight(QFont.Weight.Normal)
        subtitle_font.setPointSizeF(max(11.5, font.pointSizeF()))
        self.subtitle_label.setFont(subtitle_font)
        self.subtitle_label.setStyleSheet(f"color: {foreground}; background: transparent;")
        subtitle_layout.addWidget(self.subtitle_label)
        root.addWidget(self.subtitle_frame, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.subtitle_frame.hide()

    def _position(self) -> None:
        screen = self._screen or QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        self.adjustSize()
        self.move(QPoint(available.center().x() - self.width() // 2, available.top() + 12))

    def _animate_opacity(self, target: float) -> None:
        self._fade.stop()
        if self._reduce_motion:
            self.setWindowOpacity(target)
            if target == 0:
                self.hide()
            return
        self._fade.setDuration(180 if target > 0 else 130)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic if target > 0 else QEasingCurve.Type.InCubic)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(target)
        self._fade.start()

    def _finish_fade(self) -> None:
        if self._last.state is VoiceState.IDLE:
            self.hide()

    @Slot(object)
    def apply(self, update: VoiceUpdate) -> None:
        previous = self._last
        self._last = update
        self.wave.set_update(update)
        if update.state is VoiceState.IDLE:
            if self.isVisible():
                self._animate_opacity(0.0)
            return

        active_before = previous.state is not VoiceState.IDLE
        if not active_before or not self.isVisible():
            self._screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()

        if update.state != previous.state or update.subtitle != previous.subtitle or update.language != previous.language or not self.isVisible():
            if update.language != previous.language:
                families = (["Noto Sans Devanagari", "Nirmala UI", "Mangal", "Inter"] if update.language in {"ne", "hi"}
                            else ["Noto Sans CJK SC", "Microsoft YaHei", "Inter"] if update.language == "zh"
                            else ["Inter", "Segoe UI", "Noto Sans"])
                available = set(QFontDatabase.families())
                for widget in (self.status_label, self.subtitle_label):
                    font = QFont(widget.font())
                    font.setFamilies([family for family in families if family in available] or [QApplication.font().family()])
                    widget.setFont(font)
            label = tr(update.language, _LABELS[update.state])
            self.status_label.setText(label)
            self.status_label.setAccessibleName(f"Forge {label}")
            subtitle = " ".join(update.subtitle.split())
            self.subtitle_label.setText(subtitle)
            self.subtitle_label.setAccessibleName(subtitle)
            if subtitle:
                screen = self._screen or QApplication.primaryScreen()
                available_width = screen.availableGeometry().width() if screen is not None else 800
                maximum = max(120, min(500, available_width - 42))
                width = min(maximum, max(160, self.subtitle_label.fontMetrics().horizontalAdvance(subtitle) + 4))
                self.subtitle_label.setFixedWidth(width)
                self.subtitle_label.setMinimumHeight(self.subtitle_label.heightForWidth(width))
                self.subtitle_frame.show()
            else:
                self.subtitle_frame.hide()
            self._position()

        if not self.isVisible():
            self.setWindowOpacity(0.0 if not self._reduce_motion else 1.0)
            self.show()
            self._position()
            self._animate_opacity(1.0)
        elif not active_before:
            self._animate_opacity(1.0)


class _Bridge(QObject):
    update = Signal(object)
    finished = Signal()


def _read_updates(bridge: _Bridge) -> None:
    try:
        for line in sys.stdin:
            try:
                bridge.update.emit(VoiceUpdate.from_json(json.loads(line)))
            except (ValueError, TypeError):
                continue
    finally:
        bridge.finished.emit()


def run_overlay(*, demo: bool = False, reduce_motion: bool = False, theme: str = "system") -> int:
    from forge.ui.native import prepare_desktop_runtime

    prepare_desktop_runtime()
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    motion_setting = app.style().styleHint(QStyle.StyleHint.SH_Widget_Animation_Duration)
    window = VoiceOverlay(reduce_motion=reduce_motion or motion_setting == 0, theme=theme)
    bridge = _Bridge()
    bridge.update.connect(window.apply, Qt.ConnectionType.QueuedConnection)
    bridge.finished.connect(app.quit, Qt.ConnectionType.QueuedConnection)
    if demo:
        sequence = [
            (0, VoiceUpdate(VoiceState.LISTENING, "Speak your goal", 0.65)),
            (2400, VoiceUpdate(VoiceState.TRANSCRIBING, "Transcribing locally…")),
            (3600, VoiceUpdate(VoiceState.THINKING, "Build a simple Python project.")),
            (5400, VoiceUpdate(VoiceState.SPEAKING, "I’m ready. Let’s build something.", 0.8)),
            (8000, VoiceUpdate(VoiceState.IDLE)),
        ]
        for delay, update in sequence:
            QTimer.singleShot(delay, lambda value=update: window.apply(value))
        QTimer.singleShot(8500, app.quit)
    else:
        Thread(target=_read_updates, args=(bridge,), daemon=True, name="forge-overlay-input").start()
    return app.exec()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="forge overlay")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--reduce-motion", action="store_true")
    parser.add_argument("--theme", choices=["system", "light", "dark"], default="system")
    arguments = parser.parse_args()
    try:
        raise SystemExit(run_overlay(demo=arguments.demo, reduce_motion=arguments.reduce_motion, theme=arguments.theme))
    except VoiceError as exc:
        print(f"Forge overlay: {exc}", file=sys.stderr)
        raise SystemExit(1)
