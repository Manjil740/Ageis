from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import threading
import time

import pytest

from forge.config import Config, load_config
from forge.errors import ConfigError
from forge.install_manager import MANIFEST, attach_data, install_forge, uninstall_forge
from forge.settings import merge_values, save_configuration, settings_fields
from forge.storage import read_json
from forge.ui.wizard import Wizard


def test_settings_apply_over_env_preserve_secrets_and_validate(tmp_path: Path) -> None:
    root = tmp_path / "source"
    root.mkdir()
    (root / ".env").write_text("FORGE_MODEL_PLAN=old\nFORGE_LLM_API_KEY=secret\nOTHER_KEY=untouched\n")
    current = load_config(base_dir=root, environ={})
    values = merge_values(current, {"model_plan": "new", "llm_api_key": "", "voice_end_silence_ms": 600}, root)
    save_configuration(root, values)
    updated = load_config(base_dir=root, environ={})
    assert updated.model_plan == "new" and updated.llm_api_key == "secret"
    assert updated.voice_end_silence_ms == 600
    assert "OTHER_KEY=untouched" in (root / ".env").read_text()
    assert "secret" not in (root / ".env").read_text()
    assert next(field for field in settings_fields(updated) if field["key"] == "llm_api_key")["value"] == ""
    cleared = merge_values(updated, {"llm_api_key": None}, root)
    assert cleared.llm_api_key == ""
    with pytest.raises(ConfigError):
        merge_values(updated, {"parallel_workers": 99}, root)


def test_install_remove_keep_and_reinstall_then_delete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "source"
    (source / "forge").mkdir(parents=True)
    (source / "forge" / "__init__.py").write_text("# test")
    (source / "main.py").write_text("# test")
    root, data = tmp_path / "app", tmp_path / "data"
    config = replace(Config(), data_dir=data)
    commands = []
    monkeypatch.setattr("forge.install_manager._ensure_venv", lambda root, *_: (root / ".venv").mkdir(exist_ok=True))
    monkeypatch.setattr("forge.install_manager._run", lambda command, *_: commands.append(command))
    messages = []
    manifest = install_forge(str(root), config, {"voice": True}, messages.append, threading.Event(), source=source)
    assert manifest["status"] == "installed"
    assert root.exists() and (root / "forge" / "__init__.py").exists()
    assert read_json(data / "settings.json")["model_plan"] == "qwen2.5-coder:0.5b"
    assert any("[voice]" in command[-1] for command in commands)
    (data / "memory" / "learned.txt").write_text("keep this")
    (root / "workspaces").mkdir()
    (root / "workspaces" / "project.py").write_text("user project")
    # Verify uninstall does not touch untracked workspace artifacts.
    removed = uninstall_forge(str(root), delete_data=False, progress=messages.append)
    assert removed["data_kept"] and (data / "memory" / "learned.txt").exists()
    assert (root / "workspaces" / "project.py").exists()
    assert not (root / MANIFEST).exists()
    other = root
    install_forge(str(other), config, {}, messages.append, threading.Event(), source=source)
    with pytest.raises(ConfigError, match="Type DELETE"):
        uninstall_forge(str(other), delete_data=True, progress=messages.append)
    backup = tmp_path / "backup.zip"
    uninstall_forge(str(other), delete_data=True, confirmation="DELETE", backup=str(backup), progress=messages.append)
    assert backup.exists() and not (data / "memory").exists()
    assert (root / "workspaces" / "project.py").exists()


def test_install_refuses_unmanaged_directory(tmp_path: Path) -> None:
    root = tmp_path / "existing"
    root.mkdir()
    (root / "my-file").write_text("keep")
    with pytest.raises(ConfigError, match="empty"):
        install_forge(str(root), replace(Config(), data_dir=tmp_path / "data"), {},
                      lambda _: None, threading.Event())
    assert (root / "my-file").read_text() == "keep"


def test_attach_data_refuses_unmanaged_personal_directory(tmp_path: Path) -> None:
    data = tmp_path / "personal"
    (data / "memory").mkdir(parents=True)
    (data / "memory" / "journal.txt").write_text("personal document")
    with pytest.raises(ConfigError, match="dedicated data directory"):
        attach_data(tmp_path / "app", {}, data)
    assert (data / "memory" / "journal.txt").read_text() == "personal document"
    assert not (data / ".forge-data.json").exists()


def test_settings_audio_test_is_explicit_and_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("forge.ui.wizard.hardware_summary", lambda: {})
    calls = []
    class TestVoice:
        def __init__(self, config, publish):
            calls.append((config.voice_input_device, config.voice_max_seconds))
        def prewarm(self):
            pass
        def record(self):
            return object()
        def transcribe(self, audio):
            return "Open Calculator"
    monkeypatch.setattr("forge.voice.local.LocalVoice", TestVoice)
    wizard = Wizard("settings", tmp_path)
    assert calls == []
    wizard.start_voice_test({"kind": "microphone", "settings": {"voice_input_device": "test microphone", "voice_max_seconds": 30}})
    deadline = time.monotonic() + 2
    while wizard.voice_status["running"] and time.monotonic() < deadline:
        time.sleep(.01)
    assert not wizard.voice_status["running"]
    assert wizard.voice_status["message"] == "Recognized: Open Calculator"
    assert calls == [("test microphone", 8)]
    with pytest.raises(ConfigError, match="settings interface"):
        Wizard("uninstall", tmp_path).start_voice_test({"kind": "microphone"})


def test_release_wizard_focuses_on_english(tmp_path, monkeypatch):
    monkeypatch.setattr("forge.ui.wizard.hardware_summary", lambda: {"input_devices": ["default"], "output_devices": ["default"]})
    wizard = Wizard("settings", tmp_path)
    fields = {field["key"]: field for field in wizard.state()["fields"]}
    assert "conversation_language" not in fields and "voice_nepali_recognizer" not in fields
    assert fields["voice_language"]["choices"] == ["auto", "en-us", "en-gb"]
    assert "desktop_close_owned_apps" not in fields
    assert fields["voice_wake_phrase"]["value"] == "Forge"
    assert fields["voice_wake_word"]["value"] is True

