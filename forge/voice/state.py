"""Voice state messages passed to the desktop indicator."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import math

from forge.storage import JsonObject, JsonValue


class VoiceState(StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    REVIEWING = "reviewing"
    THINKING = "thinking"
    SPEAKING = "speaking"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class VoiceUpdate:
    state: VoiceState
    subtitle: str = ""
    level: float = 0.0
    language: str = "en"

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", VoiceState(self.state))
        if not isinstance(self.subtitle, str):
            raise ValueError("Voice subtitle must be text")
        if not math.isfinite(self.level):
            raise ValueError("Voice level must be finite")
        object.__setattr__(self, "level", min(1.0, max(0.0, float(self.level))))

    def to_dict(self) -> JsonObject:
        state = {"state": self.state.value, "subtitle": self.subtitle, "level": self.level}
        if self.language != "en":
            state["language"] = self.language
        return state

    @classmethod
    def from_json(cls, value: JsonValue) -> VoiceUpdate:
        if not isinstance(value, dict) or set(value) - {"state", "subtitle", "level", "language"}:
            raise ValueError("Invalid voice state message")
        state = value.get("state")
        subtitle = value.get("subtitle", "")
        level = value.get("level", 0.0)
        if not isinstance(state, str) or not isinstance(subtitle, str) or type(level) not in (int, float):
            raise ValueError("Invalid voice state fields")
        language = value.get("language", "en")
        if not isinstance(language, str):
            raise ValueError("Invalid voice language")
        return cls(VoiceState(state), subtitle, float(level), language)
