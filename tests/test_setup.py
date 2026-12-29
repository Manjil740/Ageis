from pathlib import Path

import pytest

from forge.config import Config, load_config
from forge.setup import PROFILES, configure_profile, required_ollama_models, run_setup


def test_lightweight_profile_shares_model(tmp_path: Path) -> None:
    configure_profile(tmp_path, PROFILES["lightweight"])
    config = load_config(base_dir=tmp_path, environ={})
    assert config.model_plan == config.model_fast == "qwen2.5:3b-instruct"
    assert required_ollama_models(config) == ("qwen2.5:3b-instruct", "nomic-embed-text")
    assert config.voice_stt_model == "base"
    assert config.llm_timeout == 300 and config.llm_threads == 4
    assert config.llm_keep_alive_seconds == 45


def test_existing_configuration_preserved_then_explicit_profile_update(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    original = "# user settings\nFORGE_LLM_API_KEY=secret\nFORGE_MODEL_PLAN=custom\n"
    path.write_text(original, encoding="utf-8")
    configure_profile(tmp_path, PROFILES["tiny"])
    assert path.read_text(encoding="utf-8") == original
    configure_profile(tmp_path, PROFILES["tiny"], update=True)
    config = load_config(base_dir=tmp_path, environ={})
    assert config.model_plan == config.model_fast == "qwen2.5:1.5b-instruct"
    assert config.llm_api_key == "secret"
    assert config.voice_stt_model == "tiny"
    assert config.llm_context_tokens == 4096 and config.llm_keep_alive_seconds == 30
    assert "# user settings" in path.read_text(encoding="utf-8")


def test_setup_never_downloads_without_explicit_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("forge.setup.pull_models", lambda config: pytest.fail("Unexpected download"))
    assert run_setup() == 0
    config = load_config(base_dir=tmp_path, environ={})
    assert config.settings_path.exists()
    assert config.model_plan == "qwen2.5-coder:0.5b"
    assert "398 MB" in capsys.readouterr().out


def test_cloud_profile_only_recommends_local_embeddings() -> None:
    assert required_ollama_models(Config(llm_provider="openai_compat")) == ("nomic-embed-text",)
