"""One-time downloads for local neural speech models."""

from __future__ import annotations

from dataclasses import dataclass, replace
from importlib.util import find_spec
import os
import shutil
from pathlib import Path
import tempfile

import requests

from forge.config import Config
from forge.errors import VoiceError
from forge.languages import LANGUAGES, piper_filename


_KOKORO_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"
KOKORO_MODEL = "kokoro-v1.0.int8.onnx"
KOKORO_VOICES = "voices-v1.0.bin"
_WHISPER_FILES = ("model.bin", "config.json", "tokenizer.json")
_WAKE_RELEASE = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
WAKE_FILES = ("melspectrogram.onnx", "embedding_model.onnx", "hey_jarvis_v0.1.onnx")
PIPER_VOICE = "en_US-lessac-medium.onnx"
_PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"
RATNA_FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt", "LICENSE-MODEL.md")
_RATNA_BASE = "https://huggingface.co/ampixa/ratna-asr/resolve/main/"


@dataclass(frozen=True, slots=True)
class VoiceModels:
    whisper: Path
    kokoro: Path
    voices: Path
    wake: Path
    piper: Path

    @classmethod
    def from_config(cls, config: Config) -> VoiceModels:
        root = config.voice_dir
        return cls(
            root / f"whisper-{config.voice_stt_model}",
            root / "kokoro" / KOKORO_MODEL,
            root / "kokoro" / KOKORO_VOICES,
            root / "wakeword",
            root / "piper" / piper_filename(config.conversation_language if config.conversation_language in LANGUAGES else "en"),
        )

    def whisper_ready(self) -> bool:
        return all(
            (self.whisper / name).is_file() and (self.whisper / name).stat().st_size > 0
            for name in _WHISPER_FILES
        )

    def kokoro_ready(self) -> bool:
        return all(path.is_file() and path.stat().st_size > 0 for path in (self.kokoro, self.voices))

    def wake_ready(self) -> bool:
        return self.wake_onnx_ready() or find_spec("pyopen_wakeword") is not None

    def wake_onnx_ready(self) -> bool:
        return all((self.wake / name).is_file() and (self.wake / name).stat().st_size > 0 for name in WAKE_FILES)

    def piper_for(self, language: str) -> Path:
        return self.piper.parent / piper_filename(language)

    @property
    def ratna(self) -> Path:
        return self.whisper.parent / "ratna-ne"

    def ratna_ready(self) -> bool:
        return all((self.ratna / name).is_file() and (self.ratna / name).stat().st_size > 0 for name in RATNA_FILES)

    def piper_ready(self, language: str | None = None) -> bool:
        model = self.piper_for(language) if language else self.piper
        paths = (model, model.with_suffix(".onnx.json"))
        return all(path.is_file() and path.stat().st_size > 0 for path in paths)

    def language_ready(self, language: str, engine: str = "auto") -> bool:
        if language == "ne" or engine == "piper":
            return self.piper_ready(language) and (language != "ne" or engine != "kokoro")
        return self.kokoro_ready() or (engine == "auto" and self.piper_ready(language))


def reuse_voice_assets(config: Config, source_data: Path, *, include_piper: bool = False) -> int:
    """Reuse only selected speech-model files from an existing local data store."""
    source = VoiceModels.from_config(replace(config, data_dir=source_data))
    target = VoiceModels.from_config(config)
    source_root = source_data / "voice"
    if source_root.resolve() == config.voice_dir.resolve():
        return 0
    pairs: list[tuple[Path, Path]] = []
    if source.whisper_ready() and not target.whisper_ready():
        names = {*_WHISPER_FILES, "preprocessor_config.json", "vocabulary.txt", "vocabulary.json"}
        pairs.extend((source.whisper / name, target.whisper / name) for name in sorted(names))
    if config.voice_tts_engine != "piper" and source.kokoro_ready():
        pairs.extend(((source.kokoro, target.kokoro), (source.voices, target.voices)))
    if (include_piper or config.voice_tts_engine == "piper") and source.piper_ready():
        pairs.extend(((source.piper, target.piper),
                      (source.piper.with_suffix(".onnx.json"), target.piper.with_suffix(".onnx.json"))))
    if config.voice_wake_phrase.casefold() == "hey jarvis" and source.wake_onnx_ready():
        pairs.extend((source.wake / name, target.wake / name) for name in WAKE_FILES)
    count = 0
    for origin, destination in pairs:
        if (not origin.is_file() or origin.is_symlink() or not origin.resolve().is_relative_to(source_root.resolve())
                or origin.stat().st_size <= 0):
            continue
        if destination.is_symlink() or any(parent.is_symlink() for parent in destination.parents if parent.is_relative_to(config.voice_dir)):
            raise VoiceError("Refusing to copy a model into a linked speech-asset directory")
        if destination.is_file() and destination.stat().st_size > 0:
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary: Path | None = None
        try:
            with origin.open("rb") as incoming, tempfile.NamedTemporaryFile("wb", dir=destination.parent, delete=False) as outgoing:
                temporary = Path(outgoing.name)
                shutil.copyfileobj(incoming, outgoing, length=1024 * 1024)
                outgoing.flush()
                os.fsync(outgoing.fileno())
            os.replace(temporary, destination)
            temporary = None
            count += 1
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    return count


def _download(url: str, destination: Path) -> None:
    if destination.is_file() and destination.stat().st_size > 0:
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        print(f"Downloading {destination.name}…", flush=True)
        with requests.get(url, stream=True, timeout=(15, 120)) as response:
            response.raise_for_status()
            received = 0
            with tempfile.NamedTemporaryFile("wb", dir=destination.parent, delete=False) as handle:
                temporary = Path(handle.name)
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        handle.write(chunk)
                        received += len(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            expected = response.headers.get("Content-Length")
            if received == 0 or (expected and expected.isdecimal() and received != int(expected)):
                raise VoiceError(f"Incomplete download of {destination.name}")
        os.replace(temporary, destination)
        temporary = None
    except (requests.RequestException, OSError) as exc:
        raise VoiceError(f"Cannot download {destination.name}: {exc}") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def prepare_voice_models(config: Config, languages: list[str] | None = None) -> VoiceModels:
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise VoiceError('Install the optional voice dependencies with python -m pip install -e ".[voice]"') from exc
    paths = VoiceModels.from_config(config)
    errors: list[str] = []
    if not paths.whisper_ready():
        paths.whisper.mkdir(parents=True, exist_ok=True)
        print(f"Downloading Whisper {config.voice_stt_model}…", flush=True)
        try:
            snapshot_download(
                f"Systran/faster-whisper-{config.voice_stt_model}",
                local_dir=str(paths.whisper), token=False, max_workers=2,
                allow_patterns=["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"],
            )
        except Exception as exc:
            errors.append(f"Cannot download Whisper model: {exc}")
        if not paths.whisper_ready():
            errors.append(f"Whisper model is incomplete: {paths.whisper}")
    selected = languages or ([config.conversation_language] if config.conversation_language != "auto" else list(LANGUAGES))
    if any(code not in LANGUAGES for code in selected):
        raise VoiceError("Choose one of the seven supported voice languages")
    if config.voice_tts_engine != "piper" and any(code != "ne" for code in selected):
        try:
            _download(_KOKORO_RELEASE + KOKORO_MODEL, paths.kokoro)
            _download(_KOKORO_RELEASE + KOKORO_VOICES, paths.voices)
        except VoiceError as exc:
            errors.append(str(exc))
    for code in selected:
        if code == "ne" or config.voice_tts_engine == "piper":
            try:
                prepare_piper_models(config, code)
            except VoiceError as exc:
                errors.append(str(exc))
        if code == "ne" and config.voice_nepali_recognizer != "whisper":
            try:
                for name in RATNA_FILES:
                    _download(_RATNA_BASE + name, paths.ratna / name)
            except VoiceError as exc:
                errors.append(str(exc))
    if errors:
        raise VoiceError("\n".join(errors))
    print(f"Offline voice models ready in {config.voice_dir}")
    return paths


def prepare_wake_models(config: Config) -> None:
    if find_spec("openwakeword") is None and find_spec("pyopen_wakeword") is not None:
        print("Offline wake-word models are bundled in the pyopen-wakeword package.")
        return
    directory = VoiceModels.from_config(config).wake
    for name in WAKE_FILES:
        _download(_WAKE_RELEASE + name, directory / name)
    print(f"Offline wake-word models ready in {directory}")


def prepare_piper_models(config: Config, language: str | None = None) -> None:
    code = language or (config.conversation_language if config.conversation_language in LANGUAGES else "en")
    if code not in LANGUAGES:
        raise VoiceError("Unsupported Piper voice language")
    path = VoiceModels.from_config(config).piper_for(code)
    base = _PIPER_BASE + LANGUAGES[code].piper_path + "/"
    for destination in (path, path.with_suffix(".onnx.json")):
        _download(base + destination.name, destination)
    try:
        _download(base + "MODEL_CARD", path.with_suffix(".MODEL_CARD"))
    except VoiceError:
        print(f"Voice model card unavailable at {base}MODEL_CARD", flush=True)
    print(f"Offline Piper voice ready in {path.parent}")
