from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import numpy as np

from forge.config import Config
from forge.errors import LLMConnectionError
from forge.voice.background import BackgroundAssistant
from forge.voice.local import LocalVoice
from forge.voice.state import VoiceState
from forge.planner.control import ControlCommand


def _worker(tmp_path, monkeypatch, **options):
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    notices, updates, confirmed = [], [], []
    worker = BackgroundAssistant(tmp_path, updates.append, lambda text: confirmed.append(text) or text,
                                 lambda _: None, lambda heading, detail: notices.append((heading, detail)))
    worker._config = replace(worker.config, **options)
    return worker, notices, updates, confirmed


def test_manual_voice_works_with_wake_disabled_and_requires_review(tmp_path, monkeypatch):
    worker, notices, _, confirmed = _worker(tmp_path, monkeypatch, voice_wake_word=False)
    calls = []
    class Voice:
        models = SimpleNamespace(whisper_ready=lambda: True, language_ready=lambda *_: False)
        last_recognition = {}
        def prewarm(self):
            calls.append("prewarm")
        def record(self, cancel):
            assert not cancel()
            calls.append("record")
            return np.ones(100)
        def transcribe(self, audio):
            return "What is 17 plus 25?"
        def release_recognition(self):
            pass
    assistant = SimpleNamespace(authorization_pending=False, suggest_spoken_app=lambda _: None,
                                route=lambda request: "42", apps=[])
    worker.notify = lambda heading, detail: (notices.append((heading, detail)), worker.stop.set())
    worker.request_voice()
    worker._serve(None, assistant, Voice())
    assert calls == ["prewarm", "record"]
    assert confirmed == ["What is 17 plus 25?"]
    assert notices == [("Forge", "42")]


def test_settings_hold_blocks_manual_microphone_without_changing_mute(tmp_path, monkeypatch):
    worker, notices, _, _ = _worker(tmp_path, monkeypatch, voice_wake_word=False)
    worker.set_muted(False)
    worker.settings_open.set()
    voice = SimpleNamespace(models=SimpleNamespace(whisper_ready=lambda: True))
    assistant = SimpleNamespace(authorization_pending=False)
    worker.notify = lambda heading, detail: (notices.append((heading, detail)), worker.stop.set())
    worker.request_voice()
    worker._serve(None, assistant, voice)
    assert "Settings" in notices[0][1]
    assert not worker.muted.is_set()
    worker.settings_open.clear()
    assert not worker.muted.is_set()


def test_typed_request_remains_available_with_muted_microphone(tmp_path, monkeypatch):
    worker, notices, _, confirmed = _worker(tmp_path, monkeypatch)
    worker.set_muted(True)
    voice = SimpleNamespace(models=SimpleNamespace(language_ready=lambda *_: False), release_recognition=lambda: None)
    assistant = SimpleNamespace(authorization_pending=False, route=lambda _: "42")
    worker.notify = lambda heading, detail: (notices.append((heading, detail)), worker.stop.set())
    worker.submit("What is 17 plus 25?")
    worker._serve(None, assistant, voice)
    assert notices == [("Forge", "42")] and not confirmed


def test_project_pause_resume_uses_existing_control_store(tmp_path, monkeypatch):
    from forge.service import PlanService
    from forge.llm.router import LLMRouter
    from forge.planner.executor import ControlAction
    from forge.planner.schema import PlanStatus
    from tests.fake_host import FakeHost

    worker, _, _, _ = _worker(tmp_path, monkeypatch)
    service = PlanService(worker.config, router=LLMRouter(FakeHost(), FakeHost()))
    workspace = tmp_path / "project"
    plan = service.create("Create hello.txt containing exactly Hello and verify its content.", workspace)
    worker.active_plan = (service, plan.id)
    assert worker.control_project(ControlCommand.PAUSE)
    assert service.controls.read(plan.id).command is ControlCommand.PAUSE
    assert worker.control_project(ControlCommand.RUN)
    worker.active_plan = None
    stopped = service.stop(plan.id, ControlAction.PAUSE)
    assert stopped.plan.status is PlanStatus.PAUSED
    assistant = SimpleNamespace(authorization_pending=False, consent=lambda _: True)
    result = worker._route_request(service, assistant, "Resume last project")
    assert "finished" in result
    assert (workspace / "hello.txt").read_text() == "Hello"
    assert service.store.load(plan.id).status is PlanStatus.DONE


def test_stop_speaking_aborts_output_without_more_blocks(tmp_path, monkeypatch):
    voice = LocalVoice(Config(data_dir=tmp_path), lambda _: None)
    calls = []
    stopped = Event()
    class Stream:
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def write(self, block):
            calls.append("write")
            stopped.set()
        def abort(self):
            calls.append("abort")
    monkeypatch.setattr(voice, "_audio_backend", lambda: SimpleNamespace(OutputStream=lambda **_: Stream()))
    monkeypatch.setattr(voice, "synthesize", lambda _: (np.ones(16000, dtype=np.float32) * .1, 16000))
    voice.speak("Long response", cancel=stopped.is_set)
    assert calls == ["write", "abort"]


def test_wake_recovers_noisy_greeting_but_still_rejects_unrelated_phrase(tmp_path, monkeypatch):
    voice = LocalVoice(Config(data_dir=tmp_path), lambda _: None)
    transcripts = iter(["Pay for its open braid.", "Pay Forge, Open Brave"])
    class Model:
        def transcribe(self, samples, **kwargs):
            return [SimpleNamespace(text=next(transcripts), avg_logprob=-.5, compression_ratio=1., no_speech_prob=.1)], None
    monkeypatch.setattr(voice, "_stt", lambda: Model())
    audio = np.ones(16000,dtype=np.float32)*.1
    assert voice._wake_text(audio, "Forge") == "Open Brave"
    transcripts = iter(["Please open Calculator"])
    assert voice._wake_text(audio, "Forge") is None


def test_local_model_unavailable_is_not_an_online_research_request(tmp_path, monkeypatch):
    from forge.assistant import Assistant
    from forge.service import PlanService
    from forge.llm.router import LLMRouter
    class Provider:
        def complete(self, *_args, **_kwargs):
            raise LLMConnectionError("offline")
    provider = Provider()
    assistant = Assistant(PlanService(Config(data_dir=tmp_path), router=LLMRouter(provider, provider)), graphical=False)
    monkeypatch.setattr(assistant, "_research", lambda _: (_ for _ in ()).throw(AssertionError("unexpected research")))
    assert "unavailable" in assistant.route("What is a Python iterator?")


def test_local_ollama_start_is_user_level_and_loopback_only(tmp_path, monkeypatch):
    from forge.install_manager import _start_local_ollama
    calls = []
    checks = iter([False, True])
    class Response:
        status = 200
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
    def open_url(*_args, **_kwargs):
        if not next(checks):
            raise OSError("not listening")
        return Response()
    monkeypatch.setattr("forge.install_manager.build_opener", lambda *_: SimpleNamespace(open=open_url))
    monkeypatch.setattr("forge.install_manager.ollama_executable", lambda: "/usr/bin/ollama")
    monkeypatch.setattr("forge.install_manager.subprocess.Popen", lambda command, **kw: calls.append((command,kw)) or SimpleNamespace(poll=lambda: None))
    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0:11434")
    _start_local_ollama(Config(data_dir=tmp_path), lambda _: None, Event())
    assert len(calls) == 1 and calls[0][0] == ["/usr/bin/ollama", "serve"]
    assert calls[0][1]["env"]["OLLAMA_HOST"] == "127.0.0.1:11434"
    _start_local_ollama(Config(data_dir=tmp_path, llm_url="https://example.com"), lambda _: None, Event())
    assert len(calls) == 1


def test_model_preparation_reuses_available_models_and_targets_configured_server(monkeypatch):
    from forge.setup import pull_models
    from forge.doctor import CheckResult
    pulls = []
    config = Config(llm_url="http://127.0.0.1:11435")
    installed = {"qwen2.5-coder:0.5b", "nomic-embed-text:latest"}
    monkeypatch.setattr("forge.doctor._ollama_models", lambda *_: (CheckResult("Ollama", True, "ready"), installed))
    monkeypatch.setattr("forge.install_manager.ollama_executable", lambda: "/usr/bin/ollama")
    monkeypatch.setattr("forge.setup.subprocess.run", lambda command, **kw:
                        pulls.append((command, kw["env"]["OLLAMA_HOST"])) or SimpleNamespace(returncode=0))
    pull_models(config)
    assert not pulls
    installed.remove("nomic-embed-text:latest")
    pull_models(config)
    assert pulls == [(["/usr/bin/ollama", "pull", "nomic-embed-text"], config.llm_url)]


def test_local_speech_asset_reuse_copies_only_selected_assets(tmp_path):
    from forge.voice.models import VoiceModels, reuse_voice_assets
    old_data = tmp_path / "source-data"
    cfg = Config(data_dir=tmp_path / "new-data")
    old = VoiceModels.from_config(replace(cfg, data_dir=old_data))
    old.whisper.mkdir(parents=True)
    for name in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt"):
        (old.whisper / name).write_text("voice fixture")
    old.kokoro.parent.mkdir(parents=True)
    old.kokoro.write_text("voice model fixture")
    old.voices.write_text("voices fixture")
    (old_data / "memory").mkdir()
    (old_data / "memory" / "facts.json").write_text('{"private":"fixture"}')
    assert reuse_voice_assets(cfg, old_data) == 6
    new = VoiceModels.from_config(cfg)
    assert new.whisper_ready() and new.kokoro_ready()
    assert reuse_voice_assets(cfg, old_data) == 0
    assert not cfg.memory_dir.exists()


def test_wake_rejects_explicit_longer_word_and_clears_old_alternatives(tmp_path, monkeypatch):
    voice = LocalVoice(Config(data_dir=tmp_path), lambda _: None)
    voice.last_recognition = {"alternatives": ["Open Firefox"]}
    calls = []
    class Model:
        def transcribe(self, samples, **kwargs):
            calls.append(kwargs)
            return [SimpleNamespace(text="Forged", avg_logprob=-.6, compression_ratio=1., no_speech_prob=.1)], None
    monkeypatch.setattr(voice, "_stt", lambda: Model())
    assert voice._wake_text(np.ones(16000,dtype=np.float32)*.1, "Forge") is None
    assert len(calls) == 1 and "alternatives" not in voice.last_recognition


def test_cancelled_native_approval_stops_only_its_dialog(monkeypatch):
    import subprocess
    from forge.ui import notice
    from forge.shield.consent import ConsentRequest
    from forge.shield.classifier import Risk
    cancelled = Event()
    calls = []
    class Process:
        def poll(self):
            return None if "terminate" not in calls else 0
        def communicate(self, input=None, timeout=None):
            if "terminate" in calls:
                return "", None
            cancelled.set()
            raise subprocess.TimeoutExpired("fixture", timeout)
        def terminate(self):
            calls.append("terminate")
    monkeypatch.setattr(notice, "desktop_available", lambda: True)
    monkeypatch.setattr(notice.subprocess, "Popen", lambda *_args, **_kwargs: Process())
    assert not notice.ask(ConsentRequest(None, "run_tests", Risk.HIGH, {}), cancel=cancelled.is_set)
    assert calls == ["terminate"]


def test_duplicate_launcher_signals_existing_control_panel(tmp_path, monkeypatch):
    import forge_launch
    from forge.storage import FileLock
    monkeypatch.setattr(forge_launch, "__file__", str(tmp_path / "forge_launch.py"))
    with FileLock(tmp_path / ".forge-running.lock", timeout=0):
        assert forge_launch.main() == 0
        assert (tmp_path / ".forge-show").exists()


def test_wake_phrase_settings_test_never_dispatches_command(tmp_path, monkeypatch):
    from forge.ui.wizard import Wizard
    calls = []
    class Voice:
        def __init__(self, config, publish):
            assert config.voice_wake_phrase == "Computer"
        def prewarm(self):
            calls.append("prewarm")
        def wait_for_wake_word(self, cancel):
            assert not cancel()
            calls.append("wake")
            return "Open Calculator"
    monkeypatch.setattr("forge.voice.local.LocalVoice", Voice)
    monkeypatch.setattr("forge.ui.wizard.hardware_summary", lambda: {})
    wizard = Wizard("settings", tmp_path)
    wizard._voice_test("wake", Config(data_dir=tmp_path / "data", voice_wake_phrase="Computer"))
    assert calls == ["prewarm", "wake"]
    assert wizard.voice_status["message"] == 'Wake phrase "Computer" detected. Inline request recognized: Open Calculator'
    assert not wizard.voice_status["running"]


def test_venv_bootstrap_can_reuse_checkout_pip_when_system_python_lacks_it(tmp_path, monkeypatch):
    import sys
    from forge.install_manager import _ensure_venv, _python
    from forge.errors import ConfigError
    root, source = tmp_path / "app", tmp_path / "source"
    system = tmp_path / "system-python"
    system.touch()
    checkout_python = _python(source)
    checkout_python.parent.mkdir(parents=True)
    checkout_python.touch()
    monkeypatch.setattr("forge.install_manager.sys.executable", str(system))
    commands = []
    def run(command, *_):
        commands.append(command)
        if command[1:3] == ["-m", "venv"] and "--without-pip" not in command:
            raise ConfigError("ensurepip unavailable")
        if command == [str(system), "-m", "pip", "--version"]:
            raise ConfigError("pip missing")
    monkeypatch.setattr("forge.install_manager._run", run)
    _ensure_venv(root, lambda _: None, Event(), source)
    assert [str(checkout_python), "-m", "pip", "--python", str(_python(root)), "install", "pip"] in commands
