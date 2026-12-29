from pathlib import Path

import pytest

from forge.config import Config, initialize_data, load_config, read_dotenv
from forge.errors import ConfigError, CorruptDataError
from forge.storage import JsonValue, read_json, write_json


def test_default_configuration(tmp_path: Path) -> None:
    config = load_config(base_dir=tmp_path, environ={})
    assert config.data_dir == tmp_path / "data"
    assert config.max_steps == 40
    assert config.max_replans == 3
    assert config.auto_approve_low is True
    assert config.embedding_url == "http://localhost:11434"
    assert not config.data_dir.exists()


def test_configuration_precedence(tmp_path: Path) -> None:
    data = tmp_path / "custom data"
    write_json(
        data / "settings.json",
        {"max_steps": 20, "max_replans": 5, "max_tool_calls": 99, "auto_approve_low": True},
    )
    (tmp_path / ".env").write_text(
        'FORGE_DATA_DIR="custom data"\nFORGE_MAX_STEPS=30\nFORGE_AUTO_APPROVE_LOW=false\n',
        encoding="utf-8",
    )
    config = load_config(
        base_dir=tmp_path, environ={"FORGE_MAX_STEPS": "50", "FORGE_MAX_REPLANS": "0"}
    )
    assert config.data_dir == data
    assert config.max_steps == 50
    assert config.max_replans == 0
    assert config.max_tool_calls == 99
    assert config.auto_approve_low is False
    assert config.step_timeout == 120


def test_settings_can_implement_data_dir_override(tmp_path: Path) -> None:
    write_json(tmp_path / "data" / "settings.json", {"data_dir": "alternate"})
    config = load_config(base_dir=tmp_path, environ={})
    assert config.data_dir == tmp_path / "alternate"
    override = load_config(base_dir=tmp_path, environ={"FORGE_DATA_DIR": "different"})
    assert override.data_dir == tmp_path / "different"


def test_dotenv_literal_paths_and_comments(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text(
        r'export FORGE_DATA_DIR="C:\Users\Ramen\Forge Data" # Windows path'
        + "\nFORGE_IPC_TOKEN='abc#123'\nFORGE_MAX_STEPS=23 # limit\n"
        + "FORGE_LLM_API_KEY=\n",
        encoding="utf-8",
    )
    values = read_dotenv(path)
    assert values["FORGE_DATA_DIR"] == r"C:\Users\Ramen\Forge Data"
    assert values["FORGE_IPC_TOKEN"] == "abc#123"
    assert values["FORGE_MAX_STEPS"] == "23"
    assert values["FORGE_LLM_API_KEY"] == ""


def test_dotenv_invalid_assignment(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("FORGE_MODEL_PLAN='unterminated\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"\.env:1"):
        load_config(base_dir=tmp_path, environ={})


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("FORGE_MAX_STEPS", "0"),
        ("FORGE_MAX_REPLANS", "-1"),
        ("FORGE_MAX_TOOL_CALLS", "two"),
        ("FORGE_MAX_WALL_SECONDS", "0"),
        ("FORGE_STEP_TIMEOUT", "-5"),
        ("FORGE_RESULT_CHARS", "0"),
        ("FORGE_AUTO_APPROVE_LOW", "maybe"),
        ("FORGE_IPC_PORT", "65536"),
        ("FORGE_LLM_PROVIDER", "unknown"),
        ("FORGE_LLM_URL", "file:///data"),
        ("FORGE_LLM_URL", "http://localhost:invalid"),
        ("FORGE_MODEL_PLAN", " "),
        ("FORGE_DATA_DIR", ""),
    ],
)
def test_invalid_environment_values(tmp_path: Path, key: str, value: str) -> None:
    with pytest.raises(ConfigError, match=key):
        load_config(base_dir=tmp_path, environ={key: value})


@pytest.mark.parametrize(
    "value",
    [
        ["unexpected"],
        {"schema_version": 2},
        {"schema_version": True},
        {"max_steps": True},
        {"unknown_key": 1},
    ],
)
def test_invalid_settings(tmp_path: Path, value: JsonValue) -> None:
    write_json(tmp_path / "data" / "settings.json", value)
    with pytest.raises(ConfigError):
        load_config(base_dir=tmp_path, environ={})


def test_corrupt_settings_are_not_overwritten(tmp_path: Path) -> None:
    settings = tmp_path / "data" / "settings.json"
    settings.parent.mkdir()
    settings.write_text("{broken", encoding="utf-8")
    with pytest.raises(ConfigError, match="Invalid JSON"):
        load_config(base_dir=tmp_path, environ={})
    assert settings.read_text(encoding="utf-8") == "{broken"


def test_data_initialization_preserves_existing_files(tmp_path: Path) -> None:
    config = Config(data_dir=tmp_path / "data", ipc_token="secret-ipc", llm_api_key="secret-api")
    initialize_data(config)
    for path in (config.data_dir, config.plans_dir, config.memory_dir, config.logs_dir):
        assert path.is_dir()

    assert read_json(config.memory_dir / "facts.json") == {}
    assert read_json(config.memory_dir / "vectors.json") == []
    settings = read_json(config.settings_path)
    assert isinstance(settings, dict)
    assert settings["schema_version"] == 1
    assert settings["ipc_token"] == ""
    assert settings["llm_api_key"] == ""
    assert "secret-ipc" not in repr(config)
    assert "secret-api" not in repr(config)

    write_json(config.memory_dir / "facts.json", {"language": "Python"})
    initialize_data(config)
    assert read_json(config.memory_dir / "facts.json") == {"language": "Python"}


def test_initialization_rejects_wrong_store_shape(tmp_path: Path) -> None:
    config = Config(data_dir=tmp_path / "data")
    write_json(config.memory_dir / "vectors.json", {"unexpected": True})
    with pytest.raises(CorruptDataError, match="JSON array"):
        initialize_data(config)


def test_external_provider_has_separate_embedding_url(tmp_path: Path) -> None:
    config = load_config(
        base_dir=tmp_path,
        environ={
            "FORGE_LLM_PROVIDER": "openai_compat",
            "FORGE_LLM_URL": "https://example.com/v1/",
            "FORGE_OLLAMA_URL": "http://localhost:11435/",
        },
    )
    assert config.llm_url == "https://example.com/v1"
    assert config.embedding_url == "http://localhost:11435"
