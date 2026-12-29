from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from forge.config import Config
from forge.doctor import CheckResult, fetch_json, print_checks, run_doctor
from forge.errors import ConfigError
from main import main
from tests.fake_host import FakeHost


def test_fetch_json_reads_provider_response(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(request: Request, *, timeout: float) -> BytesIO:
        assert request.full_url == "http://localhost:11434/api/tags"
        assert request.get_header("Authorization") == "Bearer local-token"
        assert timeout == 2
        return BytesIO(b'{"models": [{"name": "model"}]}')

    monkeypatch.setattr("forge.doctor.urlopen", fake_urlopen)
    response = fetch_json(
        "http://localhost:11434/api/tags", 2, {"Authorization": "Bearer local-token"}
    )
    assert response == {"models": [{"name": "model"}]}


@pytest.mark.parametrize("payload", [b"[]", b"not JSON"])
def test_fetch_json_rejects_invalid_responses(
    monkeypatch: pytest.MonkeyPatch, payload: bytes
) -> None:
    def fake_urlopen(request: Request, *, timeout: float) -> BytesIO:
        return BytesIO(payload)

    monkeypatch.setattr("forge.doctor.urlopen", fake_urlopen)
    with pytest.raises(ValueError):
        fetch_json("http://localhost:11434/api/tags", 2)


def test_fetch_json_reports_http_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_urlopen(request: Request, *, timeout: float) -> BytesIO:
        raise HTTPError(request.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr("forge.doctor.urlopen", fake_urlopen)
    with pytest.raises(ValueError, match="HTTP 401 Unauthorized"):
        fetch_json("http://localhost:11434/api/tags", 2)


def test_doctor_healthy_provider(tmp_path: Path) -> None:
    config = Config(data_dir=tmp_path / "data")
    host = FakeHost(
        responses={
            f"{config.llm_url}/api/tags": {
                "models": [
                    {"name": config.model_plan},
                    {"name": config.model_fast},
                    {"name": f"{config.model_embed}:latest"},
                ]
            }
        }
    )
    checks = run_doctor(config, fetch=host.get_json)
    assert all(check.ok for check in checks), checks
    assert len(host.requests) == 1
    assert config.settings_path.is_file()


def test_doctor_missing_model(tmp_path: Path) -> None:
    config = Config(data_dir=tmp_path / "data", model_plan="other-planner")
    host = FakeHost(
        responses={f"{config.llm_url}/api/tags": {"models": [{"model": config.model_fast}]}}
    )
    checks = {item.name: item for item in run_doctor(config, fetch=host.get_json)}
    assert checks["Ollama connection"].ok
    assert checks["Fast model"].ok
    assert not checks["Planner model"].ok
    assert f"ollama pull {config.model_plan}" in checks["Planner model"].detail
    assert not checks["Embedding model"].ok


def test_doctor_connection_error(tmp_path: Path) -> None:
    config = Config(data_dir=tmp_path / "data")
    host = FakeHost(responses={f"{config.llm_url}/api/tags": ValueError("connection refused")})
    checks = {item.name: item for item in run_doctor(config, fetch=host.get_json)}
    assert not checks["Ollama connection"].ok
    assert "ollama serve" in checks["Ollama connection"].detail
    assert not checks["Planner model"].ok
    assert not checks["Fast model"].ok
    assert not checks["Embedding model"].ok
    assert checks["Data directory"].ok


def test_doctor_malformed_provider_response(tmp_path: Path) -> None:
    config = Config(data_dir=tmp_path / "data")
    host = FakeHost(responses={f"{config.llm_url}/api/tags": {"models": [{}]}})
    checks = {item.name: item for item in run_doctor(config, fetch=host.get_json)}
    assert not checks["Ollama connection"].ok
    assert "Model entry has no name" in checks["Ollama connection"].detail


def test_doctor_separate_embedding_provider(tmp_path: Path) -> None:
    config = Config(
        data_dir=tmp_path / "data",
        llm_provider="openai_compat",
        llm_url="https://example.com/v1",
        llm_api_key="test-token",
        model_plan="large",
        model_fast="small",
    )
    host = FakeHost(
        responses={
            f"{config.llm_url}/models": {"data": [{"id": "large"}, {"id": "small"}]},
            f"{config.embedding_url}/api/tags": {"models": [{"name": config.model_embed}]},
        }
    )
    assert all(check.ok for check in run_doctor(config, fetch=host.get_json))
    assert host.requests[0].headers == {"Authorization": "Bearer test-token"}
    assert host.requests[1].headers == {}


def test_doctor_invalid_data_dir(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.write_text("not a directory", encoding="utf-8")
    config = Config(data_dir=data)
    host = FakeHost(responses={f"{config.llm_url}/api/tags": {"models": []}})
    checks = {item.name: item for item in run_doctor(config, fetch=host.get_json)}
    assert not checks["Data directory"].ok
    assert checks["Ollama connection"].ok


def test_plain_output(capsys: pytest.CaptureFixture[str]) -> None:
    print_checks(
        [CheckResult("Python", True, "3.12"), CheckResult("Ollama", False, "connection refused")],
        no_color=True,
    )
    output = capsys.readouterr().out
    assert "PASS" in output
    assert "FAIL" in output
    assert "connection refused" in output
    assert "\x1b" not in output


def test_cli_returns_failing_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("main.load_config", lambda: Config())
    monkeypatch.setattr(
        "main.run_doctor", lambda config: [CheckResult("Ollama", False, "unavailable")]
    )
    assert main(["doctor", "--no-color"]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_cli_returns_success(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("main.load_config", lambda: Config())
    monkeypatch.setattr("main.run_doctor", lambda config: [CheckResult("Python", True, "3.12")])
    assert main(["--no-color", "doctor"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_cli_reports_config_errors(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def invalid_config() -> Config:
        raise ConfigError("bad settings")

    monkeypatch.setattr("main.load_config", invalid_config)
    assert main(["doctor"]) == 1
    assert "bad settings" in capsys.readouterr().err
