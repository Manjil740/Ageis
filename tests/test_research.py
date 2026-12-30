from __future__ import annotations

import json
from pathlib import Path

from forge.config import Config
from forge.assistant import Assistant
from forge.errors import ForgeError
from forge.llm.router import LLMRouter
from forge.research import Researcher, Source, _date_claim, fetch_research_page, public_url, validate_claims
from forge.service import PlanService
from forge.tools.types import ToolContext, ToolResult
from tests.fake_host import FakeHost


def test_research_requires_consent_then_checks_and_saves_evidence(tmp_path: Path) -> None:
    quote = "Oranges contain vitamin C, which is an essential nutrient for humans."
    claim = {"statement": "Oranges contain vitamin C.", "evidence": [
        {"source": "s1", "quote": quote}, {"source": "s2", "quote": quote},
    ]}
    host = FakeHost(completions=[json.dumps({"claims": [claim]})])
    service = PlanService(Config(data_dir=tmp_path / "data"), router=LLMRouter(host, host))
    events, requests, opened = [], [], []
    urls = ["https://one.example.org/a", "https://two.example.net/b"]
    def consent(request):
        requests.append(request)
        return True
    researcher = Researcher(service, consent, lambda title, detail: events.append((title, detail)),
                            search=lambda url: urls, fetch=lambda context, args: ToolResult.success({"text": quote}),
                            opener=opened.append)
    result = researcher.research("Do oranges contain vitamin C?", transparent=True)
    assert len(result.claims) == 1 and "Oranges contain vitamin C." in result.answer
    assert [request.tool for request in requests] == ["research_search", "research_sources", "research_summary"]
    assert len(opened) == 6 and opened[1:3] == urls and "#:~:text=" in opened[3] and "#:~:text=" in opened[4]
    assert "<mark>" in result.report.read_text()
    assert (result.report.parent / result.report.stem / "summery.txt").is_file()
    saved = next(iter(service.memory.facts.all().values()))
    assert len(saved.value["sources"]) == 2 and any(title == "Memory updated" for title, _ in events)
    assistant = Assistant(service, graphical=False, consent=lambda _: False)
    recalled = assistant.route("Do oranges contain vitamin C?")
    assert "Oranges contain vitamin C." in recalled and all(url in recalled for url in urls)
    assert len(host.completion_requests) == 1


def test_research_denial_no_network_and_bad_claims_rejected(tmp_path: Path) -> None:
    service = PlanService(Config(data_dir=tmp_path), router=LLMRouter(FakeHost(), FakeHost()))
    researcher = Researcher(service, lambda _: False, lambda *_: None,
                            search=lambda _: (_ for _ in ()).throw(AssertionError("unexpected search")))
    result = researcher.research("Current weather?")
    assert "declined" in result.answer and not result.visited
    sources = [Source("s1", "https://a.example.org", ("Oranges contain vitamin C.",), 0),
               Source("s2", "https://b.example.org", ("Oranges contain vitamin C.",), 0)]
    claim = {"statement": "Oranges contain vitamin C.", "evidence": [
        {"source": "s1", "quote": "Oranges contain vitamin C."},
        {"source": "s2", "quote": "Oranges contain vitamin C."}
    ]}
    assert validate_claims({"claims": [claim]}, sources) == []
    assert public_url("http://127.0.0.1/private") is None


def test_alternate_search_needs_new_permission(tmp_path: Path) -> None:
    service = PlanService(Config(data_dir=tmp_path), router=LLMRouter(FakeHost(), FakeHost()))
    attempts = []
    def consent(request):
        attempts.append(request)
        return len(attempts) == 1
    researcher = Researcher(service, consent, lambda *_: None,
                            search=lambda _: (_ for _ in ()).throw(ForgeError("HTTP 202")),
                            alternate_search=lambda _: (_ for _ in ()).throw(AssertionError("unapproved alternate search")))
    result = researcher.research("When was a project released?")
    assert "declined" in result.answer and len(attempts) == 2
    assert "duckduckgo" in attempts[0].arguments["url"] and "bing.com" in attempts[1].arguments["url"]


def test_supplied_pages_have_separate_consent_and_corroborate_date(tmp_path: Path) -> None:
    service = PlanService(Config(data_dir=tmp_path), router=LLMRouter(FakeHost(), FakeHost()))
    urls = ["https://project.example.org/release", "https://reference.example.net/history"]
    pages = {urls[0]: "Example 3.0 Release: 03-Dec-2008\nExample 3.0 final was released on December 3rd, 2008.",
             urls[1]: "Example 4.2 was released on January 1, 2025.\nExample 3.0 was released on December 3, 2008 after testing."}
    approvals, notices = [], []
    researcher = Researcher(service, lambda request: approvals.append(request.tool) or True,
                            lambda title, detail: notices.append(title),
                            search=lambda _: (_ for _ in ()).throw(AssertionError("direct sources need no search")),
                            fetch=lambda context, args: ToolResult.success({"text": pages[args["url"]]}))
    result = researcher.research("When was Example 3.0 released?", source_urls=urls)
    assert result.claims[0].text == "Example 3.0 was released on December 3, 2008."
    assert approvals == ["research_sources", "research_summary"] and "Memory updated" in notices
    assert "<mark>" in result.report.read_text()
    assert (result.report.parent / result.report.stem / "summery.txt").is_file()
    assert researcher.research("test", source_urls=["http://127.0.0.1/private"]).visited == ()


def test_conflicting_date_or_negation_prevents_memory_claim() -> None:
    sources = [Source("s1", "https://one.example.org", ("Example 3.0 was released on December 3, 2008.",), 0),
               Source("s2", "https://two.example.net", ("Example 3.0 was released on December 3rd, 2008.",), 0),
               Source("s3", "https://three.example.com", ("Example 3.0 was released on December 4, 2008.",), 0)]
    assert _date_claim("When was Example 3.0 released?", sources) is None
    positive = "Oranges contain vitamin C, which is an essential nutrient."
    sources = [Source("s1", "https://one.example.org", (positive,), 0),
               Source("s2", "https://two.example.net", (positive,), 0),
               Source("s3", "https://three.example.com", ("Oranges do not contain vitamin C, according to the source.",), 0)]
    claim = {"statement": "Oranges contain vitamin C.", "evidence": [{"source": key, "quote": positive} for key in ("s1", "s2")]}
    assert validate_claims({"claims": [claim]}, sources) == []


def test_redirect_destination_requires_separate_consent(tmp_path: Path) -> None:
    service = PlanService(Config(data_dir=tmp_path), router=LLMRouter(FakeHost(), FakeHost()))
    seen, fetched = [], []
    def consent(request):
        seen.append(request.arguments)
        return len(seen) == 1
    def fetch(context, args):
        fetched.append(args["url"])
        return ToolResult.failure("Redirect requires approval", data={"status_code": 302, "location": "https://other.example.net/new"})
    original = "https://example.org/old"
    researcher = Researcher(service, consent, lambda *_: None, fetch=fetch)
    result = researcher.research("Research this", source_urls=[original])
    assert fetched == [original] and result.visited == (original,)
    assert seen[1]["redirect_from"] == original and seen[1]["urls"] == ["https://other.example.net/new"]
    assert not result.claims and not service.memory.facts.all()


def test_research_rejects_public_hostname_with_private_address(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("forge.research.socket.getaddrinfo", lambda *args, **kwargs: [(2, 1, 6, "", ("127.0.0.1", 443))])
    monkeypatch.setattr("forge.research.fetch_web", lambda *_: (_ for _ in ()).throw(AssertionError("private address fetched")))
    result = fetch_research_page(ToolContext(tmp_path, Config()), {"url": "https://example.org", "max_chars": 100})
    assert not result.ok and "non-public" in result.error
