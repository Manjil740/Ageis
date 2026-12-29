from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path

import numpy as np
import pytest

from forge.config import Config
from forge.errors import VoiceError
from forge.llm.router import LLMRouter
from forge.service import PlanService
from forge.voice.local import LocalVoice, capture_audio, resample_audio, utterances
from forge.voice.models import VoiceModels
from forge.voice.session import run_voice_session
from forge.voice.state import VoiceState, VoiceUpdate
from tests.fake_host import FakeHost


def test_voice_messages_are_validated_and_level_is_bounded() -> None:
    state = VoiceUpdate(VoiceState.SPEAKING, "Hello", 2.0)
    assert state.level == 1
    assert VoiceUpdate.from_json(json.loads(json.dumps(state.to_dict()))) == state
    with pytest.raises(ValueError):
        VoiceUpdate.from_json({"state": "unknown", "subtitle": "x"})
    with pytest.raises(ValueError):
        VoiceUpdate(VoiceState.LISTENING, "x", float("nan"))


def test_capture_stops_after_speech_and_silence() -> None:
    updates: list[VoiceUpdate] = []
    quiet = np.zeros(800, dtype=np.float32)
    speech = np.full(800, 0.1, dtype=np.float32)
    sample = capture_audio([quiet] * 3 + [speech] * 8 + [quiet] * 50, 100, updates.append)
    assert sample is not None
    assert len(sample) == (3 + 8 + 22) * 800
    assert all(update.state is VoiceState.LISTENING for update in updates)
    assert any(update.level > 0 for update in updates)
    assert capture_audio([quiet] * 150, 150, lambda update: None) is None


def test_subtitles_stay_in_readable_utterances() -> None:
    text = "First sentence. " + "A longer sentence with many words " * 20
    chunks = utterances(text, max_chars=70)
    assert chunks[0] == "First sentence."
    assert all(len(chunk) <= 70 for chunk in chunks)
    assert " ".join(chunks) == " ".join(text.split())


def test_device_rate_resampling_preserves_duration() -> None:
    samples = np.linspace(-0.1, 0.1, 48000, dtype=np.float32)
    scaled = resample_audio(samples, 48000, 16000)
    assert scaled.dtype == np.float32 and len(scaled) == 16000
    assert resample_audio(scaled, 16000, 16000) is scaled


def test_runtime_rejects_missing_assets_without_downloading(tmp_path: Path) -> None:
    config = Config(data_dir=tmp_path)
    local = LocalVoice(config, lambda update: None)
    assert not VoiceModels.from_config(config).whisper_ready()
    with pytest.raises(VoiceError, match="forge setup --voice-models"):
        local.synthesize("Hi")
    with pytest.raises(VoiceError, match="forge setup --voice-models"):
        local.transcribe(np.zeros(16000, dtype=np.float32))


def test_recognition_retries_unclear_speech_once_but_not_silence(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace
    voice = LocalVoice(Config(data_dir=tmp_path), lambda update: None)
    voice.hotwords = "Open File Manager"
    calls = []
    class Model:
        def transcribe(self, samples, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                row = SimpleNamespace(text="Open thing", avg_logprob=-2.1, compression_ratio=1.0, no_speech_prob=.1)
            else:
                row = SimpleNamespace(text="Open File Manager", avg_logprob=-.2, compression_ratio=1.1, no_speech_prob=.1)
            return iter([row]), SimpleNamespace(language="en", duration_after_vad=.9)
    monkeypatch.setattr(voice, "_stt", lambda: Model())
    assert voice.transcribe(np.ones(16000, dtype=np.float32) * .1) == "Open File Manager"
    assert len(calls) == 2 and calls[1]["hotwords"] is None and voice.last_recognition["retried"]
    calls.clear()
    class SilentModel:
        def transcribe(self, samples, **kwargs):
            calls.append(kwargs)
            return iter([]), SimpleNamespace(language="en", duration_after_vad=0.0)
    monkeypatch.setattr(voice, "_stt", lambda: SilentModel())
    assert voice.transcribe(np.zeros(16000, dtype=np.float32)) == "" and len(calls) == 1


def test_overloaded_microphone_requests_a_retry_without_decoding(tmp_path, monkeypatch):
    voice = LocalVoice(Config(data_dir=tmp_path), lambda _: None)
    def unexpected():
        raise AssertionError("Clipped audio should not be decoded")
    monkeypatch.setattr(voice, "_stt", unexpected)
    assert voice.transcribe(np.ones(16000, dtype=np.float32)) == ""
    assert voice.last_recognition["issue"] == "clipping"


@dataclass
class FakeOutputStream:
    blocks: list[np.ndarray] = field(default_factory=list)

    def __enter__(self) -> FakeOutputStream:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def write(self, block: np.ndarray) -> None:
        self.blocks.append(block.copy())


class FakeSound:
    def __init__(self) -> None:
        self.streams: list[FakeOutputStream] = []

    def OutputStream(self, **kwargs: object) -> FakeOutputStream:
        stream = FakeOutputStream()
        self.streams.append(stream)
        return stream


def test_speaking_subtitles_follow_actual_playback_chunks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    updates: list[VoiceUpdate] = []
    local = LocalVoice(Config(data_dir=tmp_path), updates.append)
    backend = FakeSound()
    local._audio = backend
    spoken: list[str] = []

    def synthesize(text: str) -> tuple[np.ndarray, int]:
        spoken.append(text)
        return np.full(2400, 0.1, dtype=np.float32), 24000

    monkeypatch.setattr(local, "synthesize", synthesize)
    local.speak("First sentence. Second sentence.")
    assert spoken == ["First sentence.", "Second sentence."]
    speaking = [update.subtitle for update in updates if update.state is VoiceState.SPEAKING]
    assert set(speaking) == set(spoken)
    assert updates[-1].state is VoiceState.IDLE
    assert len(backend.streams) == 1 and backend.streams[0].blocks


def test_voice_session_transcript_creates_a_plan_and_speaks_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = Config(data_dir=tmp_path / "data")
    workspace = tmp_path / "project"
    host = FakeHost(completions=['{"steps":[{"id":"s1","title":"Inspect","tool":"status"}]}'])
    service = PlanService(config, router=LLMRouter(host, FakeHost()))
    spoken: list[str] = []

    class Ready:
        def whisper_ready(self) -> bool:
            return True

        def kokoro_ready(self) -> bool:
            return True

    class FakeVoice:
        def __init__(self, config: Config, publish: object) -> None:
            self.models = Ready()

        def record(self) -> np.ndarray:
            return np.ones(1600, dtype=np.float32)

        def transcribe(self, audio: np.ndarray) -> str:
            return "Inspect the workspace"

        def release_recognition(self) -> None:
            return None

        def speak(self, text: str) -> None:
            spoken.append(text)

    answers = iter(["", "yes"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr("forge.voice.session.LocalVoice", FakeVoice)
    assert run_voice_session(service, workspace=workspace, once=True, overlay=False, no_color=True) == 0
    assert service.store.list_plans()[0].goal == "Inspect the workspace"
    assert spoken and "finished" in spoken[0]
