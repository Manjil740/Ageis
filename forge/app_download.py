"""User-approved download-only workflows through trusted package catalogs."""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
import logging
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
from typing import Callable
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import requests

from forge.runtime import external_run
from forge.config import Config
from forge.desktop import Application, normalize
from forge.errors import ForgeError
from forge.research import fetch_research_page, public_url, rss_search_urls, search_urls
from forge.shield.classifier import Risk
from forge.shield.consent import ConsentRequest
from forge.shield.process import ensure_standard_user, unprivileged_argv
from forge.tools.types import ToolContext


_FLATHUB = "https://dl.flathub.org/repo/"
_FLATHUB_REPO = _FLATHUB + "flathub.flatpakrepo"
_WINGET_SOURCE = "https://cdn.winget.microsoft.com/cache"
_FLATHUB_SEARCH = "https://flathub.org/api/v2/search"
_PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,127}")
_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Package:
    name: str
    identifier: str
    version: str = ""


def _run(command: list[str], timeout: int) -> str:
    ensure_standard_user()
    try:
        result = external_run(unprivileged_argv(command), capture_output=True, text=True, errors="replace",
                                stdin=subprocess.DEVNULL, timeout=timeout, check=False,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ForgeError(f"Package manager operation failed: {exc}") from exc
    if result.returncode:
        raise ForgeError((result.stderr or result.stdout or "Package manager returned an error").strip()[-800:])
    return result.stdout


def _flatpak_remote(output: str) -> bool:
    for row in output.splitlines():
        columns = row.split("\t")
        if len(columns) >= 2 and columns[0] == "flathub" and columns[1].rstrip("/") == _FLATHUB.rstrip("/"):
            options = " ".join(columns[2:]).casefold()
            return "no-gpg-verify" not in options and "disabled" not in options
    return False


def _flatpak_packages(output: str) -> list[Package]:
    result = []
    for row in output.splitlines():
        fields = row.split("\t")
        if len(fields) >= 3 and _PACKAGE.fullmatch(fields[1]) and "flathub" in {remote.strip() for remote in fields[-1].split(",")}:
            result.append(Package(fields[0], fields[1]))
    return result


def _winget_packages(output: str) -> list[Package]:
    result = []
    for row in output.splitlines():
        fields = re.split(r"\s{2,}", row.strip())
        if len(fields) >= 4 and _PACKAGE.fullmatch(fields[1]) and fields[-1].casefold() == "winget" and re.fullmatch(r"[A-Za-z0-9.\-_]{1,50}", fields[2]):
            result.append(Package(fields[0], fields[1], fields[2]))
    return result


def _select(query: str, candidates: list[Package], chooser: Callable[[list[Application]], Application | None] | None) -> Package | None:
    unique = {package.identifier: package for package in candidates}
    exact = [package for package in unique.values() if normalize(package.name) == normalize(query) or package.identifier.casefold() == query.casefold()]
    possible = exact or list(unique.values())
    if len(exact) == 1:
        return exact[0]
    if chooser is not None and possible:
        offered = possible[:12]
        selected = chooser([Application(f"{package.name} ({package.identifier})", package.identifier) for package in offered])
        return next((package for package in offered if selected is not None and package.identifier == selected.identifier), None)
    return None


def _flathub_web_search(name: str) -> list[dict]:
    """Query Flathub's public web index, including app descriptions and keywords."""
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.post(_FLATHUB_SEARCH, json={"query": name, "hitsPerPage": 8},
                    allow_redirects=False, timeout=(5, 10), stream=True) as response:
                if response.status_code != 200:
                    return []
                body = bytearray()
                for chunk in response.iter_content(8192):
                    body.extend(chunk)
                    if len(body) > 1_000_000:
                        return []
        payload = json.loads(body)
        rows = payload.get("hits", []) if isinstance(payload, dict) else payload
        return [row for row in rows[:8] if isinstance(row, dict)] if isinstance(rows, list) else []
    except (requests.RequestException, ValueError):
        return []


class AppDownloader:
    def __init__(self, config: Config, consent: Callable[[ConsentRequest], bool],
                 chooser: Callable[[list[Application]], Application | None] | None = None,
                 *, command: Callable[[list[str], int], str] = _run,
                 search=search_urls, alternate_search=rss_search_urls, fetch=fetch_research_page,
                 flathub_search=_flathub_web_search) -> None:
        self.config, self.consent, self.chooser, self.command = config, consent, chooser, command
        self.search, self.alternate_search, self.fetch = search, alternate_search, fetch
        self.flathub_search = flathub_search

    def find_and_download(self, name: str, *, authorized_search: bool = False) -> str:
        if not self.config.app_download_enabled:
            return f"{name} is not installed. App downloads are disabled in settings."
        if not re.fullmatch(r"[\w .+'-]{1,64}", name) or name.startswith("-"):
            return "Use an exact application name or catalog package ID."
        try:
            if sys.platform.startswith("linux") and shutil.which("flatpak"):
                return self._flatpak(name, authorized_search=authorized_search)
            if os.name == "nt" and shutil.which("winget"):
                return self._winget(name, authorized_search=authorized_search)
            return self._web_alternatives(name, [], authorized_search=authorized_search, reason="A trusted package catalog is unavailable on this device.")[0]
        except ForgeError as exc:
            _logger.warning("app.acquisition.failed app=%s error=%s", name, exc)
            return f"Could not complete the application download: {exc}"

    def _web_alternatives(self, name: str, catalog: list[Package], *, authorized_search: bool,
                          reason: str) -> tuple[str, list[tuple[Package, str]]]:
        """Find current public source pages and cross-check Flathub IDs against the signed catalog."""
        if not self.config.research_enabled:
            return reason + " Online research is disabled in Settings.", []
        system = "Linux" if sys.platform.startswith("linux") else "Windows" if os.name == "nt" else sys.platform
        query = f"{name} {system} official download support compatible alternatives"
        if not authorized_search and not self.consent(ConsentRequest(None, "app_catalog_search", Risk.HIGH,
                {"application": name, "query": query}, f"{reason} May I search public sources for compatible alternatives?")):
            return reason + " Web search declined.", []
        known = {package.identifier.casefold(): package for package in catalog}
        words = [word for word in normalize(name).split() if len(word) > 1]
        alternatives: list[tuple[Package, str]] = []
        sources: list[str] = []
        if system == "Linux":
            for row in self.flathub_search(name):
                identifier, title = row.get("app_id"), row.get("name")
                if not isinstance(identifier, str) or not _PACKAGE.fullmatch(identifier) or not isinstance(title, str):
                    continue
                summary = " ".join(str(row.get("summary", "")).split())[:180]
                description = " ".join(str(row.get("description", "")).split())
                if not words or not all(word in normalize(f"{title} {summary} {description}").split() for word in words):
                    continue
                url = f"https://flathub.org/en/apps/{identifier}"
                sources.append(f"{title}: {summary or 'Related Flathub listing'} — {url}")
                if (package := known.get(identifier.casefold())) and not any(item.identifier == package.identifier for item, _ in alternatives):
                    alternatives.append((package, url))
            if sources:
                _logger.info("app.flathub_web_lookup app=%s sources=%d catalog_alternatives=%d", name, len(sources), len(alternatives))
                return reason + "\nRelated applications listed by Flathub:\n" + "\n".join(sources[:4]), alternatives
        queries = [query]
        if system == "Linux" and catalog:
            queries.append(f"{name} Linux compatible app site:flathub.org/apps")
        urls: list[str] = []
        for topic in queries:
            try:
                direct = self.search("https://html.duckduckgo.com/html/?" + urlencode({"q": topic}))
            except ForgeError:
                direct = []
            if not direct:
                try:
                    direct = self.alternate_search("https://www.bing.com/search?" + urlencode({"q": topic, "format": "rss"}))
                except ForgeError:
                    direct = []
            for candidate in direct[:6]:
                if (url := public_url(candidate)) and urlsplit(url).scheme == "https" and url not in urls:
                    urls.append(url)
        # Prioritize catalog pages, then readable publisher or project pages.
        urls.sort(key=lambda url: (urlsplit(url).hostname or "") not in {"flathub.org", "www.flathub.org"})
        context = ToolContext(Path.cwd(), replace(self.config, web_enabled=True, step_timeout=min(15, self.config.step_timeout)))
        for url in urls[:6]:
            try:
                result = self.fetch(context, {"url": url, "max_chars": 12000})
            except ForgeError:
                continue
            if not result.ok or not isinstance(result.data, dict):
                continue
            body = str(result.data.get("text", ""))
            if not words or not all(word in normalize(body).split() for word in words):
                continue
            host = urlsplit(url).hostname or ""
            path = urlsplit(url).path.rstrip("/").split("/")
            package = known.get(path[-1].casefold()) if host in {"flathub.org", "www.flathub.org"} and len(path) >= 3 and path[-2] == "apps" else None
            if package and not any(item.identifier == package.identifier for item, _ in alternatives):
                alternatives.append((package, url))
            # Quote only a short, directly relevant line for compatibility evidence.
            lines = [" ".join(line.split()) for line in body.splitlines() if line.strip()]
            relevant = [line for line in lines if all(word in normalize(line).split() for word in words)
                        and re.search(r"\b(?:linux|windows|support|download|install|alternative|compatible)\b", line, re.I)]
            if relevant:
                sources.append(relevant[0][:180] + " — " + url)
            elif package:
                sources.append(f"{package.name} ({package.identifier}) — {url}")
        _logger.info("app.web_lookup app=%s sources=%d catalog_alternatives=%d", name, len(sources), len(alternatives))
        if not sources:
            return reason + " I couldn't verify a compatible download from the web results. Try another exact application name or provide the publisher's website.", alternatives
        return reason + "\nPublic compatibility and download information:\n" + "\n".join(sources[:4]), alternatives

    def _flatpak(self, name: str, *, authorized_search: bool = False) -> str:
        user = _flatpak_remote(self.command(["flatpak", "remotes", "--user", "--columns=name,url,options"], 10))
        system = _flatpak_remote(self.command(["flatpak", "remotes", "--system", "--columns=name,url,options"], 10))
        scope = "--user" if user else "--system"
        if not (user or system):
            return self._web_alternatives(name, [], authorized_search=authorized_search, reason="No verified Flathub repository is configured.")[0]
        search = ["flatpak", "remote-ls", scope, "--app", "--columns=name,application,origin", "flathub"]
        if not authorized_search and not self.consent(ConsentRequest(None, "app_catalog_search", Risk.HIGH, {"application": name, "source": _FLATHUB, "command": search},
            f"{name} is not installed. May Forge search the trusted Flathub catalog online?")):
            return "Application search declined."
        needle = normalize(name)
        try:
            catalog = _flatpak_packages(self.command(search, 60))
        except ForgeError:
            return self._web_alternatives(name, [], authorized_search=True, reason="The verified catalog could not be retrieved.")[0]
        packages = [package for package in catalog
                    if needle in normalize(package.name) or needle in normalize(package.identifier)]
        selected = _select(name, packages, self.chooser)
        if selected is None:
            if packages:
                return "No exact package selected. " + ", ".join(f"{p.name} ({p.identifier})" for p in packages[:6])
            report, alternatives = self._web_alternatives(name, catalog, authorized_search=True,
                reason=f"I could not find an exact {name} package in Flathub.")
            if not alternatives:
                return report
            options = [package for package, _ in alternatives]
            selected = options[0] if len(options) == 1 else _select(name, options, self.chooser)
            if selected is None:
                return report + "\nAvailable catalog alternatives: " + ", ".join(p.name for p in options)
            source = next(url for package, url in alternatives if package.identifier == selected.identifier)
            return report + "\n" + self._download_flatpak(selected, user, alternative_for=name, evidence=source)
        return self._download_flatpak(selected, user)

    def _download_flatpak(self, selected: Package, user: bool, *, alternative_for: str | None = None, evidence: str | None = None) -> str:
        add_remote = ["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", _FLATHUB_REPO]
        download = ["flatpak", "install", "--user", "--no-deploy", "--app", "--noninteractive", "--assumeyes", "flathub", selected.identifier]
        description = (f"{selected.name} is a separate catalog application that mentions {alternative_for}. Source: {evidence}. " if alternative_for else "")
        if not self.consent(ConsentRequest(None, "app_download", Risk.HIGH,
            {"application": selected.name, "package": selected.identifier, "source": _FLATHUB,
             "commands": [download] if user else [add_remote, download], **({"alternative_for": alternative_for, "evidence": evidence} if alternative_for else {})},
            description + "Download this exact Flathub package and its dependencies into your per-user Flatpak cache. "
            + ("The official signed per-user Flathub repository must be added first. " if not user else "")
            + "The package will not be deployed or launched.")):
            return "Application download declined."
        if not user:
            self.command(add_remote, 60)
        if not _flatpak_remote(self.command(["flatpak", "remotes", "--user", "--columns=name,url,options"], 10)):
            return "The per-user repository could not be verified. Download stopped."
        self.command(download, 600)
        return f"Downloaded {selected.name} ({selected.identifier}) to your Flatpak cache. Install it when you are ready using your software manager or flatpak install --user --no-pull flathub {selected.identifier}."

    def _winget(self, name: str, *, authorized_search: bool = False) -> str:
        source = self.command(["winget", "source", "list", "--name", "winget", "--disable-interactivity"], 15)
        if not any(line.split()[:2] == ["winget", _WINGET_SOURCE] for line in source.splitlines()):
            return self._web_alternatives(name, [], authorized_search=authorized_search, reason="The official Windows Package Manager catalog could not be verified.")[0]
        search = ["winget", "search", "--name", name, "--source", "winget", "--disable-interactivity"]
        if not authorized_search and not self.consent(ConsentRequest(None, "app_catalog_search", Risk.HIGH, {"application": name, "source": _WINGET_SOURCE, "command": search},
            f"{name} is not installed. May Forge search the official Windows Package Manager catalog online?")):
            return "Application search declined."
        try:
            packages = _winget_packages(self.command(search, 45))
        except ForgeError:
            return self._web_alternatives(name, [], authorized_search=True, reason=f"WinGet could not locate {name}.")[0]
        selected = _select(name, packages, self.chooser)
        if selected is None:
            if not packages:
                return self._web_alternatives(name, [], authorized_search=True, reason=f"No exact {name} package was found in WinGet.")[0]
            return "No exact package selected. " + ", ".join(f"{p.name} ({p.identifier})" for p in packages[:6])
        directory = self.config.data_dir / "downloads" / f"{selected.identifier}-{uuid4().hex[:8]}"
        if not directory.resolve().is_relative_to(self.config.data_dir.resolve()):
            raise ForgeError("The download directory is outside the Forge data location")
        download = ["winget", "download", "--id", selected.identifier, "--exact", "--source", "winget", "--version", selected.version,
                    "--download-directory", str(directory), "--disable-interactivity"]
        if not self.consent(ConsentRequest(None, "app_download", Risk.HIGH, {"application": selected.name, "package": selected.identifier,
            "version": selected.version, "source": _WINGET_SOURCE, "destination": str(directory), "command": download},
            "Download this exact Windows package installer and dependencies. No installer will be launched.")):
            return "Application download declined."
        directory.mkdir(parents=True, exist_ok=False)
        self.command(download, 600)
        return f"Downloaded {selected.name} to {directory}. Review and run the installer yourself when ready."
