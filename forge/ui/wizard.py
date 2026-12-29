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
import threading
import webbrowser
from urllib.parse import urlsplit

from forge.config import Config, load_config
from forge.errors import ForgeError, ConfigError
from forge.i18n import CATALOGUES
from forge.languages import LANGUAGES
from forge.install_manager import (
    MANIFEST, attach_data, data_locations, default_data_dir, default_install_dir, hardware_summary,
    install_forge, uninstall_forge, _manifest,
)
from forge.settings import merge_values, save_configuration, settings_fields
from forge.setup import PROFILES


_ASSETS = Path(__file__).with_name("wizard_assets")
_CHOICES = ("voice", "desktop", "automation", "wake", "piper", "pull_models", "download_voice", "shortcut", "startup")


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
                "interface_language", "conversation_language", "voice_stt_language", "voice_nepali_recognizer", "voice_nepali_speaker",
            }]
            for field in fields:
                if field["key"] == "voice_language":
                    field["choices"] = ["auto", "en-us", "en-gb"]
                    if field["value"] not in field["choices"]:
                        field["value"] = "en-us"
            # The installation wizard also runs before dependencies are installed.
            voice_assets = dict.fromkeys(LANGUAGES, False)
            try:
                from forge.voice.models import VoiceModels
            except ImportError:
                pass
            else:
                models = VoiceModels.from_config(config)
                voice_assets = {code: models.whisper_ready() and models.language_ready(code, config.voice_tts_engine) for code in LANGUAGES}
            for field in fields:
                if field["key"] in {"voice_input_device", "voice_output_device"}:
                    devices = hardware["input_devices" if field["key"] == "voice_input_device" else "output_devices"]
                    if len(devices) > 1:
                        field["choices"] = list(dict.fromkeys([*devices, str(field["value"])]))
            return {"mode": self.mode, "root": str(self.root), "fields": fields,
                    "profiles": {name: {"description": profile.description, "overrides": profile.overrides} for name, profile in PROFILES.items()},
                    "hardware": hardware, "running": self.running,
                    "voice_assets": voice_assets,
                    "data_locations": [item["path"] for item in data_locations(_manifest(self.root))]
                        if self.mode == "uninstall" and (self.root / MANIFEST).is_file() else [],
                    "messages": list(self.messages), "result": self.result, "error": self.error}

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
        if self.mode != "settings" or kind not in {"microphone", "speaker", "download"} or not isinstance(settings, dict):
            raise ConfigError("Audio testing is available in the installed settings interface")
        config = merge_values(self.config(), {key: value for key, value in settings.items() if key.startswith("voice_") or key in {"conversation_language", "interface_language"}}, self.root)
        with self.lock:
            if self.running or self.voice_status["running"]:
                raise ConfigError("Another operation is already running")
            self.voice_status = {"running": True, "level": 0.0, "message": "Preparing local audio…"}
        threading.Thread(target=self._voice_test, args=(kind, replace(config, voice_max_seconds=8)), daemon=True).start()

    def _voice_test(self, kind: str, config: Config) -> None:
        try:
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
                                        capture_output=True, env=environment, check=False)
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
            else:
                voice.prewarm()
                audio = voice.record()
                heard = voice.transcribe(audio) if audio is not None else ""
                del audio
                issue = getattr(voice, "last_recognition", {}).get("issue")
                message = "Recognized: " + heard if heard else MICROPHONE_OVERLOAD if issue == "clipping" else "No clear speech recognized. Check the microphone and try again."
            with self.lock:
                self.voice_status["message"] = message
        except (ForgeError, OSError, ImportError, ValueError) as exc:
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
                config = merge_values(self.config(), values, Path(location).expanduser().resolve())
                if self.mode == "settings":
                    if (self.root / MANIFEST).is_file():
                        manifest = _manifest(self.root)
                        attach_data(self.root, manifest, config.data_dir)
                    save_configuration(self.root, config)
                    self.progress("Settings saved. Restart open Forge sessions to apply them.")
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
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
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
            elif route == "api/cancel":
                self.server.wizard.cancel.set()
            elif route == "api/recheck":
                self.server.wizard.hardware = hardware_summary()
            elif route == "api/inspect":
                if self.server.wizard.running or self.server.wizard.mode != "uninstall":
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
    return 0
