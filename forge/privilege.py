"""User-only administrative requests and explicitly authorized update discovery."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import re
import shutil
import subprocess
import time

from forge.runtime import external_run
from forge.errors import ForgeError
from forge.i18n import tr
from forge.shield.classifier import Risk
from forge.shield.consent import ConsentRequest
from forge.shield.process import unprivileged_argv


@dataclass(frozen=True, slots=True)
class AdministrativeRequest:
    action: str
    reason: str
    application: str

    def ask(self, consent: Callable[[ConsentRequest], bool], *, on_handoff: Callable[[], None] | None = None, language: str = "en") -> str:
        if not self.action.strip() or not self.reason.strip() or not self.application.strip():
            raise ForgeError("Administrative requests need an exact action, reason and application")
        deadline = time.monotonic() + 300
        request = ConsentRequest(None, "privilege_request", Risk.HIGH,
                                 {"application": self.application, "action": self.action},
                                 self.reason + "\n" + tr(language, "You control authentication. Forge will not receive your password."))
        if not consent(request) or time.monotonic() >= deadline:
            return tr(language, "Administrative request declined or expired. No changes were made.")
        if on_handoff is not None:
            on_handoff()
        # The assistant never launches this command or requests the credential.
        return tr(language, "User authorization received. Please perform the exact action in your trusted system terminal: {action}", action=self.action)


@dataclass(frozen=True, slots=True)
class Update:
    app_id: str
    name: str
    system: bool


def flatpak_updates(consent: Callable[[ConsentRequest], bool], *, online: bool = False) -> list[Update]:
    binary = shutil.which("flatpak")
    if binary is None:
        return []
    commands = [
        [binary, "remote-ls", "--updates", "--app", "--columns=application,name", "--system" if system else "--user"]
        + ([] if online else ["--cached"]) for system in (False, True)
    ]
    if online and not consent(ConsentRequest(
        None, "app_update_check", Risk.HIGH, {"commands": commands},
        "Check Flatpak's configured remotes for available application updates. This will not install anything.",
    )):
        return []
    updates: list[Update] = []
    for system, command in zip((False, True), commands, strict=True):
        try:
            result = external_run(unprivileged_argv(command), capture_output=True, text=True,
                                    timeout=20, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode != 0:
            continue
        for line in result.stdout.splitlines():
            fields = line.split("\t", 1)
            app_id = fields[0].strip()
            if re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){2,}", app_id):
                updates.append(Update(app_id, fields[-1].strip() or app_id, system))
    return updates


def update_request(update: Update, consent: Callable[[ConsentRequest], bool], *, on_handoff: Callable[[], None] | None = None, language: str = "en") -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){2,}", update.app_id):
        raise ForgeError("Invalid application ID")
    scope = "--system" if update.system else "--user"
    command = f"flatpak update {scope} {update.app_id}"
    if update.system:
        return AdministrativeRequest(
            command, tr(language, "{app} has a system installation update. It may require administrator authentication.", app=update.name),
            update.name,
        ).ask(consent, on_handoff=on_handoff, language=language)
    if not consent(ConsentRequest(None, "app_update", Risk.HIGH, {"command": command},
                                  tr(language, "Update the per-user installation of {app} using its configured remote.", app=update.name))):
        return tr(language, "Update declined.")
    return tr(language, "Please run the approved update in your terminal: {command}", command=command)
