"""User-approved download-only workflows through trusted package catalogs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
from typing import Callable
from uuid import uuid4

from forge.runtime import external_run
from forge.config import Config
from forge.desktop import Application, normalize
from forge.errors import ForgeError
from forge.shield.classifier import Risk
from forge.shield.consent import ConsentRequest
from forge.shield.process import ensure_standard_user, unprivileged_argv


_FLATHUB = "https://dl.flathub.org/repo/"
_FLATHUB_REPO = _FLATHUB + "flathub.flatpakrepo"
_WINGET_SOURCE = "https://cdn.winget.microsoft.com/cache"
_PACKAGE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,127}")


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


class AppDownloader:
    def __init__(self, config: Config, consent: Callable[[ConsentRequest], bool],
                 chooser: Callable[[list[Application]], Application | None] | None = None,
                 *, command: Callable[[list[str], int], str] = _run) -> None:
        self.config, self.consent, self.chooser, self.command = config, consent, chooser, command

    def find_and_download(self, name: str) -> str:
        if not self.config.app_download_enabled:
            return f"{name} is not installed. App downloads are disabled in settings."
        if not re.fullmatch(r"[\w .+'-]{1,64}", name) or name.startswith("-"):
            return "Use an exact application name or catalog package ID."
        try:
            if sys.platform.startswith("linux") and shutil.which("flatpak"):
                return self._flatpak(name)
            if os.name == "nt" and shutil.which("winget"):
                return self._winget(name)
            return f"{name} is not installed. A trusted package catalog is unavailable on this device."
        except ForgeError as exc:
            return f"Could not complete the application download: {exc}"

    def _flatpak(self, name: str) -> str:
        user = _flatpak_remote(self.command(["flatpak", "remotes", "--user", "--columns=name,url,options"], 10))
        system = _flatpak_remote(self.command(["flatpak", "remotes", "--system", "--columns=name,url,options"], 10))
        scope = "--user" if user else "--system"
        if not (user or system):
            return "No verified Flathub repository is configured. Add the official Flathub repository in your software manager first."
        search = ["flatpak", "remote-ls", scope, "--app", "--columns=name,application,origin", "flathub"]
        if not self.consent(ConsentRequest(None, "app_catalog_search", Risk.HIGH, {"application": name, "source": _FLATHUB, "command": search},
            f"{name} is not installed. May Forge search the trusted Flathub catalog online?")):
            return "Application search declined."
        needle = normalize(name)
        packages = [package for package in _flatpak_packages(self.command(search, 60))
                    if needle in normalize(package.name) or needle in normalize(package.identifier)]
        selected = _select(name, packages, self.chooser)
        if selected is None:
            return "No exact package selected. " + ", ".join(f"{p.name} ({p.identifier})" for p in packages[:6])
        add_remote = ["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", _FLATHUB_REPO]
        download = ["flatpak", "install", "--user", "--no-deploy", "--app", "--noninteractive", "--assumeyes", "flathub", selected.identifier]
        if not self.consent(ConsentRequest(None, "app_download", Risk.HIGH,
            {"application": selected.name, "package": selected.identifier, "source": _FLATHUB,
             "commands": [download] if user else [add_remote, download]},
            "Download this exact Flathub package and its dependencies into your per-user Flatpak cache. "
            + ("The official signed per-user Flathub repository must be added first. " if not user else "")
            + "The package will not be deployed or launched.")):
            return "Application download declined."
        if not user:
            self.command(add_remote, 60)
        if not _flatpak_remote(self.command(["flatpak", "remotes", "--user", "--columns=name,url,options"], 10)):
            return "The per-user repository could not be verified. Download stopped."
        self.command(download, 600)
        return f"Downloaded {selected.name} ({selected.identifier}) to your Flatpak cache. Install it when you are ready using your software manager or flatpak install --user --no-pull flathub {selected.identifier}."

    def _winget(self, name: str) -> str:
        source = self.command(["winget", "source", "list", "--name", "winget", "--disable-interactivity"], 15)
        if not any(line.split()[:2] == ["winget", _WINGET_SOURCE] for line in source.splitlines()):
            return "The official Windows Package Manager catalog could not be verified."
        search = ["winget", "search", "--name", name, "--source", "winget", "--disable-interactivity"]
        if not self.consent(ConsentRequest(None, "app_catalog_search", Risk.HIGH, {"application": name, "source": _WINGET_SOURCE, "command": search},
            f"{name} is not installed. May Forge search the official Windows Package Manager catalog online?")):
            return "Application search declined."
        packages = _winget_packages(self.command(search, 45))
        selected = _select(name, packages, self.chooser)
        if selected is None:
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
