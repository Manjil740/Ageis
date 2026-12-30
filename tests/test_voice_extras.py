from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from forge.config import Config
from forge.errors import VoiceError
from forge.voice.local import LocalVoice
from forge.voice.state import VoiceState
from forge.voice.wake import WakeDetector, WAKE_FRAME_SAMPLES


def test_piper_explicit_voice_and_auto_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = Config(data_dir=tmp_path)
    voice = LocalVoice(replace(config, voice_tts_engine="piper"), lambda _: None)
    class Piper:
        def synthesize(self, text):
            yield SimpleNamespace(sample_rate=22050, audio_float_array=np.full(2205, 0.3, dtype=np.float32))

    voice._piper = Piper()
    audio, rate = voice.synthesize("Hi")
    assert len(audio) == 2205 and rate == 22050
    automatic = LocalVoice(config, lambda _: None)
    automatic._piper = Piper()
    automatic.models.piper.parent.mkdir(parents=True)
    automatic.models.piper.write_bytes(b"model")
    automatic.models.piper.with_suffix(".onnx.json").write_bytes(b"{}")
    calls = []
    def unavailable():
        calls.append(1)
        raise VoiceError("Kokoro unavailable")
    monkeypatch.setattr(automatic, "_tts", unavailable)
    assert automatic.synthesize("Hi")[1] == 22050
    assert automatic.synthesize("Again")[1] == 22050
    assert calls == [1]


def test_wake_frame_threshold_and_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    detector = WakeDetector.__new__(WakeDetector)
    detector.threshold = 0.6
    detector.features = None
    reset = []
    detector.model = SimpleNamespace(predict=lambda audio: {"hey_jarvis": 0.8}, reset=lambda: reset.append(True))
    assert detector.predict(np.zeros(WAKE_FRAME_SAMPLES, dtype=np.int16))
    detector.model.predict = lambda audio: {"hey_jarvis": 0.5}
    assert not detector.predict(np.zeros(WAKE_FRAME_SAMPLES, dtype=np.int16))
    detector.reset()
    assert reset == [True]
    with pytest.raises(VoiceError, match="80 ms"):
        detector.predict(np.zeros(100, dtype=np.int16))


def test_wake_microphone_frames_and_close(tmp_path: Path) -> None:
    updates = []
    voice = LocalVoice(Config(data_dir=tmp_path, voice_wake_phrase="Hey Jarvis"), updates.append)
    frames = []
    closed = []
    resets = []
    class Stream:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            closed.append(True)
        def read(self, count):
            return np.ones((count, 1), dtype=np.float32) * 0.2, False
    class Detector:
        def reset(self):
            resets.append(True)
        def predict(self, frame):
            frames.append(frame.copy())
            return len(frames) == 2
    voice._audio = SimpleNamespace(InputStream=lambda **kwargs: Stream())
    voice._wake = Detector()
    voice.wait_for_wake_word()
    assert len(frames) == 2 and frames[0].shape == (1280,)
    assert frames[0].dtype == np.int16
    assert resets == [True] and closed == [True]
    assert updates[0].state is VoiceState.LISTENING
    assert "Hey Jarvis" in updates[0].subtitle
