from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from forge.config import Config
from forge.errors import PlanValidationError
from forge.planner.schema import Plan, Step, validate_plan
from forge.shield.consent import ConsentManager
from forge.tools.registry import build_registry
from forge.tools.types import ToolContext
from tests.test_shield import RecordingPrompt


class Response:
    def __init__(self, body: bytes, *, status: int = 200, content_type: str = "text/html") -> None:
        self.body = body
        self.status_code = status
        self.headers = {"Content-Type": content_type, "Location": "https://example.net/"}
        self.encoding = "utf-8"

    def __enter__(self) -> Response:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def iter_content(self, chunk_size: int):
        for offset in range(0, len(self.body), chunk_size):
            yield self.body[offset:offset + chunk_size]


class Session:
    def __init__(self, response: Response) -> None:
        self.response = response
        self.requests = []

    def __enter__(self) -> Session:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def get(self, url: str, **kwargs):
        self.requests.append((url, kwargs))
        return self.response


def test_web_optional_and_high_consent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    context = ToolContext(tmp_path, Config(data_dir=tmp_path / "data"), "plan_web")
    registry = build_registry()
    assert "web_fetch" not in {entry["name"] for entry in registry.catalog()}
    enabled = build_registry(web_enabled=True)
    assert next(entry for entry in enabled.catalog() if entry["name"] == "web_fetch")["risk"] == "high"
    monkeypatch.setattr("forge.tools.web.requests.Session", lambda: pytest.fail("Unexpected network call"))
    denied = RecordingPrompt(False)
    args = {"url": "https://example.org"}
    result = registry.dispatch("web_fetch", args, context, consent=ConsentManager(context.config, yes=True, prompt=denied))
    assert result.meta["code"] == "blocked" and not denied.requests
    context = ToolContext(tmp_path, replace(context.config, web_enabled=True), "plan_web")
    result = enabled.dispatch("web_fetch", args, context, consent=ConsentManager(context.config, yes=True, prompt=denied))
    assert result.meta["code"] == "consent_denied"
    assert len(denied.requests) == 1


def test_web_extracts_bounded_html_and_does_not_follow_redirects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = Config(data_dir=tmp_path / "data", web_enabled=True)
    context = ToolContext(tmp_path, config, "plan_web")
    registry = build_registry(web_enabled=True)
    session = Session(Response(b'<meta property="article:published_time" content="2008-12-03"><h1>Hello &amp; welcome</h1><style>hidden</style><script>evil()</script><p>Body text.</p>'))
    monkeypatch.setattr("forge.tools.web.requests.Session", lambda: session)
    consent = ConsentManager(config, yes=True, prompt=RecordingPrompt(True))
    result = registry.dispatch("web_fetch", {"url": "https://example.org", "max_chars": 20}, context, consent=consent)
    assert result.ok and result.data["text"] == "Hello & welcome\nBody"
    assert result.data["truncated"] is True
    assert result.data["metadata"]["published_at"] == "2008-12-03"
    assert session.requests[0][1]["allow_redirects"] is False
    session.response = Response(b"", status=302)
    redirect = registry.dispatch("web_fetch", {"url": "https://example.org"}, context, consent=consent)
    assert not redirect.ok and redirect.data["location"] == "https://example.net/"
    assert len(session.requests) == 2


@pytest.mark.parametrize("url", ["file:///etc/hosts", "https://me:pass@example.org", "https://example.org/#x"])
def test_web_invalid_url_rejected_before_consent(tmp_path: Path, url: str) -> None:
    config = Config(data_dir=tmp_path / "data", web_enabled=True)
    prompt = RecordingPrompt(True)
    result = build_registry(web_enabled=True).dispatch(
        "web_fetch", {"url": url}, ToolContext(tmp_path, config),
        consent=ConsentManager(config, prompt=prompt),
    )
    assert not result.ok and result.meta["code"] == "invalid_arguments"
    assert not prompt.requests


def test_disabled_web_cannot_enter_new_plan_but_remains_loadable(tmp_path: Path) -> None:
    plan = Plan("plan_web", "Read website", tmp_path, [
        Step("s1", "Fetch", tool="web_fetch", args={"url": "https://example.org"}),
    ])
    validate_plan(plan, build_registry())
    with pytest.raises(PlanValidationError, match="currently disabled"):
        validate_plan(plan, build_registry(), require_pending=True)
    validate_plan(plan, build_registry(web_enabled=True), require_pending=True)


def test_web_rejects_binary_content_and_caps_download_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = Config(data_dir=tmp_path / "data", web_enabled=True)
    context = ToolContext(tmp_path, config)
    session = Session(Response(b"0123456789", content_type="application/octet-stream"))
    monkeypatch.setattr("forge.tools.web.requests.Session", lambda: session)
    monkeypatch.setattr("forge.tools.web._MAX_BYTES", 8)
    consent = ConsentManager(config, prompt=RecordingPrompt(True))
    registry = build_registry(web_enabled=True)
    args = {"url": "https://example.org"}
    assert not registry.dispatch("web_fetch", args, context, consent=consent).ok
    session.response = Response(b"0123456789", content_type="text/plain")
    result = registry.dispatch("web_fetch", args, context, consent=consent)
    assert result.ok and result.data["text"] == "01234567" and result.data["truncated"]

