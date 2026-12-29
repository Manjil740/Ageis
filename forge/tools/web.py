"""Optional, consent-gated retrieval of bounded text from an exact HTTP URL."""

from __future__ import annotations

from html.parser import HTMLParser
import time
from urllib.parse import urlsplit

import requests

from forge.errors import PolicyViolationError, ToolError, ToolValidationError
from forge.shield.classifier import Risk
from forge.storage import JsonObject
from forge.tools.schema import object_schema
from forge.tools.types import ToolContext, ToolResult, ToolSpec


_MAX_BYTES = 2 * 1024 * 1024
_MAX_TEXT = 40_000
_HIDDEN = {"script", "style", "noscript", "template", "svg"}
_BLOCKS = {"p", "div", "section", "article", "br", "li", "tr", "h1", "h2", "h3", "h4"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden: list[str] = []
        self.metadata: JsonObject = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "meta":
            values = dict(attrs)
            key = (values.get("property") or values.get("name") or values.get("itemprop") or "").casefold()
            target = {"og:title": "title", "twitter:title": "title", "article:published_time": "published_at",
                      "datepublished": "published_at", "dc.date.issued": "published_at",
                      "article:modified_time": "modified_at", "datemodified": "modified_at"}.get(key)
            content = (values.get("content") or "").strip()
            if target and content and target not in self.metadata:
                self.metadata[target] = content[:250]
        if tag in _HIDDEN:
            self.hidden.append(tag)
        elif not self.hidden and tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        elif not self.hidden and tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)

    def text(self) -> str:
        return "\n".join(
            line for raw in "".join(self.parts).splitlines() if (line := " ".join(raw.split()))
        )


def prepare_web(context: ToolContext, args: JsonObject) -> JsonObject:
    if not context.config.web_enabled:
        raise PolicyViolationError("Web fetching is disabled; enable FORGE_WEB_ENABLED explicitly")
    url = str(args["url"])
    try:
        parts = urlsplit(url)
        valid = (
            parts.scheme in {"http", "https"} and bool(parts.hostname)
            and parts.username is None and parts.password is None and not parts.fragment
            and (parts.port is None or 1 <= parts.port <= 65535)
            and not any(character.isspace() or ord(character) < 32 for character in url)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ToolValidationError("Web URL must be an HTTP(S) address without credentials or a fragment")
    return args


def fetch_web(context: ToolContext, args: JsonObject) -> ToolResult:
    prepare_web(context, args)
    url = str(args["url"])
    timeout = float(context.config.step_timeout)
    if context.remaining_wall_seconds is not None:
        timeout = min(timeout, context.remaining_wall_seconds())
    if timeout <= 0:
        raise ToolError("No time remains for web fetching")
    deadline = time.monotonic() + timeout
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(
                url, stream=True, allow_redirects=False, timeout=timeout,
                headers={"User-Agent": "Forge/0.1", "Accept": "text/html,text/plain,application/json"},
            ) as response:
                if 300 <= response.status_code < 400:
                    return ToolResult.failure(
                        "Redirect requires a separate authorized web_fetch request",
                        data={"status_code": response.status_code, "location": response.headers.get("Location")},
                    )
                if not 200 <= response.status_code < 300:
                    return ToolResult.failure(f"Web server returned HTTP {response.status_code}")
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if not content_type.startswith("text/") and content_type not in {
                    "application/json", "application/xhtml+xml",
                }:
                    return ToolResult.failure(f"Unsupported web content type: {content_type or 'unknown'}")
                body = bytearray()
                truncated = False
                for chunk in response.iter_content(chunk_size=8192):
                    if context.check_control is not None:
                        context.check_control()
                    if time.monotonic() >= deadline:
                        raise ToolError("Web request exceeded its time budget")
                    available = _MAX_BYTES - len(body)
                    body.extend(chunk[:available])
                    if len(chunk) > available:
                        truncated = True
                        break
                encoding = response.encoding or "utf-8"
                try:
                    text = body.decode(encoding, errors="replace")
                except LookupError:
                    text = body.decode("utf-8", errors="replace")
                if content_type in {"text/html", "application/xhtml+xml"}:
                    parser = _TextExtractor()
                    parser.feed(text)
                    parser.close()
                    text = parser.text()
                    metadata = parser.metadata
                else:
                    metadata = {}
                if modified := response.headers.get("Last-Modified"):
                    metadata["http_last_modified"] = modified[:100]
                limit = min(int(args["max_chars"]), _MAX_TEXT)
                data = {
                    "url": url, "status_code": response.status_code,
                    "text": text[:limit], "truncated": truncated or len(text) > limit,
                }
                if metadata:
                    data["metadata"] = metadata
                return ToolResult.success(data)
    except requests.exceptions.RequestException as exc:
        raise ToolError(f"Web fetch failed: {exc}") from exc


TOOLS = (
    ToolSpec(
        "web_fetch", "Fetch readable text from an explicitly approved HTTP(S) URL.",
        object_schema({
            "url": {"type": "string", "minLength": 1},
            "max_chars": {"type": "integer", "minimum": 1, "maximum": _MAX_TEXT, "default": 8000},
        }, required=("url",)),
        Risk.HIGH, fetch_web, prepare=prepare_web, network=True,
    ),
)
