from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from forge.ui.overlay import VoiceOverlay
from forge.voice.state import VoiceState, VoiceUpdate


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_overlay_top_center_subtitle_and_reduced_motion(qt_app: QApplication) -> None:
    overlay = VoiceOverlay(reduce_motion=True)
    try:
        overlay.apply(VoiceUpdate(VoiceState.SPEAKING, "Your project is ready.", 0.6))
        qt_app.processEvents()
        assert overlay.isVisible() and overlay.subtitle_frame.isVisible()
        assert overlay.status_label.text() == "Speaking"
        assert overlay.subtitle_label.text() == "Your project is ready."
        assert not overlay.wave.animating
        screen = QApplication.primaryScreen().availableGeometry()
        assert abs((overlay.x() + overlay.width() / 2) - screen.center().x()) <= 2
        assert overlay.y() == screen.top() + 12
        overlay.apply(VoiceUpdate(VoiceState.IDLE))
        qt_app.processEvents()
        assert not overlay.isVisible() and not overlay.wave.animating
    finally:
        overlay.close()


def test_overlay_animates_only_in_active_states(qt_app: QApplication) -> None:
    overlay = VoiceOverlay(reduce_motion=False)
    try:
        overlay.apply(VoiceUpdate(VoiceState.LISTENING, "Speak your goal", 0.8))
        assert overlay.wave.animating
        QTest.qWait(120)
        assert overlay.wave._level > 0
        overlay.apply(VoiceUpdate(VoiceState.REVIEWING, "Review transcription"))
        assert not overlay.wave.animating
        overlay.apply(VoiceUpdate(VoiceState.IDLE))
        QTest.qWait(220)
        assert not overlay.isVisible()
    finally:
        overlay.close()
