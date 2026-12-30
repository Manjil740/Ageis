"""Installation and local provider diagnostics."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import importlib
from importlib.util import find_spec
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time
from typing import TypeAlias
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from forge.config import Config, initialize_data
from forge.errors import ForgeError
from forge.storage import JsonObject


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


JsonFetcher: TypeAlias = Callable[[str, float, Mapping[str, str] | None], JsonObject]


def fetch_json(
    url: str, timeout: float, headers: Mapping[str, str] | None = None
) -> JsonObject:
    request = Request(url, headers=dict(headers or {}), method="GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            data = json.load(response)
    except HTTPError as exc:
        raise ValueError(f"HTTP {exc.code} {exc.reason}") from exc
    except (URLError, OSError, ValueError) as exc:
        raise ValueError(str(exc)) from exc
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object in provider response")
    return data


def _python_check() -> CheckResult:
    version_string = ".".join(map(str, sys.version_info[:3]))
    ok = sys.version_info >= (3, 11)
    detail = version_string if ok else f"{version_string}; install Python 3.11 or newer"
    return CheckResult("Python", ok, detail)


def _dependency_check(package: str) -> CheckResult:
    try:
        importlib.import_module(package)
    except Exception as exc:
        return CheckResult(
            package, False, f"{type(exc).__name__}: {exc}; python -m pip install -r requirements.txt"
        )
    try:
        installed = version(package)
    except PackageNotFoundError:
        installed = "importable (distribution metadata unavailable)"
    return CheckResult(package, True, installed)


def _data_check(config: Config) -> CheckResult:
    try:
        initialize_data(config)
        directories: tuple[Path, ...] = (
            config.data_dir,
            config.plans_dir,
            config.memory_dir,
            config.logs_dir,
        config.controls_dir,
        )
        for directory in directories:
            with tempfile.NamedTemporaryFile(dir=directory, prefix=".doctor-") as probe:
                probe.write(b"forge")
                probe.flush()
    except (ForgeError, OSError) as exc:
        return CheckResult("Data directory", False, str(exc))
    return CheckResult("Data directory", True, str(config.data_dir))


def _provider_models(
    *,
    label: str,
    url: str,
    endpoint: str,
    list_key: str,
    model_key: str,
    headers: Mapping[str, str] | None,
    fetch: JsonFetcher,
    timeout: float,
    recovery: str,
) -> tuple[CheckResult, set[str] | None]:
    try:
        response = fetch(f"{url.rstrip('/')}/{endpoint}", timeout, headers)
        models = response.get(list_key)
        if not isinstance(models, list):
            raise ValueError(f"Missing or invalid {list_key!r} array")

        names: set[str] = set()
        for model in models:
            if not isinstance(model, dict):
                raise ValueError("Invalid model entry")
            name = model.get(model_key)
            if model_key == "name" and not name:
                name = model.get("model")
            if not isinstance(name, str) or not name:
                raise ValueError("Model entry has no name")
            names.add(name)
    except (OSError, ValueError) as exc:
        return CheckResult(label, False, f"{url}: {exc}; {recovery}"), None
    return CheckResult(label, True, f"{url} ({len(names)} models)"), names


def _model_check(
    label: str,
    model: str,
    available: set[str] | None,
    *,
    ollama: bool,
) -> CheckResult:
    recovery = f"ollama pull {model}" if ollama else f"configure an available model: {model}"
    if available is None:
        return CheckResult(label, False, f"Cannot inspect {model}; {recovery} after connecting")

    # Ollama's implicit tag is :latest, including models in namespaces.
    def canonical(name: str) -> str:
        return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"

    present = model in available
    if ollama:
        present = canonical(model) in {canonical(name) for name in available}
    if present:
        return CheckResult(label, True, model)
    return CheckResult(label, False, f"{model} is unavailable; {recovery}")


def _ollama_models(
    url: str, fetch: JsonFetcher, timeout: float
) -> tuple[CheckResult, set[str] | None]:
    return _provider_models(
        label="Ollama connection",
        url=url,
        endpoint="api/tags",
        list_key="models",
        model_key="name",
        headers=None,
        fetch=fetch,
        timeout=timeout,
        recovery="start Ollama with ollama serve",
    )


def run_doctor(
    config: Config, *, fetch: JsonFetcher = fetch_json, timeout: float = 3.0
) -> list[CheckResult]:
    checks = [_python_check()]
    checks.extend(_dependency_check(name) for name in ("requests", "numpy", "rich"))
    checks.append(_data_check(config))

    local_provider = config.llm_provider == "ollama"
    if local_provider:
        connection, models = _ollama_models(config.llm_url, fetch, timeout)
        checks.append(connection)
        embedding_models = models
    else:
        headers = (
            {"Authorization": f"Bearer {config.llm_api_key}"} if config.llm_api_key else {}
        )
        connection, models = _provider_models(
            label="OpenAI-compatible connection",
            url=config.llm_url,
            endpoint="models",
            list_key="data",
            model_key="id",
            headers=headers,
            fetch=fetch,
            timeout=timeout,
            recovery="check FORGE_LLM_URL and provider credentials",
        )
        checks.append(connection)
        embedding_connection, embedding_models = _ollama_models(
            config.embedding_url, fetch, timeout
        )
        checks.append(embedding_connection)

    checks.extend(
        [
            _model_check("Planner model", config.model_plan, models, ollama=local_provider),
            _model_check("Fast model", config.model_fast, models, ollama=local_provider),
            *([_model_check("Conversation model", config.model_chat, models, ollama=local_provider)] if config.model_chat else []),
            _model_check("Embedding model", config.model_embed, embedding_models, ollama=True),
        ]
    )
    return checks


def optional_checks(
    config: Config, *, voice: bool = False, desktop: bool = False,
    wake: bool = False, piper: bool = False, automation: bool = False,
) -> list[CheckResult]:
    checks: list[CheckResult] = []
    if voice:
        from forge.voice.models import VoiceModels

        models = VoiceModels.from_config(config)
        nepali = config.conversation_language == "ne"
        if config.conversation_language in {"ne", "auto"} and config.voice_tts_engine == "kokoro":
            checks.append(CheckResult("Nepali speech engine", False, "Choose Auto or Piper for Nepali speech"))
        if config.conversation_language in {"ne", "auto"} and config.voice_nepali_recognizer != "whisper":
            specialized = models.ratna_ready() and find_spec("sherpa_onnx") is not None
            checks.append(CheckResult("Ratna Nepali recognizer", specialized or config.voice_nepali_recognizer == "auto",
                                      "Ratna (Ampixa Labs) local assets ready" if specialized else "Optional: install .[nepali] and run forge setup --voice-language ne"))
        if config.conversation_language == "auto":
            ready = models.piper_ready("ne") and (find_spec("piper_tts") is not None or find_spec("piper") is not None)
            checks.append(CheckResult("Automatic Nepali TTS", ready, "Ready" if ready else "forge setup --voice-language ne"))
        use_fallback = (
            config.voice_tts_engine == "auto" and not (
                models.kokoro_ready() and find_spec("kokoro_onnx") is not None
            ) and models.piper_ready() and (
                find_spec("piper_tts") is not None or find_spec("piper") is not None
            )
        )
        modules = ("faster_whisper", "sounddevice")
        if config.voice_tts_engine != "piper" and not use_fallback and not nepali:
            modules += ("kokoro_onnx",)
        for module in modules:
            available = find_spec(module) is not None
            checks.append(CheckResult(
                module, available,
                "Installed" if available else 'python -m pip install -e ".[voice]"',
            ))
        whisper = models.whisper_ready()
        kokoro = models.kokoro_ready()
        checks.append(CheckResult("Local Whisper assets", whisper, str(models.whisper) if whisper else "forge setup --voice-models"))
        if config.voice_tts_engine != "piper" and not use_fallback and not nepali:
            checks.append(CheckResult("Local Kokoro assets", kokoro, str(models.kokoro) if kokoro else "forge setup --voice-models"))
        wake = wake or config.voice_wake_word
        piper = piper or config.voice_tts_engine == "piper" or use_fallback or nepali
    if wake or piper:
        from forge.voice.models import VoiceModels

        models = VoiceModels.from_config(config)
        if wake:
            from forge.voice.wake import LEGACY_WAKE_PHRASE
            if config.voice_wake_phrase.casefold() == LEGACY_WAKE_PHRASE.casefold():
                official = find_spec("openwakeword") is not None and models.wake_onnx_ready()
                bundled = find_spec("pyopen_wakeword") is not None
                checks.append(CheckResult("Local wake word", official or bundled,
                    "OpenWakeWord assets ready" if official or bundled else 'Install .[wake] and run forge setup --wake-models'))
            else:
                ready = models.whisper_ready() and find_spec("faster_whisper") is not None and find_spec("sounddevice") is not None
                checks.append(CheckResult("Local wake word", ready, f'Custom phrase "{config.voice_wake_phrase}" uses local speech recognition' if ready else "Install .[voice] and run forge setup --voice-models"))
        if piper:
            available = find_spec("piper_tts") is not None or find_spec("piper") is not None
            checks.append(CheckResult("Piper dependency", available, "Installed" if available else 'python -m pip install -e ".[piper]"'))
            ready = models.piper_ready()
            checks.append(CheckResult("Local Piper assets", ready, str(models.piper) if ready else "forge setup --piper-models"))
    if desktop:
        available = find_spec("PySide6") is not None
        if available:
            try:
                from forge.ui.native import prepare_desktop_runtime

                prepare_desktop_runtime()
            except ForgeError as exc:
                checks.append(CheckResult("Desktop overlay", False, str(exc)))
            else:
                checks.append(CheckResult("Desktop overlay", True, "Qt runtime prerequisites available"))
        else:
            checks.append(CheckResult("Desktop overlay", False, 'python -m pip install -e ".[desktop]"'))
    if automation:
        import os
        supported = os.name == "nt" or (sys.platform.startswith("linux") and os.environ.get("XDG_SESSION_TYPE", "").lower() != "wayland")
        available = all(find_spec(name) is not None for name in ("pyautogui" if os.name == "nt" else "Xlib", "rapidocr_onnxruntime", "PIL"))
        checks.append(CheckResult(
            "Desktop control", supported and available,
            "Local input and OCR dependencies available" if supported and available
            else "Requires Windows/X11 and the [automation] extra; Wayland needs a portal-backed input implementation",
        ))
    return checks


def print_checks(checks: Sequence[CheckResult], *, no_color: bool = False) -> None:
    if not no_color:
        try:
            from rich.console import Console
            from rich.table import Table
            from rich.text import Text
        except Exception:
            pass
        else:
            table = Table(title="Forge doctor")
            table.add_column("Check")
            table.add_column("Status")
            table.add_column("Detail")
            for check in checks:
                status = Text("PASS" if check.ok else "FAIL", style="green" if check.ok else "red")
                table.add_row(Text(check.name), status, Text(check.detail))
            Console().print(table)
            return

    width = max([len("Check"), *(len(check.name) for check in checks)])
    print("Forge doctor")
    print(f"{'Check':<{width}}  Status  Detail")
    print(f"{'-' * width}  ------  {'-' * 6}")
    for check in checks:
        status = "PASS" if check.ok else "FAIL"
        print(f"{check.name:<{width}}  {status:<6}  {check.detail}")


def voice_benchmark(config: Config) -> CheckResult:
    """Measure offline synthesis and decoding across distinct synthetic commands."""
    from forge.assistant import app_query
    from forge.voice.local import LocalVoice, resample_audio

    targets = ("File Manager", "Firefox", "Calculator", "Terminal")
    voice = LocalVoice(config, lambda _: None)
    voice.hotwords = ", ".join(targets)
    synthesis: list[float] = []
    recognition: list[float] = []
    correct = 0
    try:
        for target in targets:
            phrase = f"Open {target}."
            started = time.perf_counter()
            samples, rate = voice.synthesize(phrase)
            synthesis.append(time.perf_counter() - started)
            samples = resample_audio(samples, rate, 16000)
            started = time.perf_counter()
            heard = voice.transcribe(samples)
            recognition.append(time.perf_counter() - started)
            recognized = app_query(heard)
            correct += recognized is not None and recognized.casefold() == target.casefold()
    except (ForgeError, ImportError, OSError, ValueError) as exc:
        return CheckResult("Offline voice benchmark", False, str(exc))
    def timings(values: list[float]) -> str:
        warm = values[1:]
        return f"cold {values[0]:.2f}s, warm median {statistics.median(warm):.2f}s, max {max(warm):.2f}s"
    return CheckResult("Offline voice benchmark", correct == len(synthesis),
        f"Synthetic exact commands {correct}/{len(synthesis)}; TTS {timings(synthesis)}; ASR {timings(recognition)}")
