from pathlib import Path
from types import SimpleNamespace

import numpy as np

from forge.app_download import AppDownloader
from forge.config import Config
from forge.voice.endpoint import FRAME_SAMPLES, capture_speech
from forge.voice.local import LocalVoice, repeated_utterance
from forge.voice.wake import wake_command


def test_custom_wake_requires_exact_prefix_and_preserves_command():
    assert wake_command("Forge.", "Forge") == ""
    assert wake_command("Hey Forge, open Calculator.", "Forge") == "open Calculator"
    assert wake_command("I use Forge.", "Forge") is None
    assert wake_command("Forged", "Forge") is None
    assert wake_command("Hello Computer, open Brave", "Hello Computer") == "open Brave"
    assert repeated_utterance("Open Brave, open Brave.") == "Open Brave"
    assert repeated_utterance("Open Brave and open Firefox") is None


def test_idle_capture_does_not_cut_off_late_wake():
    quiet = np.zeros(FRAME_SAMPLES, dtype=np.float32)
    speech = np.ones(FRAME_SAMPLES, dtype=np.float32) * .1
    frames = [quiet] * 250 + [speech] * 24 + [quiet] * 25
    result = capture_speech(frames, lambda frame: float(frame.max() > .05), end_ms=400,
                            max_seconds=2, on_frame=lambda _: None, wait_indefinitely=True)
    assert result is not None and (result > 0).sum() == 24 * FRAME_SAMPLES


def test_recheck_uncertain_english_and_suppress_repetition(tmp_path, monkeypatch):
    voice = LocalVoice(Config(data_dir=tmp_path), lambda _: None)
    voice.hotwords = "Open Brave, Brave, Open Firefox"
    calls = []
    class Model:
        def transcribe(self, samples, **kwargs):
            calls.append(kwargs)
            row = SimpleNamespace(text="Open Brave. Open Brave." if len(calls) == 1 else "Open Brave",
                                  avg_logprob=-.5, compression_ratio=1., no_speech_prob=.1)
            return [row], SimpleNamespace(language="en", duration_after_vad=1.)
    monkeypatch.setattr(voice, "_stt", lambda: Model())
    assert voice.transcribe(np.full(16000, .05, dtype=np.float32)) == "Open Brave"
    assert calls[0]["hotwords"] == "Brave, Firefox" and calls[1]["hotwords"] is None


def test_package_download_requires_two_approvals_and_never_deploys(tmp_path, monkeypatch):
    monkeypatch.setattr("forge.app_download.shutil.which", lambda _: "/usr/bin/flatpak")
    commands, requests = [], []
    def command(argv, timeout):
        commands.append(argv)
        if argv[1] == "remotes":
            return "flathub\thttps://dl.flathub.org/repo/\t"
        if argv[1] == "remote-ls":
            assert argv[-1] == "flathub"
            return "Example App\torg.example.App\tflathub"
        if argv[1] == "install":
            assert "--user" in argv and "--no-deploy" in argv
            return ""
        raise AssertionError(argv)
    def consent(request):
        requests.append(request.tool)
        return request.tool == "app_catalog_search"
    downloader = AppDownloader(Config(data_dir=tmp_path), consent, command=command)
    assert "declined" in downloader.find_and_download("Example App")
    assert requests == ["app_catalog_search", "app_download"]
    assert all(argv[1] != "install" for argv in commands)
    requests.clear()
    downloader.consent = lambda request: requests.append(request.tool) or True
    assert "Downloaded Example App" in downloader.find_and_download("Example App")
    assert requests == ["app_catalog_search", "app_download"]
    assert commands[-1][-1] == "org.example.App"


def test_package_search_denial_and_untrusted_origin(tmp_path, monkeypatch):
    monkeypatch.setattr("forge.app_download.shutil.which", lambda _: "/usr/bin/flatpak")
    commands = []
    remote = ["flathub\thttps://dl.flathub.org/repo/\t"]
    def command(argv, timeout):
        commands.append(argv)
        assert argv[1] == "remotes"
        return remote[0]
    downloader = AppDownloader(Config(data_dir=tmp_path), lambda _: False, command=command)
    assert "declined" in downloader.find_and_download("Example App")
    remote[0] = "flathub\thttps://invalid.example/repo/\t"
    assert "No verified" in downloader.find_and_download("Example App")
    assert len(commands) == 4


def test_settings_can_edit_and_forget_facts(tmp_path, monkeypatch):
    from forge.ui.wizard import Wizard
    from forge.errors import ToolValidationError
    import pytest
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    wizard = Wizard("settings", tmp_path)
    wizard.edit_memory({"action": "save", "key": "favorite_editor", "value": "Vim"})
    assert wizard.memory()["facts"][0]["value"] == "Vim"
    wizard.edit_memory({"action": "save", "key": "favorite_editor", "value": "Kate"})
    assert wizard.memory()["facts"][0]["value"] == "Kate"
    wizard.edit_memory({"action": "forget", "key": "favorite_editor"})
    assert wizard.memory()["facts"] == []
    with pytest.raises(ToolValidationError):
        wizard.edit_memory({"action":"forget", "key":"plan_summary:example"})


def test_managed_desktop_install_creates_console_free_startup(tmp_path, monkeypatch):
    import sys
    import threading
    from forge.install_manager import install_forge, uninstall_forge
    from forge.storage import read_json
    import pytest
    if not sys.platform.startswith("linux"):
        pytest.skip("Linux desktop shortcut test")
    source = tmp_path / "source"
    (source / "forge").mkdir(parents=True)
    (source / "forge" / "__init__.py").write_text("")
    (source / "main.py").write_text("")
    (source / "forge_launch.py").write_text("")
    root = tmp_path / "app"
    config = Config(data_dir=tmp_path / "data", voice_wake_phrase="Computer", voice_wake_word=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    monkeypatch.setattr("forge.install_manager._ensure_venv", lambda *_: (root / ".venv").mkdir(exist_ok=True))
    monkeypatch.setattr("forge.install_manager._run", lambda *_: None)
    started = []
    monkeypatch.setattr("forge.install_manager._start_background", started.append)
    manifest = install_forge(str(root), config, {"voice": True, "desktop": True, "wake": True, "startup": True, "shortcut": True}, lambda _: None, threading.Event(), source=source)
    assert started == [root]
    assert manifest["desktop_background"]
    shortcuts = list(manifest["shortcuts"])
    assert len(shortcuts) == 2
    assert all("Terminal=false" in Path(path).read_text() for path in shortcuts)
    settings = read_json(config.settings_path)
    assert settings["voice_wake_word"] is True and settings["voice_wake_phrase"] == "Computer"
    assert settings["start_with_system"] is True
    uninstall_forge(str(root), delete_data=False, progress=lambda _: None)
    assert all(not Path(path).exists() for path in shortcuts)


def test_done_and_shutdown_keep_applications_open(tmp_path):
    from forge.assistant import Assistant
    from forge.service import PlanService
    from forge.llm.router import LLMRouter
    from tests.fake_host import FakeHost
    service = PlanService(Config(data_dir=tmp_path, desktop_close_owned_apps=True), router=LLMRouter(FakeHost(), FakeHost()))
    assistant = Assistant(service, graphical=False)
    called = []
    assistant.desktop = SimpleNamespace(close_owned=lambda: called.append(True) or (1, 0))
    assert "still available" in assistant.route("Done")
    assistant.close()
    assert not called
    assert "Closed 1" in assistant.route("Close work apps")
    assert called == [True]


def test_brave_recognition_suggests_installed_name():
    from forge.assistant import Assistant
    from forge.desktop import Application
    assistant = Assistant.__new__(Assistant)
    assistant.service = SimpleNamespace(config=Config())
    assistant.language = "en"
    assistant._apps = [Application("Brave Web Browser", "brave.desktop", True), Application("Firefox", "firefox.desktop", True)]
    assert assistant.suggest_spoken_app("Open Braves") == "Open Brave"
