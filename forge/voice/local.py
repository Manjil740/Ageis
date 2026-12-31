"""Low-resource local microphone recognition and Kokoro speech synthesis."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import importlib
import inspect
import logging
import os
import re
import textwrap
import time
from typing import Any

import numpy as np
from numpy.typing import NDArray

from forge.config import Config
from forge.errors import VoiceError
from forge.i18n import tr
from forge.languages import LANGUAGES, conversation_code, language_code, recognition_code, local_app_query
from forge.voice.models import VoiceModels
from forge.voice.endpoint import FRAME_SAMPLES, StreamingVad, capture_speech
from forge.voice.state import VoiceState, VoiceUpdate


Audio = NDArray[np.float32]
VoicePublisher = Callable[[VoiceUpdate], None]
_SAMPLE_RATE = 16000
_START_SILENCE_BLOCKS = 120
_END_SILENCE_BLOCKS = 22
_logger = logging.getLogger(__name__)


def audio_level(samples: Audio) -> float:
    if samples.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float32))))
    return min(1.0, max(0.0, rms * 9.0))


def microphone_overloaded(samples: Audio) -> bool:
    """Strong sustained saturation is unrecoverable after microphone capture."""
    return bool(samples.size and np.mean(np.abs(samples) >= .98) >= .08)


MICROPHONE_OVERLOAD = "Microphone input is overloaded. Lower the microphone gain and speak again."


def resample_audio(samples: Audio, source_rate: int, target_rate: int) -> Audio:
    if source_rate <= 0 or target_rate <= 0:
        raise ValueError("Audio sample rates must be positive")
    if source_rate == target_rate or samples.size == 0:
        return samples
    if source_rate > target_rate and samples.size > 2:
        # A small low-pass FIR avoids aliasing microphone high frequencies.
        radius = min(24, samples.size - 1)
        offsets = np.arange(-radius, radius + 1, dtype=np.float64)
        cutoff = 0.46 * target_rate / source_rate
        kernel = 2 * cutoff * np.sinc(2 * cutoff * offsets) * np.hanning(len(offsets))
        kernel /= kernel.sum()
        samples = np.convolve(np.pad(samples, radius, mode="edge"), kernel, mode="valid").astype(np.float32)
    positions = np.arange(int(round(len(samples) * target_rate / source_rate))) * (source_rate / target_rate)
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


def repeated_utterance(text: str) -> str | None:
    """Collapse only exact immediately repeated phrases of at least two words."""
    words = text.split()
    normalized = [word.strip(".,!?;:").casefold() for word in words]
    for size in range(2, len(words) // 2 + 1):
        if len(words) % size == 0 and normalized == normalized[:size] * (len(words) // size):
            return " ".join(words[:size]).rstrip(",;")
    return None


def utterances(text: str, *, max_chars: int = 160) -> list[str]:
    """Keep subtitles readable while preserving complete sentence prosody when possible."""
    normalized = " ".join(text.split())
    if not normalized:
        return []
    result: list[str] = []
    pending = ""
    for sentence in re.split(r"(?<=[.!?])\s+|(?<=[।॥。！？])\s*", normalized):
        if not sentence:
            continue
        if len(sentence) > max_chars:
            if pending:
                result.append(pending)
                pending = ""
            parts = textwrap.wrap(sentence, width=max_chars, break_long_words=True, break_on_hyphens=False)
            result.extend(parts)
        elif pending and len(pending) + len(sentence) + 1 > max_chars:
            result.append(pending)
            pending = sentence
        else:
            pending = f"{pending} {sentence}".strip()
    if pending:
        result.append(pending)
    return result


def compact_speech_pauses(samples: Audio, rate: int, pause_ms: int = 120) -> Audio:
    """Shorten sustained near-silence while retaining quiet phonemes and natural pauses."""
    frame = max(1, rate // 100)
    count = samples.size // frame
    if count < 8:
        return samples
    levels = np.sqrt(np.mean(samples[:count * frame].reshape(count, frame) ** 2, axis=1))
    threshold = min(.004, max(.001, float(np.max(np.abs(samples))) * .008))
    quiet = levels < threshold
    if np.all(quiet) or not np.any(quiet):
        return samples
    boundaries = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    keep = np.ones(samples.size, dtype=bool)
    for begin, end in boundaries.reshape(-1, 2):
        first, last = int(begin * frame), int(end * frame)
        if begin == 0:
            if end - begin >= 10:
                keep[:max(0, last - rate * 40 // 1000)] = False
        elif end == count:
            if end - begin >= 10:
                keep[min(samples.size, first + rate * 60 // 1000):] = False
        else:
            allowed = rate * (pause_ms + 100) // 1000
            if last - first > allowed + rate * 40 // 1000:
                left = first + allowed // 2
                right = last - (allowed - allowed // 2)
                keep[left:right] = False
    return samples[keep] if not np.all(keep) else samples


def capture_audio(
    blocks: Iterable[Audio],
    max_blocks: int,
    publish: VoicePublisher,
) -> Audio | None:
    """Capture a bounded utterance and stop after sustained speech followed by silence."""
    recorded: list[Audio] = []
    speaking = False
    quiet = 0
    active_blocks = 0
    for index, block in enumerate(blocks):
        if index >= max_blocks:
            break
        samples = np.array(block, dtype=np.float32, copy=True).reshape(-1)
        recorded.append(samples)
        level = audio_level(samples)
        if index % 2 == 0:
            publish(VoiceUpdate(VoiceState.LISTENING, "I'm listening", level))
        if level >= 0.075:
            speaking = True
            active_blocks += 1
            quiet = 0
        else:
            quiet += 1
        if speaking and active_blocks >= 3 and quiet >= _END_SILENCE_BLOCKS:
            break
        if not speaking and quiet >= _START_SILENCE_BLOCKS:
            break
    if not speaking or active_blocks < 3:
        return None
    return np.concatenate(recorded) if recorded else None


class LocalVoice:
    def __init__(self, config: Config, publish: VoicePublisher) -> None:
        self.config = config
        self._publish = publish
        self.models = VoiceModels.from_config(config)
        self._whisper: Any = None
        self._ratna: Any = None
        self._kokoro: Any = None
        self._piper: Any = None
        self._piper_language: str | None = None
        self._wake: Any = None
        self._use_piper_fallback = False
        self._audio: Any = None
        self.hotwords: str | None = None
        self.last_recognition: dict[str, Any] = {}
        self._capture_confirmed = False
        self.start_wait_seconds = 6
        self.language = conversation_code(config.conversation_language, fallback=config.interface_language)
        self._piper_language = self.language

    def publish(self, update: VoiceUpdate) -> None:
        subtitle = tr(self.language, update.subtitle) if update.state is not VoiceState.SPEAKING else update.subtitle
        self._publish(VoiceUpdate(update.state, subtitle, update.level, self.language))

    def set_language(self, language: str) -> None:
        if language in LANGUAGES and language != self.language:
            self.language = language
            self._use_piper_fallback = False

    def _audio_backend(self) -> Any:
        if self._audio is None:
            try:
                self._audio = importlib.import_module("sounddevice")
            except (ImportError, OSError) as exc:
                raise VoiceError(
                    'Install the voice extra and PortAudio (Linux: libportaudio2). '
                    'On Windows, check the microphone and output device settings.'
                ) from exc
        return self._audio

    def prewarm(self) -> None:
        if self.config.voice_keep_loaded:
            if recognition_code(self.config) == "ne" and self._ratna_enabled():
                self._nepali_stt()
            else:
                self._stt()
            if self.language != "ne" and self.config.voice_tts_engine != "piper" and self.models.kokoro_ready():
                try:
                    self._tts()
                except VoiceError:
                    # Explicit synthesis handles the fallback and any user-facing error.
                    pass

    def _offline_environment(self) -> None:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"

    def _stt(self) -> Any:
        if self._whisper is None:
            if self.config.voice_stt_model.endswith(".en") and recognition_code(self.config) != "en":
                raise VoiceError("Select a multilingual Whisper model (tiny, base or small) for automatic or non-English recognition.")
            if not self.models.whisper_ready():
                raise VoiceError("Whisper assets are missing. Run forge setup --voice-models while online.")
            self._offline_environment()
            try:
                from faster_whisper import WhisperModel

                self._whisper = WhisperModel(
                    str(self.models.whisper), device="cpu", compute_type="int8",
                    cpu_threads=min(self.config.voice_threads, os.cpu_count() or 1),
                    num_workers=1, local_files_only=True,
                )
            except Exception as exc:
                raise VoiceError(f"Cannot load local Whisper model: {exc}") from exc
        return self._whisper

    def _ratna_enabled(self) -> bool:
        if self.config.voice_nepali_recognizer == "whisper":
            return False
        if self.models.ratna_ready() and importlib.util.find_spec("sherpa_onnx") is not None:
            return True
        if self.config.voice_nepali_recognizer == "ratna":
            raise VoiceError('Install the [nepali] extra and run forge setup --voice-language ne to prepare Ratna (Ampixa Labs).')
        return False

    def _nepali_stt(self) -> Any:
        if self._ratna is None:
            from forge.voice.nepali import RatnaRecognizer
            self._offline_environment()
            self._ratna = RatnaRecognizer(self.models.ratna, self.config.voice_threads)
        return self._ratna

    def _transcribe_nepali(self, samples: Audio) -> str:
        engine = self._nepali_stt()
        text = engine.transcribe(samples)
        self.last_recognition = {"language": "ne", "engine": "ratna", "retried": False, "speech_detected": engine.speech_detected}
        return text

    def _tts(self) -> Any:
        if self._kokoro is None:
            if not self.models.kokoro_ready():
                raise VoiceError("Kokoro voice assets are missing. Run forge setup --voice-models while online.")
            self._offline_environment()
            try:
                import onnxruntime as ort
                from kokoro_onnx import Kokoro

                if hasattr(ort, "disable_telemetry_events"):
                    ort.disable_telemetry_events()
                options = ort.SessionOptions()
                options.intra_op_num_threads = min(self.config.voice_threads, os.cpu_count() or 1)
                options.inter_op_num_threads = 1
                options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                if hasattr(Kokoro, "from_session"):
                    session = ort.InferenceSession(
                        str(self.models.kokoro), sess_options=options, providers=["CPUExecutionProvider"]
                    )
                    self._kokoro = Kokoro.from_session(session, str(self.models.voices))
                else:
                    self._kokoro = Kokoro(str(self.models.kokoro), str(self.models.voices))
            except Exception as exc:
                raise VoiceError(f"Cannot load local Kokoro model: {exc}") from exc
        return self._kokoro

    def record(self, cancel: Callable[[], bool] | None = None) -> Audio | None:
        self._capture_confirmed = False
        self._offline_environment()
        sound = self._audio_backend()
        try:
            device = self._device("input")
            rate = self._device_rate(sound, _SAMPLE_RATE, "input", device)
            frames = max(1, round(rate * FRAME_SAMPLES / _SAMPLE_RATE))
            max_blocks = max(1, int(self.config.voice_max_seconds * rate / frames) + 1)
            detector = StreamingVad()
            with sound.InputStream(
                samplerate=rate, channels=1, dtype="float32", blocksize=frames, **self._device_args(device),
            ) as stream:
                self.publish(VoiceUpdate(VoiceState.LISTENING, "I'm listening"))

                def blocks() -> Iterable[Audio]:
                    for _ in range(max_blocks):
                        if cancel is not None and cancel():
                            break
                        block, overflowed = stream.read(frames)
                        if overflowed:
                            raise VoiceError("Microphone audio overflowed. Please retry the recording.")
                        yield resample_audio(np.asarray(block, dtype=np.float32).reshape(-1), rate, _SAMPLE_RATE)

                recording = capture_speech(
                    blocks(), detector, end_ms=self.config.voice_end_silence_ms,
                    max_seconds=self.config.voice_max_seconds, start_ms=self.start_wait_seconds * 1000,
                    on_frame=lambda samples: self.publish(VoiceUpdate(VoiceState.LISTENING, "I'm listening", audio_level(samples))),
                )
                if cancel is not None and cancel():
                    return None
                self._capture_confirmed = recording is not None
                return recording
        except Exception as exc:
            if isinstance(exc, VoiceError):
                raise
            raise VoiceError(f"Cannot record from the microphone: {exc}") from exc

    def wait_for_wake_word(self, cancel: Callable[[], bool] | None = None) -> str | None:
        from forge.voice.wake import WAKE_FRAME_SAMPLES, LEGACY_WAKE_PHRASE, WakeDetector

        phrase = self.config.voice_wake_phrase
        if phrase.casefold() != LEGACY_WAKE_PHRASE.casefold():
            return self._wait_for_spoken_wake(phrase, cancel)

        if self._wake is None:
            self._offline_environment()
            self._wake = WakeDetector(self.models, self.config.voice_wake_threshold / 100)
        self._wake.reset()
        sound = self._audio_backend()
        try:
            device = self._device("input")
            rate = self._device_rate(sound, _SAMPLE_RATE, "input", device)
            frames = max(1, round(rate * WAKE_FRAME_SAMPLES / _SAMPLE_RATE))
            self.publish(VoiceUpdate(VoiceState.LISTENING, f'Say "{phrase}" to activate'))
            with sound.InputStream(samplerate=rate, channels=1, dtype="float32", blocksize=frames,
                                   **self._device_args(device)) as stream:
                pending = np.empty(0, dtype=np.int16)
                while True:
                    if cancel is not None and cancel():
                        return None
                    block, overflowed = stream.read(frames)
                    if overflowed:
                        self._wake.reset()
                        pending = np.empty(0, dtype=np.int16)
                        continue
                    audio = resample_audio(np.asarray(block, dtype=np.float32).reshape(-1), rate, _SAMPLE_RATE)
                    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
                    pending = np.concatenate((pending, pcm))
                    while pending.size >= WAKE_FRAME_SAMPLES:
                        frame, pending = pending[:WAKE_FRAME_SAMPLES], pending[WAKE_FRAME_SAMPLES:]
                        if self._wake.predict(frame):
                            return ""
        except Exception as exc:
            if isinstance(exc, VoiceError):
                raise
            raise VoiceError(f"Wake-word listening failed: {exc}") from exc

    def _wake_text(self, samples: Audio, phrase: str) -> str | None:
        from forge.voice.wake import wake_command

        self.last_recognition = {"engine": "wake-whisper", "language": "en"}
        if microphone_overloaded(samples):
            self.last_recognition["issue"] = "clipping"
            return None
        if samples.size < _SAMPLE_RATE // 5:
            return None
        model = self._stt()

        def decode(hints: str | None) -> tuple[str, bool]:
            segments, _ = model.transcribe(samples, language="en", beam_size=min(3, self.config.voice_beam_size), temperature=0.0,
                vad_filter=False, condition_on_previous_text=False, max_new_tokens=48, hotwords=hints)
            rows = list(segments)
            if not rows or any(row.avg_logprob < -1.6 or row.compression_ratio > 2.4 or row.no_speech_prob > .8 for row in rows):
                return "", False
            text = " ".join(row.text.strip() for row in rows if row.text.strip())
            return text, all(row.avg_logprob >= -1.2 for row in rows)

        text, reliable = decode(None)
        command = wake_command(text, phrase)
        if command is not None and reliable:
            return repeated_utterance(command) or command
        # A plausible unprompted utterance may justify one additional decode.
        # The second must contain the exact configured phrase with a reliable score.
        words = re.findall(r"[a-z]+", text.casefold())
        target = re.findall(r"[a-z]+", phrase.casefold())
        greeting = words[0] if words and target and target[0] != "hey" and words[0] in {"hey", "hay", "ay", "pay"} else None
        if greeting:
            words = words[1:]
        if not target or len(words) < len(target):
            return None
        # An explicit longer word such as "forged" or "forget" is not
        # uncertain wake speech. Avoid biasing these into an activation.
        if any(word != expected and word.startswith(expected) for word, expected in zip(words, target)):
            return None
        similarity = SequenceMatcher(None, " ".join(words[:len(target)]), " ".join(target)).ratio()
        short_activation = len(words) == len(target) and samples.size <= _SAMPLE_RATE * 2.5
        if similarity < (.60 if short_activation else .72):
            return None
        hints = ", ".join(filter(None, (phrase, self.hotwords)))[:220]
        retry, reliable = decode(hints)
        if not reliable:
            return None
        command = wake_command(retry, phrase)
        if command is not None:
            return repeated_utterance(command) or command
        # On some accents a preceding "hey" is decoded as "pay" or "hay".
        # Recover only a confirmed wake phrase followed by an explicit request,
        # and only when the unprompted decode had the same greeting ambiguity.
        if greeting in {"hay", "ay", "pay"}:
            alternate = re.match(r"^\s*(?:hay|ay|pay)[\s,]+(.+)$", retry, re.I)
            command = wake_command(alternate[1], phrase) if alternate else None
            if command and re.match(r"^(?:open|launch|start|close|create|build|research|search|what|how|show|tell|calculate)\b", command, re.I):
                return repeated_utterance(command) or command
        return None

    def _wait_for_spoken_wake(self, phrase: str, cancel: Callable[[], bool] | None) -> str | None:
        """Use local speech gating for customizable English wake phrases."""
        self._offline_environment()
        sound = self._audio_backend()
        try:
            device = self._device("input")
            rate = self._device_rate(sound, _SAMPLE_RATE, "input", device)
            frames = max(1, round(rate * FRAME_SAMPLES / _SAMPLE_RATE))
            self.publish(VoiceUpdate(VoiceState.IDLE, f'Say "{phrase}" to activate'))
            overloaded = False
            while cancel is None or not cancel():
                detector = StreamingVad()
                with sound.InputStream(samplerate=rate, channels=1, dtype="float32", blocksize=frames,
                                       **self._device_args(device)) as stream:
                    def blocks() -> Iterable[Audio]:
                        while cancel is None or not cancel():
                            block, overflowed = stream.read(frames)
                            if overflowed:
                                raise VoiceError("Microphone audio overflowed. Retry after checking your input device.")
                            yield resample_audio(np.asarray(block, dtype=np.float32).reshape(-1), rate, _SAMPLE_RATE)
                    recording = capture_speech(blocks(), detector, end_ms=420, max_seconds=7, on_frame=lambda _: None, wait_indefinitely=True)
                if cancel is not None and cancel():
                    return None
                if recording is not None:
                    decode_started = time.monotonic()
                    command = self._wake_text(recording, phrase)
                    _logger.info("wake.decode captured_ms=%.0f elapsed_ms=%.0f matched=%s issue=%s",
                                 recording.size / _SAMPLE_RATE * 1000, (time.monotonic()-decode_started)*1000,
                                 command is not None, self.last_recognition.get("issue","none"))
                    del recording
                    clipping = self.last_recognition.get("issue") == "clipping"
                    if clipping != overloaded:
                        overloaded = clipping
                        self.publish(VoiceUpdate(VoiceState.IDLE, MICROPHONE_OVERLOAD if clipping else f'Say "{phrase}" to activate'))
                    if command is not None and (cancel is None or not cancel()):
                        return command
            return None
        except Exception as exc:
            if isinstance(exc, VoiceError):
                raise
            raise VoiceError(f"Wake-word listening failed: {exc}") from exc

    def _device(self, kind: str) -> str | int | None:
        value = self.config.voice_input_device if kind == "input" else self.config.voice_output_device
        return None if value == "default" else int(value) if value.isdecimal() else value

    @staticmethod
    def _device_args(device: str | int | None) -> dict[str, str | int]:
        return {} if device is None else {"device": device}

    @staticmethod
    def _device_rate(sound: Any, requested: int, kind: str, device: str | int | None = None) -> int:
        checker = getattr(sound, f"check_{kind}_settings", None)
        if checker is None:
            return requested
        try:
            checker(samplerate=requested, channels=1, dtype="float32", **LocalVoice._device_args(device))
            return requested
        except Exception:
            native = int(sound.query_devices(kind=kind, **LocalVoice._device_args(device))["default_samplerate"])
            checker(samplerate=native, channels=1, dtype="float32", **LocalVoice._device_args(device))
            return native

    def transcribe(self, audio: Audio) -> str:
        self.publish(VoiceUpdate(VoiceState.TRANSCRIBING, "Transcribing locally…"))
        try:
            samples = np.asarray(audio, dtype=np.float32).reshape(-1)
            confirmed_capture = self._capture_confirmed
            self._capture_confirmed = False
            if microphone_overloaded(samples):
                self.last_recognition = {"issue": "clipping", "language": self.language}
                self.publish(VoiceUpdate(VoiceState.REVIEWING, MICROPHONE_OVERLOAD))
                return ""
            nepali_primary = None
            if recognition_code(self.config) == "ne" and self._ratna_enabled():
                text = self._transcribe_nepali(samples)
                app = local_app_query(text)
                if (self.config.voice_nepali_recognizer == "ratna" or not (self.last_recognition["speech_detected"] or confirmed_capture)
                        or samples.size > _SAMPLE_RATE * 8 or (app is not None and app.isascii())):
                    return text
                nepali_primary = text
                self.publish(VoiceUpdate(VoiceState.TRANSCRIBING, "Checking unclear speech…"))
            model = self._stt()
            def decode(beam: int, hints: str | None, retry: bool) -> str:
                segments, info = model.transcribe(
                    samples, beam_size=beam, temperature=0.0, max_new_tokens=96,
                    language=recognition_code(self.config),
                    hotwords=hints, vad_filter=not confirmed_capture, condition_on_previous_text=False,
                    vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 200},
                )
                rows = list(segments)
                self.last_recognition = {"language": getattr(info, "language", None), "engine": "whisper",
                    "speech_seconds": getattr(info, "duration_after_vad", 0.0), "retried": retry,
                    "segments": [{"avg_logprob": row.avg_logprob, "compression_ratio": row.compression_ratio,
                                  "no_speech_prob": row.no_speech_prob} for row in rows]}
                if any(row.avg_logprob < -1.5 or row.compression_ratio > 2.4
                       or row.no_speech_prob > 0.8 and row.avg_logprob < -0.8 for row in rows):
                    return ""
                return " ".join(row.text.strip() for row in rows if row.text.strip()).strip()

            hints = self.hotwords
            if recognition_code(self.config) == "en" and hints:
                names = [re.sub(r"^(?:open|launch|start)\s+", "", item.strip(), flags=re.I)
                         for item in hints.split(",")]
                unique_names: list[str] = []
                seen: set[str] = set()
                for name in names:
                    key = name.casefold()
                    if not name or key in seen or key in {"open", "launch", "start"}:
                        continue
                    if len(", ".join([*unique_names, name])) <= 180:
                        unique_names.append(name)
                        seen.add(key)
                hints = ", ".join(unique_names) or None
            text = decode(self.config.voice_beam_size, hints, False)
            first = dict(self.last_recognition)

            def confidence(result):
                scores = [row["avg_logprob"] for row in result["segments"]]
                return sum(scores) / len(scores) if scores else -100.0

            repeated = repeated_utterance(text)
            if nepali_primary is None and (not text or confidence(first) < -.8 or repeated) and .35 <= first["speech_seconds"] <= 8 and samples.size <= _SAMPLE_RATE * 10:
                self.publish(VoiceUpdate(VoiceState.TRANSCRIBING, "Checking unclear speech…"))
                retry = decode(max(3, self.config.voice_beam_size), None, True)
                second = dict(self.last_recognition)
                if retry and not repeated_utterance(retry) and (not text or repeated or confidence(second) > confidence(first)):
                    alternative, text = text, retry
                else:
                    alternative = retry
                    self.last_recognition = first
                self.last_recognition["retried"] = True
                if alternative and alternative != text:
                    self.last_recognition["alternatives"] = [alternative]
            text = repeated_utterance(text) or text
            if nepali_primary is not None:
                self.last_recognition.update({"engine": "ratna+whisper", "language": "ne", "retried": True,
                    "alternatives": [text] if nepali_primary and text and nepali_primary != text else []})
                text = nepali_primary or text
            if text and self.config.conversation_language == "auto":
                detected = language_code(self.last_recognition.get("language"))
                if detected is None:
                    return ""
                self.set_language(detected)
                if detected == "ne" and self.last_recognition["engine"] == "whisper" and self._ratna_enabled():
                    specialized = self._transcribe_nepali(samples)
                    self.last_recognition.update({"engine": "whisper+ratna", "retried": True,
                        "alternatives": [specialized] if specialized and specialized != text else []})
        except Exception as exc:
            if isinstance(exc, VoiceError):
                raise
            raise VoiceError(f"Local speech recognition failed: {exc}") from exc
        return text

    def release_recognition(self) -> None:
        # The planning model is usually the largest resident model. Release
        # Whisper before a potentially long execution on low-memory machines.
        if not self.config.voice_keep_loaded:
            self._whisper = None
            self._ratna = None

    def _synthesize_piper(self, text: str) -> tuple[Audio, int]:
        if self._piper is None or self._piper_language != self.language:
            if not self.models.piper_ready(self.language):
                raise VoiceError(f"Offline {LANGUAGES[self.language].name} voice is missing. Run forge setup --voice-language {self.language} --piper-models while online.")
            self._offline_environment()
            try:
                try:
                    from piper_tts import PiperVoice
                except ImportError:
                    from piper import PiperVoice
                self._piper = PiperVoice.load(str(self.models.piper_for(self.language)))
                self._piper_language = self.language
            except Exception as exc:
                raise VoiceError(f"Cannot load Piper; install the [piper] extra: {exc}") from exc
        try:
            try:
                from piper_tts import SynthesisConfig
            except ImportError:
                from piper import SynthesisConfig
            settings = SynthesisConfig(speaker_id=self.config.voice_nepali_speaker if self.language == "ne" else None,
                                       length_scale=100 / self.config.voice_speed_percent,
                                       sentence_silence=self.config.voice_pause_ms / 1000)
            chunks = list(self._piper.synthesize(text, syn_config=settings))
            if not chunks or any(chunk.sample_rate != chunks[0].sample_rate for chunk in chunks):
                raise VoiceError("Piper returned no audio or inconsistent sample rates")
            samples = np.concatenate([chunk.audio_float_array for chunk in chunks])
            audio, rate = self._validated_audio(samples, chunks[0].sample_rate)
            return compact_speech_pauses(audio, rate, self.config.voice_pause_ms), rate
        except Exception as exc:
            if isinstance(exc, VoiceError):
                raise
            raise VoiceError(f"Piper speech synthesis failed: {exc}") from exc

    @staticmethod
    def _validated_audio(samples: Any, rate: int) -> tuple[Audio, int]:
        audio = np.asarray(samples, dtype=np.float32).reshape(-1)
        if not audio.size or not np.isfinite(audio).all() or rate <= 0:
            raise VoiceError("Voice model returned invalid audio")
        return np.clip(audio, -1, 1), int(rate)

    def synthesize(self, text: str) -> tuple[Audio, int]:
        if not text.strip():
            raise VoiceError("There is no text to speak")
        entry = LANGUAGES[self.language]
        if self.language == "ne" and self.config.voice_tts_engine == "kokoro":
            raise VoiceError("Nepali uses its dedicated offline Piper neural voice. Choose Auto or Piper in voice settings.")
        if self.language == "ne" or self.config.voice_tts_engine == "piper" or self._use_piper_fallback:
            return self._synthesize_piper(text)
        voice = self.config.voice_name
        prefixes = {"en": ("af_", "am_", "bf_", "bm_"), "hi": ("hf_", "hm_"), "zh": ("zf_", "zm_"),
                    "es": ("ef_", "em_"), "fr": ("ff_",), "it": ("if_", "im_")}
        if not voice.startswith(prefixes[self.language]):
            voice = entry.kokoro_voice
        locale = self.config.voice_language if self.language == "en" and self.config.voice_language in {"en-us", "en-gb"} else entry.kokoro_locale
        try:
            create = self._tts().create
            options = {"voice": voice, "speed": self.config.voice_speed_percent / 100, "lang": locale}
            supported = inspect.signature(create).parameters
            if "sentence_pause" in supported:
                options["sentence_pause"] = self.config.voice_pause_ms / 1000
            if "clause_pause" in supported:
                options["clause_pause"] = min(.08, self.config.voice_pause_ms / 2500)
            samples, rate = create(text, **options)
            audio, rate = self._validated_audio(samples, rate)
            return compact_speech_pauses(audio, rate, self.config.voice_pause_ms), rate
        except Exception as exc:
            if self.config.voice_tts_engine == "auto" and self.models.piper_ready(self.language):
                _logger.warning("Kokoro unavailable; using the installed offline Piper voice: %s", exc)
                audio = self._synthesize_piper(text)
                self._use_piper_fallback = True
                self._kokoro = None
                return audio
            if isinstance(exc, VoiceError):
                raise
            raise VoiceError(f"Local voice synthesis failed: {exc}") from exc

    def speak(self, text: str, cancel: Callable[[], bool] | None = None) -> None:
        sound = self._audio_backend()
        try:
            subtitles = utterances(text)
            if not subtitles or cancel is not None and cancel():
                return
            device = self._device("output")
            self.publish(VoiceUpdate(VoiceState.THINKING, "Preparing voice…"))
            samples, rate = self.synthesize(subtitles[0])
            if cancel is not None and cancel():
                return
            output_rate = self._device_rate(sound, rate, "output", device)
            block_size = max(1, output_rate // 20)
            with sound.OutputStream(samplerate=output_rate, channels=1, dtype="float32",
                                    **self._device_args(device)) as stream, ThreadPoolExecutor(max_workers=1) as pool:
                for position, subtitle in enumerate(subtitles):
                    if cancel is not None and cancel():
                        return
                    future = pool.submit(self.synthesize, subtitles[position + 1]) if position + 1 < len(subtitles) else None
                    samples = resample_audio(samples, rate, output_rate)
                    self.publish(VoiceUpdate(VoiceState.SPEAKING, subtitle))
                    for index in range(0, len(samples), block_size):
                        if cancel is not None and cancel():
                            if future is not None:
                                future.cancel()
                            abort = getattr(stream, "abort", None)
                            if abort is not None:
                                abort()
                            return
                        block = samples[index:index + block_size]
                        if index // block_size % 2 == 0:
                            self.publish(VoiceUpdate(VoiceState.SPEAKING, subtitle, audio_level(block)))
                        stream.write(block.reshape(-1, 1))
                    if future is not None:
                        samples, rate = future.result()
        except Exception as exc:
            if isinstance(exc, VoiceError):
                raise
            raise VoiceError(f"Cannot play speech through the output device: {exc}") from exc
        finally:
            self.publish(VoiceUpdate(VoiceState.IDLE))
