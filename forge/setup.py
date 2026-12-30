"""First-run configuration and explicit model preparation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from forge.config import Config, initialize_data, load_config
from forge.errors import ConfigError


@dataclass(frozen=True, slots=True)
class ModelProfile:
    description: str
    plan: str
    fast: str
    stt: str
    context_tokens: int
    llm_timeout: int
    threads: int
    keep_alive: int

    @property
    def overrides(self) -> dict[str, str]:
        return {
            "FORGE_MODEL_PLAN": self.plan,
            "FORGE_MODEL_FAST": self.fast,
            "FORGE_VOICE_STT_MODEL": self.stt,
            "FORGE_LLM_CONTEXT_TOKENS": str(self.context_tokens),
            "FORGE_LLM_TIMEOUT": str(self.llm_timeout),
            "FORGE_LLM_THREADS": str(self.threads),
            "FORGE_LLM_KEEP_ALIVE_SECONDS": str(self.keep_alive),
        }


PROFILES = {
    "starter": ModelProfile(
        "Default low-resource profile; shared Qwen2.5 Coder 0.5B (about 398 MB of weights).",
        "qwen2.5-coder:0.5b", "qwen2.5-coder:0.5b", "base", 4096, 120, 3, 45,
    ),
    "lightweight": ModelProfile(
        "Recommended for typical 8 GB machines; one shared 3B model (about 1.9 GB of weights).",
        "qwen2.5:3b-instruct", "qwen2.5:3b-instruct", "base", 8192, 300, 4, 45,
    ),
    "tiny": ModelProfile(
        "For lower-memory devices; one 1.5B model (about 1 GB of weights). Complex planning is less reliable.",
        "qwen2.5:1.5b-instruct", "qwen2.5:1.5b-instruct", "tiny", 4096, 240, 3, 30,
    ),
    "balanced": ModelProfile(
        "For machines with more available RAM or GPU memory; stronger 7B planning and separate 3B fast tasks.",
        "qwen2.5:7b-instruct", "qwen2.5:3b-instruct", "base", 16384, 300, 0, 60,
    ),
}


def _default_env(profile: ModelProfile) -> str:
    defaults = asdict(Config())
    values: dict[str, str] = {}
    for name, value in defaults.items():
        if name == "data_dir":
            text = "./data"
        elif isinstance(value, bool):
            text = str(value).lower()
        else:
            text = str(value)
        values[f"FORGE_{name.upper()}"] = text
    values.update(profile.overrides)
    return "# Forge local configuration\n" + "".join(f"{key}={value}\n" for key, value in values.items())


def _update_profile(path: Path, profile: ModelProfile) -> None:
    if path.is_symlink():
        raise ConfigError(f"Cannot replace symlinked configuration {path}")
    text = path.read_text(encoding="utf-8-sig")
    lines: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        match = re.match(r"^\s*(?:export\s+)?(FORGE_[A-Z_]+)\s*=", line)
        if match and match.group(1) in profile.overrides:
            name = match.group(1)
            lines.append(f"{name}={profile.overrides[name]}")
            seen.add(name)
        else:
            lines.append(line)
    lines.extend(f"{name}={value}" for name, value in profile.overrides.items() if name not in seen)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write("\n".join(lines) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def configure_profile(base_dir: Path, profile: ModelProfile, *, update: bool = False) -> str:
    path = base_dir / ".env"
    try:
        if path.exists() or path.is_symlink():
            if update:
                _update_profile(path, profile)
                return "Updated the selected model profile in .env."
            return "Existing .env preserved. Add --apply-profile to change its model selections."
        try:
            with path.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(_default_env(profile))
        except FileExistsError:
            return "Existing .env preserved."
        return "Created .env with the selected model profile."
    except (OSError, UnicodeError) as exc:
        raise ConfigError(f"Cannot prepare {path}: {exc}") from exc


def required_ollama_models(config: Config) -> tuple[str, ...]:
    models = [config.model_plan, config.model_fast] if config.llm_provider == "ollama" else []
    if config.llm_provider == "ollama" and config.model_chat:
        models.append(config.model_chat)
    models.append(config.model_embed)
    return tuple(dict.fromkeys(models))


def pull_models(config: Config) -> None:
    from forge.doctor import _model_check, _ollama_models, fetch_json
    from forge.install_manager import ollama_executable

    connection, available = _ollama_models(config.embedding_url, fetch_json, 4)
    if available is None:
        raise ConfigError(connection.detail)
    missing = [model for model in required_ollama_models(config)
               if not _model_check("Model", model, available, ollama=True).ok]
    if not missing:
        print("All selected Ollama models are already available locally.", flush=True)
        return
    executable = ollama_executable()
    if executable is None:
        raise ConfigError("Ollama is not installed. Install it from https://ollama.com/download first.")
    environment = os.environ.copy()
    environment["OLLAMA_HOST"] = config.embedding_url
    for model in missing:
        try:
            completed = subprocess.run([executable, "pull", model], check=False, env=environment,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except OSError as exc:
            raise ConfigError(f"Cannot run ollama pull {model}: {exc}") from exc
        if completed.returncode:
            raise ConfigError(f"ollama pull {model} failed. Check the configured Ollama server and retry.")


def run_setup(
    profile_name: str = "starter", *, apply_profile: bool = False,
    pull: bool = False, voice_models: bool = False,
    wake_models: bool = False, piper_models: bool = False,
    voice_languages: list[str] | None = None,
    base_dir: Path | None = None,
) -> int:
    profile = PROFILES.get(profile_name)
    if profile is None:
        raise ConfigError(f"Unknown model profile: {profile_name}")
    print(f"Forge setup · {profile_name}", flush=True)
    print(profile.description, flush=True)
    root = base_dir or Path.cwd()
    print(configure_profile(root, profile, update=apply_profile))
    config = load_config(base_dir=root)
    initialize_data(config)
    print("\nEffective Ollama model downloads:")
    for model in required_ollama_models(config):
        print(f"  ollama pull {model}")
    print(f"  Context window: {config.llm_context_tokens} tokens", flush=True)
    print(f"  Model timeout: {config.llm_timeout or config.step_timeout}s; idle unload: {config.llm_keep_alive_seconds}s")
    if pull:
        pull_models(config)
    if voice_models or voice_languages:
        from forge.voice.models import prepare_voice_models

        prepare_voice_models(config, voice_languages)
    if wake_models:
        from forge.voice.models import VoiceModels, prepare_voice_models, prepare_wake_models
        from forge.voice.wake import LEGACY_WAKE_PHRASE
        if config.voice_wake_phrase.casefold() == LEGACY_WAKE_PHRASE.casefold():
            prepare_wake_models(config)
        else:
            if not VoiceModels.from_config(config).whisper_ready():
                prepare_voice_models(config)
            print(f'Wake phrase "{config.voice_wake_phrase}" uses the prepared local speech model.')
    if piper_models:
        from forge.voice.models import prepare_piper_models

        if voice_languages:
            for language in voice_languages:
                prepare_piper_models(config, language)
        else:
            prepare_piper_models(config)
    print("\nOptional natural offline voice and desktop overlay:")
    print('  python -m pip install -e ".[voice,desktop]"')
    print("  forge setup --voice-models")
    print("  forge background")
    print("\nOnce the models are downloaded, check the installation with forge doctor.")
    return 0
