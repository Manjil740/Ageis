"""Shared validation and atomic persistence for the local settings wizard."""

from __future__ import annotations

from dataclasses import asdict, fields
import os
from pathlib import Path
import tempfile

from forge.config import Config, SETTINGS_VERSION, validate_config_values
from forge.errors import ConfigError
from forge.languages import LANGUAGES
from forge.storage import JsonObject, write_json


SECRET_FIELDS = {"ipc_token", "llm_api_key"}


def serializable_config(config: Config, *, redact: bool = False) -> JsonObject:
    result = asdict(config)
    result["data_dir"] = str(config.data_dir)
    if redact:
        for key in SECRET_FIELDS:
            result[key] = ""
    return result


def merge_values(config: Config, values: JsonObject, base_dir: Path) -> Config:
    merged = serializable_config(config)
    for key, value in values.items():
        if key in SECRET_FIELDS and value == "":
            continue
        if key in SECRET_FIELDS and value is None:
            value = ""
        merged[key] = value
    return validate_config_values(merged, base_dir=base_dir)


def _atomic_text(path: Path, text: str) -> None:
    temporary: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def save_configuration(root: Path, config: Config) -> None:
    """Persist validated settings and migrate .env overrides into JSON."""
    path = root / ".env"
    if path.is_symlink() or config.settings_path.is_symlink():
        raise ConfigError("Cannot replace a symlinked settings file")
    keys = {"FORGE_" + item.name.upper() for item in fields(Config)}
    previous = path.read_text(encoding="utf-8-sig").splitlines() if path.is_file() else []
    preserved = [
        line for line in previous
        if line.lstrip().removeprefix("export ").split("=", 1)[0].strip() not in keys
    ]
    # Only the bootstrap location belongs in .env. JSON holds typed settings.
    directory = str(config.data_dir)
    if any(character in directory for character in ('"', "\n", "\r")):
        raise ConfigError("Data directory contains unsupported quote or newline characters")
    config.data_dir.mkdir(parents=True, exist_ok=True)
    data = serializable_config(config)
    data.pop("data_dir")
    write_json(config.settings_path, {**data, "schema_version": SETTINGS_VERSION})
    _atomic_text(path, "\n".join([*preserved, f'FORGE_DATA_DIR="{directory}"']) + "\n")


def settings_fields(config: Config) -> list[JsonObject]:
    values = serializable_config(config, redact=True)
    choices = {
        "llm_provider": ["ollama", "openai_compat"],
        "user_gender": ["unspecified", "male", "female", "nonbinary"],
        "interface_theme": ["system", "light", "dark"],
        "voice_stt_model": ["tiny", "tiny.en", "base", "base.en", "small", "small.en"],
        "voice_tts_engine": ["auto", "kokoro", "piper"],
        "voice_nepali_recognizer": ["auto", "ratna", "whisper"],
        "interface_language": list(LANGUAGES),
        "conversation_language": [*LANGUAGES, "auto"],
        "voice_stt_language": ["preferred", "auto", *LANGUAGES],
        "voice_language": ["auto", "en-us", "en-gb", "hi", "cmn", "es", "fr-fr", "it", "ne"],
    }
    labels = {
        "model_plan": "Planning model", "model_fast": "Fast task model", "model_chat": "Conversation model (blank uses fast task model)", "model_embed": "Memory model",
        "voice_name": "Kokoro voice", "voice_speed_percent": "Speaking speed (%)", "voice_pause_ms": "Sentence pause (ms)", "voice_stt_model": "Speech recognition model",
        "voice_stt_language": "Recognition language",
        "voice_nepali_recognizer": "Nepali speech recognizer",
        "voice_hotwords": "Additional recognition vocabulary (comma-separated)",
        "voice_input_device": "Microphone",
        "voice_output_device": "Speaker",
        "data_dir": "Data location", "llm_url": "Provider endpoint", "llm_api_key": "Provider API key",
        "ipc_token": "IPC token", "voice_end_silence_ms": "End-of-speech delay (ms)",
        "desktop_motion_ms": "Pointer animation duration (ms)",
        "interface_theme": "Appearance",
        "start_with_system": "Launch Forge when you sign in",
        "voice_wake_phrase": "Wake phrase",
        "voice_wake_word": "Listen for my wake phrase while Forge is in the background",
        "user_name": "Your name or nickname", "user_gender": "Gender (optional, for greetings)",
        "assistant_style": "How Forge should speak to you", "assistant_rules": "Personal conversation preferences",
        "startup_greeting": "Greet me when I sign in",
        "voice_microphone_muted": "Microphone muted on startup",
        "app_download_enabled": "Offer trusted application downloads",
        "update_checks": "Check cached application updates in the background",
        "update_check_interval_minutes": "Update check interval (minutes)",
    }
    result: list[JsonObject] = []
    for key, value in values.items():
        group = (
            "Personalization" if key in {"user_name", "user_gender", "assistant_style", "assistant_rules", "startup_greeting"}
            else "Appearance" if key in {"interface_theme", "start_with_system"}
            else "Languages" if key in {"interface_language", "conversation_language"}
            else "Models and resources" if key.startswith(("llm_", "model_", "ollama_", "max_", "step_", "result_"))
            else "Voice and audio" if key.startswith("voice_")
            else "Desktop and research" if key.startswith(("desktop_", "research_", "web_", "update_", "app_download_")) or key == "reduce_motion"
            else "Privacy and storage"
        )
        result.append({
            "key": key, "label": labels.get(key, key.replace("_", " ").capitalize()),
            "group": group, "value": value, "choices": choices.get(key, []),
            "type": "password" if key in SECRET_FIELDS else "checkbox" if type(value) is bool
            else "number" if type(value) is int else "textarea" if key == "assistant_rules" else "text",
            "configured": bool(getattr(config, key)) if key in SECRET_FIELDS else False,
            "locked": "FORGE_" + key.upper() in os.environ,
        })
    return result
