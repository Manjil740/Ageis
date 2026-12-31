"""Loopback-only installer, settings editor and uninstaller web interface."""

from __future__ import annotations

from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from urllib.parse import urlsplit

from forge.config import Config, load_config
from forge.errors import ForgeError, ConfigError
from forge.i18n import CATALOGUES
from forge.languages import LANGUAGES
from forge.install_manager import (
    MANIFEST, SOURCE_ROOT, INSTALL_CHOICES, _ensure_venv, _python, _run, attach_data, data_locations, default_data_dir, default_install_dir, hardware_summary,
    install_forge, uninstall_forge, _manifest, _sync_shortcut,
)
from forge.storage import write_json
from forge.settings import merge_values, save_configuration, settings_fields
from forge.setup import PROFILES, pull_models
from forge.memory.facts import FactStore, SUMMARY_PREFIX, validate_fact_key


_ASSETS = Path(__file__).with_name("wizard_assets")
_CHOICES = INSTALL_CHOICES


class Wizard:
    def __init__(self, mode: str, location: Path | None = None) -> None:
        self.mode = mode
        self.root = (location or (Path.cwd() if mode == "settings" or (Path.cwd() / MANIFEST).is_file()
                                  else default_install_dir())).expanduser().resolve()
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.running = False
        self.messages: list[str] = []
        self.result: dict | None = None
        self.error: str | None = None
        self.worker: threading.Thread | None = None
        self.hardware = hardware_summary()
        self.preview_directory: tempfile.TemporaryDirectory | None = None
        self.preview_audio: bytes | None = None
        self.voice_status: dict = {"running": False, "level": 0.0, "message": "Ready to test audio."}

    def config(self) -> Config:
        if self.mode == "settings" or (self.root / MANIFEST).exists():
            return replace(load_config(base_dir=self.root), interface_language="en", conversation_language="en", voice_stt_language="preferred")
        return replace(Config(), data_dir=default_data_dir(), llm_context_tokens=4096, llm_threads=3,
                       llm_timeout=120, llm_keep_alive_seconds=45)

    def state(self) -> dict:
        with self.lock:
            config = self.config()
            hardware = self.hardware
            fields = [field for field in settings_fields(config) if field["key"] not in {
                "interface_language", "conversation_language", "voice_stt_language", "voice_nepali_recognizer", "voice_nepali_speaker", "desktop_close_owned_apps",
            }]
            if self.mode == "install":
                fields = [field for field in fields if field["key"] != "voice_wake_word"]
            if self.mode != "settings" or not (self.root / MANIFEST).is_file():
                fields = [field for field in fields if field["key"] != "start_with_system"]
            for field in fields:
                if field["key"] == "voice_language":
                    field["choices"] = ["auto", "en-us", "en-gb"]
                    if field["value"] not in field["choices"]:
                        field["value"] = "en-us"
            # The installation wizard also runs before dependencies are installed.
            voice_assets = dict.fromkeys(LANGUAGES, False)
            english_voices = ["af_heart", "af_bella", "af_nicole", "af_sarah", "am_adam", "am_michael", "bf_emma", "bf_isabella", "bm_george", "bm_lewis"]
            try:
                from forge.voice.models import VoiceModels
            except ImportError:
                pass
            else:
                models = VoiceModels.from_config(config)
                try:
                    with zipfile.ZipFile(models.voices) as archive:
                        available = [name.removesuffix(".npy") for name in archive.namelist()
                                     if name.endswith(".npy") and name.startswith(("af_", "am_", "bf_", "bm_"))]
                        if available:
                            english_voices = sorted(available)
                except (OSError, zipfile.BadZipFile):
                    pass
                voice_assets = {code: models.whisper_ready() and models.language_ready(code, config.voice_tts_engine) for code in LANGUAGES}
            for field in fields:
                if field["key"] == "voice_name":
                    field["choices"] = list(dict.fromkeys([*english_voices, str(field["value"])]))
                if field["key"] in {"voice_input_device", "voice_output_device"}:
                    devices = hardware["input_devices" if field["key"] == "voice_input_device" else "output_devices"]
                    if len(devices) > 1:
                        field["choices"] = list(dict.fromkeys([*devices, str(field["value"])]))
            feature_options = {}
            if self.mode == "install" and (self.root / MANIFEST).is_file():
                manifest = _manifest(self.root)
                stored = manifest.get("features", {})
                if isinstance(stored, dict):
                    feature_options = {key: value for key, value in stored.items() if key in _CHOICES and type(value) is bool}
                feature_options.update({"desktop": manifest.get("desktop_background", True) is True,
                                        "wake": config.voice_wake_word if "desktop_background" in manifest else True, "automation": config.desktop_control,
                                        "startup": config.start_with_system})
            feature_options["windows_executable"] = os.name == "nt" and feature_options.get("windows_executable") is True
            return {"mode": self.mode, "root": str(self.root), "fields": fields, "feature_options": feature_options,
                    "windows_executable_available": os.name == "nt",
                    "profiles": {name: {"description": profile.description, "overrides": profile.overrides} for name, profile in PROFILES.items()},
                    "hardware": hardware, "running": self.running,
                    "voice_assets": voice_assets,
                    "data_locations": [item["path"] for item in data_locations(_manifest(self.root))]
                        if self.mode == "uninstall" and (self.root / MANIFEST).is_file() else [],
                    "messages": list(self.messages), "result": self.result, "error": self.error}

    def memory(self) -> dict:
        if self.mode != "settings":
            raise ConfigError("Memory editing is available in Settings")
        facts = FactStore(self.config().memory_dir).all()
        return {"facts": [fact.to_dict() for key, fact in sorted(facts.items()) if not key.startswith(SUMMARY_PREFIX)],
                "plan_summaries": sum(key.startswith(SUMMARY_PREFIX) for key in facts)}

    def edit_memory(self, payload: dict) -> None:
        if self.mode != "settings" or self.running or self.voice_status["running"]:
            raise ConfigError("Memory editing is unavailable during an operation")
        key = payload.get("key")
        validate_fact_key(key)
        from forge.memory.search import VectorStore
        store = FactStore(self.config().memory_dir)
        if payload.get("action") == "forget":
            store.forget(key)
            VectorStore(self.config().memory_dir).forget(key)
        elif payload.get("action") == "save" and "value" in payload:
            store.put(key, payload["value"])
            VectorStore(self.config().memory_dir).forget(key)
        else:
            raise ConfigError("Choose save or forget")

    def progress(self, message: str) -> None:
        with self.lock:
            self.messages.append(message)
            self.messages = self.messages[-100:]

    def start(self, payload: dict) -> None:
        with self.lock:
            if self.running or self.voice_status["running"]:
                raise ConfigError("An operation is already running")
            self.messages, self.result, self.error = [], None, None
            self.cancel.clear()
            self.running = True
        self.worker = threading.Thread(target=self._work, args=(payload,))
        self.worker.start()

    def start_voice_test(self, payload: dict) -> None:
        kind = payload.get("kind")
        settings = payload.get("settings", {})
        allowed = {"preview"} if self.mode == "install" else {"microphone", "speaker", "wake", "download", "models"} if self.mode == "settings" else set()
        if kind not in allowed or not isinstance(settings, dict):
            raise ConfigError("Audio testing is available in the installed settings interface")
        config = merge_values(self.config(), {key: value for key, value in settings.items() if key.startswith(("voice_", "model_")) or key in {"conversation_language", "interface_language", "llm_provider", "ollama_url"}}, self.root)
        with self.lock:
            if self.running or self.voice_status["running"]:
                raise ConfigError("Another operation is already running")
            self.voice_status = {"running": True, "level": 0.0, "message": "Preparing local audio…"}
        threading.Thread(target=self._voice_test_with_hold, args=(kind, replace(config, voice_max_seconds=8)), daemon=True).start()

    def _voice_test_with_hold(self, kind: str, config: Config) -> None:
        managed_audio = (self.mode == "settings" and kind in {"microphone", "speaker", "wake"}
                         and os.environ.get("FORGE_SETTINGS_MANAGED") == "1")
        if managed_audio:
            print("Forge settings audio: on", flush=True)
            # The background process releases its microphone and speaker before this test.
            time.sleep(.65)
        try:
            self._voice_test(kind, config)
        finally:
            if managed_audio:
                print("Forge settings audio: off", flush=True)

    def _preview_voice(self, config: Config) -> None:
        """Build a short WAV from the selected voice, without opening the microphone."""
        if self.preview_directory is None:
            self.preview_directory = tempfile.TemporaryDirectory(prefix="forge-voice-preview-")
        root = Path(self.preview_directory.name)
        self.preview_audio = None
        def progress(message: str) -> None:
            with self.lock:
                self.voice_status["message"] = message
        python = None
        for candidate in dict.fromkeys([_python(self.root), _python(SOURCE_ROOT), Path(sys.executable), _python(root)]):
            if not candidate.is_file():
                continue
            check = "import numpy, kokoro_onnx; import forge.voice.local" + ("; import piper" if config.voice_tts_engine == "piper" else "")
            result = subprocess.run([str(candidate), "-c", check], cwd=SOURCE_ROOT, capture_output=True, timeout=15,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            if result.returncode == 0:
                python = candidate
                break
        if python is None:
            _ensure_venv(root, progress, self.cancel)
            python = _python(root)
            extras = "voice,piper" if config.voice_tts_engine == "piper" else "voice"
            _run([str(python), "-m", "pip", "install", f"{SOURCE_ROOT}[{extras}]"], root, progress, self.cancel)
        from forge.settings import serializable_config
        values = serializable_config(config, redact=True)
        values["data_dir"] = str(root / "assets")
        values["llm_api_key"] = ""
        values["ipc_token"] = ""
        script = """
import json, sys, wave
from pathlib import Path
import numpy as np
from forge.config import Config
from forge.voice.models import VoiceModels, reuse_voice_assets, prepare_piper_models, _download, _KOKORO_RELEASE, KOKORO_MODEL, KOKORO_VOICES
from forge.voice.local import LocalVoice
values = json.load(sys.stdin)
values["data_dir"] = Path(values["data_dir"])
config = Config(**values)
for source in sys.argv[2:]:
    reuse_voice_assets(config, Path(source), include_piper=config.voice_tts_engine == "piper")
models = VoiceModels.from_config(config)
if config.voice_tts_engine == "piper":
    if not models.piper_ready("en"):
        prepare_piper_models(config, "en")
elif not models.kokoro_ready():
    _download(_KOKORO_RELEASE + KOKORO_MODEL, models.kokoro)
    _download(_KOKORO_RELEASE + KOKORO_VOICES, models.voices)
voice = LocalVoice(config, lambda _: None)
samples, rate = voice.synthesize("Hello! It's nice to meet you. This is how I'll sound when we talk.")
with wave.open(sys.argv[1], "wb") as output:
    output.setnchannels(1)
    output.setsampwidth(2)
    output.setframerate(rate)
    output.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
"""
        progress("Preparing and synthesizing your selected voice…")
        output = root / "preview.wav"
        previous_data = load_config(base_dir=SOURCE_ROOT).data_dir
        environment = os.environ.copy()
        for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
            environment.pop(key, None)
        result = subprocess.run([str(python), "-c", script, str(output), str(config.data_dir), str(previous_data)],
                                cwd=SOURCE_ROOT, input=json.dumps(values), text=True, capture_output=True,
                                env=environment, timeout=300, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if result.returncode or not output.is_file():
            raise ConfigError(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "Voice preview could not be prepared.")
        self.preview_audio = output.read_bytes()
        progress("Preview ready. Listen, then choose your preferred voice.")

    def _voice_test(self, kind: str, config: Config) -> None:
        try:
            if kind == "preview":
                self._preview_voice(config)
                return
            if kind == "models":
                if config.llm_provider != "ollama":
                    raise ConfigError("Model preparation is available for local Ollama.")
                with self.lock:
                    self.voice_status["message"] = "Preparing selected Ollama models…"
                pull_models(config)
                with self.lock:
                    self.voice_status["message"] = "Selected models are ready."
                return
            if kind == "download":
                language = config.conversation_language if config.conversation_language != "auto" else config.interface_language
                with self.lock:
                    self.voice_status["message"] = f"Downloading offline voice assets for {LANGUAGES[language].native}…"
                # Keep online preparation isolated from the offline audio runtime.
                environment = os.environ.copy()
                for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
                    environment.pop(name, None)
                values = {"data_dir": str(config.data_dir), "voice_stt_model": config.voice_stt_model,
                          "voice_tts_engine": config.voice_tts_engine, "voice_nepali_recognizer": config.voice_nepali_recognizer,
                          "conversation_language": language}
                script = (
                    "import json, sys; from pathlib import Path; from forge.config import Config; "
                    "from forge.voice.models import prepare_voice_models; values = json.load(sys.stdin); "
                    "values['data_dir'] = Path(values['data_dir']); prepare_voice_models(Config(**values))"
                )
                result = subprocess.run([sys.executable, "-c", script], input=json.dumps(values), text=True,
                                        capture_output=True, env=environment, check=False,
                                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                if result.returncode:
                    raise ConfigError(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "Voice asset preparation failed")
                with self.lock:
                    self.voice_status["message"] = "Offline voice assets ready."
                return
            from forge.voice.local import LocalVoice, MICROPHONE_OVERLOAD

            def publish(update) -> None:
                with self.lock:
                    self.voice_status.update({"level": update.level, "message": update.subtitle or "Finishing audio test…"})

            voice = LocalVoice(config, publish)
            if kind == "speaker":
                selected = config.conversation_language if config.conversation_language != "auto" else config.interface_language
                voice.speak(LANGUAGES[selected].sample)
                message = "Speaker test completed. Confirm that you heard the voice."
            elif kind == "wake":
                voice.prewarm()
                deadline = time.monotonic() + 10
                activation = voice.wait_for_wake_word(lambda: time.monotonic() >= deadline)
                if activation is None:
                    message = f'Wake phrase "{config.voice_wake_phrase}" was not detected. Try again or choose a distinct phrase.'
                else:
                    message = f'Wake phrase "{config.voice_wake_phrase}" detected.'
                    if activation:
                        message += " Inline request recognized: " + activation
            else:
                voice.prewarm()
                audio = voice.record()
                heard = voice.transcribe(audio) if audio is not None else ""
                del audio
                issue = getattr(voice, "last_recognition", {}).get("issue")
                message = "Recognized: " + heard if heard else MICROPHONE_OVERLOAD if issue == "clipping" else "No clear speech recognized. Check the microphone and try again."
            with self.lock:
                self.voice_status["message"] = message
        except (ForgeError, OSError, ImportError, ValueError, subprocess.TimeoutExpired) as exc:
            with self.lock:
                self.voice_status["message"] = str(exc)
        finally:
            with self.lock:
                self.voice_status.update({"running": False, "level": 0.0})

    def _work(self, payload: dict) -> None:
        try:
            location = str(payload.get("root", self.root))
            if self.mode == "uninstall":
                result = uninstall_forge(location, delete_data=payload.get("delete_data") is True,
                                         confirmation=str(payload.get("confirmation", "")),
                                         backup=str(payload.get("backup", "")), progress=self.progress)
            else:
                values = payload.get("settings", {})
                if not isinstance(values, dict):
                    raise ConfigError("Settings must be a JSON object")
                selected_root = Path(location).expanduser().resolve()
                if self.mode == "install" and selected_root != self.root and (selected_root / MANIFEST).is_file():
                    raise ConfigError("Load the selected existing installation before upgrading to preserve its settings.")
                config = merge_values(self.config(), values, selected_root)
                if self.mode == "settings":
                    if (self.root / MANIFEST).is_file():
                        manifest = _manifest(self.root)
                        if config.start_with_system != self.config().start_with_system and "start_with_system" in values:
                            if config.start_with_system and not manifest.get("desktop_background", False):
                                raise ConfigError("Install the desktop option before enabling background startup.")
                            _sync_shortcut(self.root, manifest, startup=True, desired=config.start_with_system, background=True)
                            write_json(self.root / MANIFEST, manifest)
                        attach_data(self.root, manifest, config.data_dir)
                    save_configuration(self.root, config)
                    self.progress("Settings saved. The background assistant reloads changes when idle.")
                    result = {"saved": True}
                else:
                    selected = payload.get("options", {})
                    if not isinstance(selected, dict):
                        raise ConfigError("Installation options must be a JSON object")
                    options = {name: selected.get(name) is True for name in _CHOICES}
                    result = install_forge(location, config, options, self.progress, self.cancel)
                    self.root = Path(location).expanduser().resolve()
            with self.lock:
                self.result = result
        except (ForgeError, OSError, ValueError, TypeError) as exc:
            with self.lock:
                self.error = str(exc)
        finally:
            with self.lock:
                self.running = False


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        return

    def _reply(self, status: int, value: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(value)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        try:
            self.wfile.write(value)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, value: dict) -> None:
        self._reply(status, json.dumps(value, ensure_ascii=True).encode(), "application/json")

    def _authorized(self) -> bool:
        # Random unguessable URL plus same-origin POSTs. Reject DNS rebinding.
        return (
            self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"
            and self.path.startswith(f"/{self.server.token}/")
        )

    def do_GET(self) -> None:
        if not self._authorized():
            self._json(404, {"error": "Not found"})
            return
        route = urlsplit(self.path).path.split("/", 2)[-1]
        files = {"": ("index.html", "text/html; charset=utf-8"), "style.css": ("style.css", "text/css"),
                 "wizard.js": ("wizard.js", "application/javascript")}
        if route == "api/state":
            try:
                self._json(200, self.server.wizard.state())
            except ForgeError as exc:
                self._json(400, {"error": str(exc)})
        elif route == "api/memory":
            try:
                self._json(200, self.server.wizard.memory())
            except ForgeError as exc:
                self._json(400, {"error": str(exc)})
        elif route == "api/voice-preview":
            with self.server.wizard.lock:
                data = self.server.wizard.preview_audio
            if data is None:
                self._json(404, {"error": "No preview is ready"})
            else:
                self._reply(200, data, "audio/wav")
        elif route == "api/voice-test":
            with self.server.wizard.lock:
                self._json(200, dict(self.server.wizard.voice_status))
        elif route == "api/languages":
            self._json(200, {"labels": {"en": "English"}, "catalogues": {"en": CATALOGUES["en"]}})
        elif route in files:
            name, mime = files[route]
            self._reply(200, (_ASSETS / name).read_bytes(), mime)
        else:
            self._json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        origin = f"http://127.0.0.1:{self.server.server_port}"
        if not self._authorized() or self.headers.get("Origin") != origin or self.headers.get("X-Forge-Token") != self.server.token:
            self._json(403, {"error": "Authorization failed"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 100_000:
                raise ConfigError("Invalid request size")
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ConfigError("Invalid request")
            route = self.path.split("/", 2)[-1]
            if route == "api/start":
                self.server.wizard.start(payload)
            elif route == "api/voice-test":
                self.server.wizard.start_voice_test(payload)
            elif route == "api/memory":
                self.server.wizard.edit_memory(payload)
            elif route == "api/cancel":
                self.server.wizard.cancel.set()
            elif route == "api/recheck":
                self.server.wizard.hardware = hardware_summary()
            elif route == "api/inspect":
                if self.server.wizard.running or self.server.wizard.mode not in {"install", "uninstall"}:
                    raise ConfigError("Inspection is unavailable during an operation")
                root = Path(str(payload.get("root", ""))).expanduser().resolve()
                _manifest(root)
                self.server.wizard.root = root
            elif route == "api/close":
                if self.server.wizard.running or self.server.wizard.voice_status["running"]:
                    raise ConfigError("Cancel or finish the current operation before closing")
                self._json(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            else:
                self._json(404, {"error": "Unknown action"})
                return
            self._json(200, {"ok": True})
        except (ValueError, ForgeError) as exc:
            self._json(400, {"error": str(exc)})


def serve_wizard(mode: str, *, location: Path | None = None, open_browser: bool = True) -> int:
    from forge.shield.process import ensure_standard_user
    ensure_standard_user()
    wizard = Wizard(mode, location)
    with ThreadingHTTPServer(("127.0.0.1", 0), _Handler) as server:
        server.wizard = wizard
        server.token = secrets.token_urlsafe(24)
        url = f"http://127.0.0.1:{server.server_port}/{server.token}/"
        print(f"Forge {mode} wizard: {url}", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever(poll_interval=0.25)
        except KeyboardInterrupt:
            wizard.cancel.set()
        if wizard.worker is not None and wizard.worker.is_alive():
            wizard.cancel.set()
            wizard.worker.join(timeout=15)
    if wizard.preview_directory is not None:
        wizard.preview_directory.cleanup()
    return 0
