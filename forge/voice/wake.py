"""Opt-in local openWakeWord detector with no background recording storage."""

from __future__ import annotations

import re
from typing import Any

import numpy as np
from numpy.typing import NDArray

from forge.errors import VoiceError
from forge.voice.models import VoiceModels, WAKE_FILES


WAKE_PHRASE = "Forge"
LEGACY_WAKE_PHRASE = "Hey Jarvis"
WAKE_FRAME_SAMPLES = 1280


def wake_command(text: str, phrase: str) -> str | None:
    """Return a command only after an exact spoken wake phrase at the start."""
    words = re.findall(r"[A-Za-z0-9]+", phrase)
    if not words:
        return None
    pattern = r"\b" + r"[\s,\-]+".join(re.escape(word) for word in words) + r"\b"
    prefix = r"(?:hey[\s,\-]+)?" if words[0].casefold() != "hey" else ""
    match = re.match(r"^\s*" + prefix + pattern, text, re.I)
    if match is None:
        return None
    return text[match.end():].strip(" \t\r\n,.:;!?-")


class WakeDetector:
    def __init__(self, models: VoiceModels, threshold: float) -> None:
        if not models.wake_ready():
            raise VoiceError("Wake-word assets are missing. Run forge setup --wake-models while online.")
        try:
            self.features: Any = None
            if models.wake_onnx_ready():
                try:
                    from openwakeword.model import Model
                except ImportError:
                    self._load_bundled()
                else:
                    mel, embedding, wake = (models.wake / name for name in WAKE_FILES)
                    self.model = Model(
                        wakeword_models=[str(wake)], inference_framework="onnx",
                        melspec_model_path=str(mel), embedding_model_path=str(embedding),
                    )
            else:
                self._load_bundled()
        except Exception as exc:
            raise VoiceError(f"Cannot load openWakeWord; install the [wake] extra: {exc}") from exc
        self.threshold = threshold

    def _load_bundled(self) -> None:
        from pyopen_wakeword import Model, OpenWakeWord, OpenWakeWordFeatures

        self.model = OpenWakeWord.from_builtin(Model.HEY_JARVIS)
        self.features = OpenWakeWordFeatures.from_builtin()

    def reset(self) -> None:
        self.model.reset()
        if self.features is not None:
            self.features.reset()

    def predict(self, frame: NDArray[np.int16]) -> bool:
        if frame.ndim != 1 or frame.size != WAKE_FRAME_SAMPLES:
            raise VoiceError("Wake-word recognition requires 80 ms mono 16 kHz frames")
        if self.features is not None:
            return any(
                float(score) >= self.threshold
                for feature in self.features.process_streaming(frame.astype("<i2", copy=False).tobytes())
                for score in self.model.process_streaming(feature)
            )
        scores: dict[str, Any] = self.model.predict(frame)
        return any(float(score) >= self.threshold for score in scores.values())
