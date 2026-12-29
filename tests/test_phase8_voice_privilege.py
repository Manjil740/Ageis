from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

from forge.config import Config
from forge.privilege import AdministrativeRequest
from forge.shield.consent import ConsentManager
from forge.tools.registry import build_registry
from forge.tools.types import ToolContext
from forge.voice.endpoint import FRAME_SAMPLES, capture_speech
from tests.test_shield import RecordingPrompt


def test_streaming_endpoint_trims_silence_and_skips_nonspeech():
    quiet = np.zeros(FRAME_SAMPLES, dtype=np.float32)
    talk = np.ones(FRAME_SAMPLES, dtype=np.float32) * .2
    detector = lambda frame: float(np.max(frame) > .1)
    output = capture_speech([quiet]*30 + [talk]*8 + [quiet]*40, detector,
                            end_ms=550,max_seconds=10,on_frame=lambda _: None)
    assert output is not None and len(output) < 40 * FRAME_SAMPLES
    assert capture_speech([quiet]*200,detector,end_ms=550,max_seconds=10,on_frame=lambda _: None) is None


def test_privilege_request_is_exact_user_handoff():
    request = AdministrativeRequest("flatpak update --system org.example.App", "An update is available", "Example")
    assert "declined" in request.ask(lambda _: False)
    prompt = RecordingPrompt(True)
    handoffs = []
    result = request.ask(prompt, on_handoff=lambda: handoffs.append(True))
    assert "Please perform" in result and "flatpak update --system" in result
    assert prompt.requests[0].risk.value == "high"
    assert set(prompt.requests[0].arguments) == {"application", "action"}
    assert handoffs == [True]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux no-new-privileges")
def test_ai_child_process_cannot_gain_new_privileges(tmp_path: Path):
    config = Config(data_dir=tmp_path / "data")
    result = build_registry().dispatch("execute_command", {
        "command": [sys.executable, "-c", "print(next(x for x in open('/proc/self/status') if x.startswith('NoNewPrivs:')))"]
    }, ToolContext(tmp_path, config), consent=ConsentManager(config, prompt=RecordingPrompt(True)))
    assert result.ok and "NoNewPrivs:\t1" in result.data["stdout"]
