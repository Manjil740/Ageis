"""Typed configuration and data-directory initialization."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from forge.errors import ConfigError, CorruptDataError, StorageError
from forge.languages import LANGUAGES, language_code
from forge.storage import JsonObject, ensure_json, read_json


SETTINGS_VERSION = 1
_ENV_PREFIX = "FORGE_"
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


@dataclass(frozen=True, slots=True)
class Config:
    llm_provider: str = "ollama"
    llm_url: str = "http://localhost:11434"
    llm_context_tokens: int = 8192
    llm_timeout: int = 0
    llm_threads: int = 0
    llm_keep_alive_seconds: int = 60
    model_plan: str = "qwen2.5-coder:0.5b"
    model_fast: str = "qwen2.5-coder:0.5b"
    model_chat: str = ""
    model_embed: str = "nomic-embed-text"
    data_dir: Path = Path("./data")
    max_steps: int = 40
    max_replans: int = 3
    max_tool_calls: int = 200
    max_wall_seconds: int = 1800
    step_timeout: int = 120
    result_chars: int = 4000
    auto_approve_low: bool = True
    parallel_workers: int = 1
    web_enabled: bool = False
    ipc_port: int = 8765
    ipc_token: str = field(default="", repr=False)
    llm_api_key: str = field(default="", repr=False)
    ollama_url: str = "http://localhost:11434"
    interface_language: str = "en"
    interface_theme: str = "system"
    start_with_system: bool = True
    user_name: str = ""
    user_gender: str = "unspecified"
    assistant_style: str = "Friendly, thoughtful and concise"
    assistant_rules: str = ""
    startup_greeting: bool = True
    conversation_language: str = "en"
    voice_stt_model: str = "base"
    voice_name: str = "af_heart"
    voice_speed_percent: int = 106
    voice_pause_ms: int = 120
    voice_language: str = "en-us"
    voice_threads: int = 2
    voice_max_seconds: int = 30
    voice_tts_engine: str = "auto"
    voice_wake_word: bool = True
    voice_wake_phrase: str = "Forge"
    voice_microphone_muted: bool = False
    voice_wake_threshold: int = 60
    reduce_motion: bool = False
    voice_input_device: str = "default"
    voice_output_device: str = "default"
    voice_stt_language: str = "preferred"
    voice_nepali_speaker: int = 0
    voice_nepali_recognizer: str = "auto"
    voice_end_silence_ms: int = 550
    voice_beam_size: int = 3
    voice_keep_loaded: bool = True
    voice_hotwords: str = ""
    desktop_control: bool = True
    desktop_close_owned_apps: bool = False
    desktop_motion_ms: int = 240
    research_enabled: bool = True
    app_download_enabled: bool = True
    research_save_facts: bool = True
    research_max_sources: int = 5
    update_checks: bool = False
    update_check_interval_minutes: int = 60

    @property
    def plans_dir(self) -> Path:
        return self.data_dir / "plans"

    @property
    def memory_dir(self) -> Path:
        return self.data_dir / "memory"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def controls_dir(self) -> Path:
        return self.data_dir / "controls"

    @property
    def voice_dir(self) -> Path:
        return self.data_dir / "voice"

    @property
    def settings_path(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def embedding_url(self) -> str:
        return self.llm_url if self.llm_provider == "ollama" else self.ollama_url


_DEFAULTS = Config()
_CONFIG_NAMES = frozenset(item.name for item in fields(Config))


def _dotenv_value(raw: str) -> str:
    value = raw.strip()
    if value.startswith(('"', "'")):
        quote = value[0]
        end = value.find(quote, 1)
        if end < 0:
            raise ValueError("Unterminated quoted value")
        trailing = value[end + 1 :].strip()
        if trailing and not trailing.startswith("#"):
            raise ValueError("Unexpected text after quoted value")
        return value[1:end]
    if value.startswith("#"):
        return ""
    return re.split(r"\s+#", value, maxsplit=1)[0].rstrip()


def read_dotenv(path: Path) -> dict[str, str]:
    """Read literal KEY=VALUE assignments without changing os.environ."""
    try:
        contents = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError) as exc:
        raise ConfigError(f"Cannot read {path}: {exc}") from exc

    result: dict[str, str] = {}
    for line_number, original in enumerate(contents.splitlines(), start=1):
        line = original.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, raw = line.partition("=")
        key = key.strip()
        if not separator or not _ENV_NAME.fullmatch(key):
            raise ConfigError(f"{path}:{line_number}: expected KEY=VALUE")
        try:
            result[key] = _dotenv_value(raw)
        except ValueError as exc:
            raise ConfigError(f"{path}:{line_number}: {exc}") from exc
    return result


def _resolve_data_dir(value: object, base_dir: Path) -> Path:
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ConfigError("FORGE_DATA_DIR must be a non-empty path")
    try:
        path = Path(value).expanduser()
        return (base_dir / path).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ConfigError(f"Invalid FORGE_DATA_DIR: {exc}") from exc


def _parse_bool(value: object, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off"}:
            return False
    raise ConfigError(f"{name} must be a boolean (true or false)")


def _parse_int(value: object, name: str) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            pass
    raise ConfigError(f"{name} must be an integer")


def _parse_url(value: str, name: str) -> str:
    try:
        parts = urlsplit(value)
        valid = (
            parts.scheme in {"http", "https"}
            and bool(parts.hostname)
            and not any(character.isspace() for character in value)
            and parts.username is None
            and parts.password is None
            and not parts.query
            and not parts.fragment
            and (parts.port is None or 1 <= parts.port <= 65535)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ConfigError(f"{name} must be a valid HTTP or HTTPS base URL")
    return value.rstrip("/")


def _parse_value(name: str, value: object, base_dir: Path) -> object:
    env_name = _ENV_PREFIX + name.upper()
    default = getattr(_DEFAULTS, name)

    if name == "data_dir":
        return _resolve_data_dir(value, base_dir)
    if isinstance(default, bool):
        return _parse_bool(value, env_name)
    if isinstance(default, int):
        number = _parse_int(value, env_name)
        minimum = 0 if name in {
            "max_replans", "llm_timeout", "llm_threads", "llm_keep_alive_seconds", "voice_nepali_speaker",
        } else 1
        if number < minimum:
            raise ConfigError(f"{env_name} must be at least {minimum}")
        if name == "ipc_port" and number > 65535:
            raise ConfigError(f"{env_name} must be between 1 and 65535")
        if name == "parallel_workers" and number > 8:
            raise ConfigError(f"{env_name} must be between 1 and 8")
        if name == "voice_wake_threshold" and number > 100:
            raise ConfigError(f"{env_name} must be between 1 and 100")
        if name == "voice_speed_percent" and not 80 <= number <= 130:
            raise ConfigError(f"{env_name} must be between 80 and 130")
        if name == "voice_pause_ms" and not 60 <= number <= 400:
            raise ConfigError(f"{env_name} must be between 60 and 400")
        if name == "voice_end_silence_ms" and not 250 <= number <= 2500:
            raise ConfigError(f"{env_name} must be between 250 and 2500")
        if name == "voice_beam_size" and number > 5:
            raise ConfigError(f"{env_name} must be between 1 and 5")
        if name == "voice_nepali_speaker" and number > 17:
            raise ConfigError(f"{env_name} must be between 0 and 17")
        if name == "desktop_motion_ms" and not 50 <= number <= 1500:
            raise ConfigError(f"{env_name} must be between 50 and 1500")
        if name == "research_max_sources" and number > 15:
            raise ConfigError(f"{env_name} must be between 1 and 15")
        if name == "update_check_interval_minutes" and not 15 <= number <= 1440:
            raise ConfigError(f"{env_name} must be between 15 and 1440")
        return number
    if not isinstance(value, str):
        raise ConfigError(f"{env_name} must be a string")
    if name in {"ipc_token", "llm_api_key"}:
        return value
    if name in {"user_name", "assistant_style", "assistant_rules", "model_chat"}:
        limit = {"user_name": 80, "assistant_style": 240, "assistant_rules": 2000, "model_chat": 200}[name]
        if len(value) > limit or any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
            raise ConfigError(f"{env_name} must contain at most {limit} characters")
        return value.strip()
    if name == "user_gender":
        gender = value.strip().casefold()
        if gender not in {"unspecified", "male", "female", "nonbinary"}:
            raise ConfigError(f"{env_name} must be unspecified, male, female, or nonbinary")
        return gender
    if name == "voice_hotwords":
        if len(value) > 200 or any(ord(character) < 32 for character in value):
            raise ConfigError(f"{env_name} must contain at most 200 characters of comma-separated names")
        return value.strip()
    if name == "voice_wake_phrase":
        phrase = " ".join(value.split())
        if not re.fullmatch(r"[A-Za-z][A-Za-z ]{2,39}", phrase) or len(phrase.split()) > 5:
            raise ConfigError(f"{env_name} must be a short English phrase of 3–40 letters and spaces")
        return phrase

    normalized = value.strip()
    if not normalized:
        raise ConfigError(f"{env_name} cannot be empty")
    if name in {"llm_url", "ollama_url"}:
        return _parse_url(normalized, env_name)
    if name == "llm_provider":
        normalized = normalized.lower()
        if normalized not in {"ollama", "openai_compat"}:
            raise ConfigError(f"{env_name} must be ollama or openai_compat")
    if name == "voice_stt_model" and normalized not in {"tiny", "tiny.en", "base", "base.en", "small", "small.en"}:
        raise ConfigError(f"{env_name} must be tiny, base, small, or their .en variants")
    if name == "voice_tts_engine" and normalized not in {"auto", "kokoro", "piper"}:
        raise ConfigError(f"{env_name} must be auto, kokoro, or piper")
    if name == "interface_theme" and normalized not in {"system", "light", "dark"}:
        raise ConfigError(f"{env_name} must be system, light, or dark")
    if name == "voice_nepali_recognizer" and normalized not in {"auto", "ratna", "whisper"}:
        raise ConfigError(f"{env_name} must be auto, ratna, or whisper")
    if name in {"interface_language", "conversation_language", "voice_stt_language"}:
        options = set(LANGUAGES)
        if name != "interface_language":
            options.add("auto")
        if name == "voice_stt_language":
            options.add("preferred")
        normalized = normalized.lower()
        if normalized not in options:
            normalized = language_code(normalized) or normalized
        if normalized not in options:
            raise ConfigError(f"{env_name} must be one of {', '.join(sorted(options))}")
    return normalized


def _load_settings(path: Path) -> JsonObject:
    try:
        if not path.exists():
            return {}
        data = read_json(path)
    except (OSError, StorageError) as exc:
        raise ConfigError(f"Cannot load settings: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a JSON object")
    schema_version = data.get("schema_version", SETTINGS_VERSION)
    if type(schema_version) is not int or schema_version != SETTINGS_VERSION:
        raise ConfigError(f"Unsupported settings schema version in {path}: {schema_version!r}")

    unknown = set(data) - _CONFIG_NAMES - {"schema_version"}
    if unknown:
        raise ConfigError(f"Unknown settings in {path}: {', '.join(sorted(unknown))}")
    return data


def load_config(
    *,
    base_dir: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Config:
    """Merge defaults, settings.json, .env, and process environment."""
    root = (base_dir if base_dir is not None else Path.cwd()).resolve()
    dotenv = read_dotenv(root / ".env")
    environment = os.environ if environ is None else environ
    overrides = {**dotenv, **environment}

    bootstrap_dir = _resolve_data_dir(
        overrides.get("FORGE_DATA_DIR", _DEFAULTS.data_dir), root
    )
    settings = _load_settings(bootstrap_dir / "settings.json")

    values: dict[str, object] = {}
    for name in sorted(_CONFIG_NAMES):
        key = _ENV_PREFIX + name.upper()
        raw = overrides.get(key, settings.get(name, getattr(_DEFAULTS, name)))
        values[name] = _parse_value(name, raw, root)
    return Config(**values)


def validate_config_values(values: Mapping[str, object], *, base_dir: Path) -> Config:
    unknown = set(values) - _CONFIG_NAMES
    if unknown:
        raise ConfigError(f"Unknown settings: {', '.join(sorted(unknown))}")
    return Config(**{
        name: _parse_value(name, values.get(name, getattr(_DEFAULTS, name)), base_dir)
        for name in _CONFIG_NAMES
    })


def _initial_settings() -> JsonObject:
    data = asdict(_DEFAULTS)
    # The bootstrap directory is set through FORGE_DATA_DIR or the working directory.
    data.pop("data_dir")
    data["schema_version"] = SETTINGS_VERSION
    return data


def initialize_data(config: Config) -> None:
    """Create missing directories and JSON stores while preserving existing data."""
    directories = (
        config.data_dir,
        config.plans_dir,
        config.memory_dir,
        config.logs_dir,
        config.controls_dir,
    )
    try:
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StorageError(f"Cannot create data directories: {exc}") from exc

    settings = ensure_json(config.settings_path, _initial_settings())
    facts_path = config.memory_dir / "facts.json"
    vectors_path = config.memory_dir / "vectors.json"
    facts = ensure_json(facts_path, {})
    vectors = ensure_json(vectors_path, [])

    if not isinstance(settings, dict):
        raise CorruptDataError(f"{config.settings_path} must contain a JSON object")
    if not isinstance(facts, dict):
        raise CorruptDataError(f"{facts_path} must contain a JSON object")
    if not isinstance(vectors, list):
        raise CorruptDataError(f"{vectors_path} must contain a JSON array")
