"""Streaming local speech activity and low-latency endpoint detection."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable
import math

import numpy as np
from numpy.typing import NDArray


FRAME_SAMPLES = 512
RATE = 16000
Audio = NDArray[np.float32]


class StreamingVad:
    def __init__(self) -> None:
        from faster_whisper.vad import get_vad_model

        self.session = get_vad_model().session
        self.names = {item.name for item in self.session.get_inputs()}
        self.context = np.zeros(64, dtype=np.float32)
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros_like(self.h)
        self.state = np.zeros((2, 1, 128), dtype=np.float32)

    def __call__(self, frame: Audio) -> float:
        samples = np.concatenate((self.context, frame)).reshape(1, -1)
        self.context = frame[-64:].copy()
        if {"h", "c"} <= self.names:
            output, self.h, self.c = self.session.run(None, {"input": samples, "h": self.h, "c": self.c})
        elif {"state", "sr"} <= self.names:
            output, self.state = self.session.run(
                None, {"input": samples, "state": self.state, "sr": np.array(RATE, dtype=np.int64)}
            )
        else:
            raise RuntimeError("Unsupported streaming speech activity model")
        return float(np.asarray(output).reshape(-1)[-1])


def capture_speech(
    frames: Iterable[Audio],
    detect: Callable[[Audio], float],
    *,
    end_ms: int,
    max_seconds: int,
    on_frame: Callable[[Audio], None],
    wait_indefinitely: bool = False,
    start_ms: int = 6000,
) -> Audio | None:
    """Keep short pre-roll and trailing padding, waiting for actual speech."""
    frame_ms = FRAME_SAMPLES * 1000 / RATE
    # Preserve a softly spoken application name before VAD recognizes the verb.
    pre = deque(maxlen=math.ceil(700 / frame_ms))
    max_frames = math.ceil(max_seconds * 1000 / frame_ms)
    start_frames = math.ceil(start_ms / frame_ms)
    end_frames = math.ceil(end_ms / frame_ms)
    tail_frames = math.ceil(200 / frame_ms)
    active = 0
    voiced = 0
    quiet = 0
    recorded: list[Audio] = []
    for index, frame in enumerate(frames):
        if recorded and len(recorded) >= max_frames:
            break
        samples = np.asarray(frame, dtype=np.float32).flatten()
        if samples.size != FRAME_SAMPLES:
            samples = np.pad(samples[:FRAME_SAMPLES], (0, max(0, FRAME_SAMPLES - samples.size)))
        if index % 3 == 0:
            on_frame(samples)
        probability = detect(samples)
        if not recorded:
            pre.append(samples)
            active = active + 1 if probability >= 0.5 else 0
            if active >= 2:
                voiced = active
                recorded.extend(pre)
            elif not wait_indefinitely and index >= min(start_frames, max_frames):
                break
            continue
        recorded.append(samples)
        if probability >= 0.5:
            voiced += 1
        quiet = quiet + 1 if probability < 0.35 else 0
        if quiet >= end_frames:
            trim = max(0, quiet - tail_frames)
            if trim:
                recorded = recorded[:-trim]
            break
    return np.concatenate(recorded) if recorded and voiced >= 4 else None
