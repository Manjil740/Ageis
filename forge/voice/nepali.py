"""Local Ratna (Ampixa Labs) Nepali recognition using Sherpa ONNX."""
from __future__ import annotations

from pathlib import Path
import numpy as np

from forge.errors import VoiceError
from forge.voice.endpoint import RATE, Audio


class RatnaRecognizer:
    """31.96M-parameter, int8 streaming Zipformer; no remote inference."""

    def __init__(self, model: Path, threads: int = 1) -> None:
        self.speech_detected = False
        try:
            import sherpa_onnx
            self.recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
                tokens=str(model / "tokens.txt"), encoder=str(model / "encoder.int8.onnx"),
                decoder=str(model / "decoder.int8.onnx"), joiner=str(model / "joiner.int8.onnx"),
                num_threads=max(1, min(threads, 2)), sample_rate=RATE, feature_dim=80,
                decoding_method="greedy_search", model_type="zipformer2",
            )
        except Exception as exc:
            raise VoiceError(f"Cannot load Ratna (Ampixa Labs). Install the nepali extra and prepare Nepali assets: {exc}") from exc

    def transcribe(self, audio: Audio) -> str:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        self.speech_detected = samples.size >= RATE // 5 and bool(get_speech_timestamps(samples, VadOptions(min_speech_duration_ms=180, speech_pad_ms=150)))
        if not self.speech_detected:
            return ""
        try:
            stream = self.recognizer.create_stream()
            stream.accept_waveform(RATE, samples)
            stream.accept_waveform(RATE, np.zeros(RATE // 2, dtype=np.float32))
            stream.input_finished()
            while self.recognizer.is_ready(stream):
                self.recognizer.decode_stream(stream)
            result = self.recognizer.get_result(stream)
            return str(result if isinstance(result, str) else result.text).strip()
        except Exception as exc:
            raise VoiceError(f"Ratna local recognition failed: {exc}") from exc
