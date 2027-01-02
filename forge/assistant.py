"""Route direct user requests to desktop actions, Q&A, research or planning."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal, InvalidOperation, DivisionByZero
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path
import json
import logging
import operator
import platform
import re
import threading
from typing import Callable

from forge import __version__
from forge.desktop import Application, NativeDesktop, browser_request, installed_apps, normalize, open_visible, open_browser_search, open_application_search
from forge.errors import ForgeError, LLMConnectionError, LLMHTTPError, LLMError
from forge.i18n import tr
from forge.languages import LANGUAGES, aliases_for_app, canonical_app_name, compound_request, conversation_code, local_app_query, clean_text, spoken_command
from forge.llm.jsonmode import parse_json
from forge.llm.ollama import OllamaProvider
from forge.llm.openai_compat import OpenAICompatibleProvider
from forge.llm.router import TaskType
from forge.privilege import Update, flatpak_updates, update_request
from forge.research import ResearchResult, Researcher
from forge.service import PlanService
from forge.shield.consent import ConsentRequest, ConsentManager
from forge.tools.types import ToolContext
from forge.storage import read_json, write_json
from forge.ui.notice import ask, notify


_logger = logging.getLogger(__name__)
_POLITE = r"(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?"
_ACTION_PREFACE = r"(?:(?:i (?:want|need|would like) (?:you )?to|i'd like (?:you )?to|help me(?: to)?)\s+)?"
_APP_ACQUISITION = re.compile(
    r"^(?:(?:hey\s+)?forge[,\s]+)?" + _POLITE
    + _ACTION_PREFACE
    + r"(?:(?:find|search for)\s+and\s+)?(?:download(?:\s+and\s+install)?|install|reinstall)\s+(.+)$", re.I)
_OPEN = re.compile(r"^(?:(?:hey\s+)?forge[,\s]+)?" + _POLITE + _ACTION_PREFACE + r"(?:open(?:\s+up)?|launch|start)\s+([^/\\:;\r\n]{1,64}?)(?:\s+please)?[.!?।]?$", re.I)
_CLOSE = (
    _POLITE + r"(?:close|quit|exit)\s+(?:the\s+)?(.+?)(?:\s+please)?",
    r"(?:कृपया\s+)?(.+?)\s+(?:बन्द|बंद)\s+(?:गर|गर्नुहोस्|गर्नुस्|गर्नुस|करो|कीजिए|करें)",
    r"(?:请\s*)?(?:关闭|退出)\s*(.+?)",
    r"(?:cierra|cerrar|ferme|fermer|chiudi|chiudere)\s+(.+?)",
)
_QUESTION = re.compile(r"^(?:what|who|where|when|which|why|how|is|are|can|could|does|do|tell me|explain)\b", re.I)
_FRESH = re.compile(r"\b(?:latest|current|today|right now|weather|breaking news|live price|hoy|actual|clima|aujourd'hui|météo|oggi|meteo)\b|आज|अहिले|मौसम|हावापानी|नयाँ समाचार|अभी|ताज़ा|今天|现在|天气|最新", re.I)
_FACTUAL = re.compile(r"राजधानी|कुन देश|कहिले|कहाँ|को हो|कसको|कति जन|के हो|राजधानी|कब|कहाँ|कौन|क्या है|首都|什么|谁|何时|哪里|\b(?:cuál|cuándo|dónde|quién|capitale|quand|qui|où|qual è|quando|dove)\b", re.I)
_ARITHMETIC = re.compile(r"(?:what\s+is\s+|calculate\s+)?([+-]?\d{1,18}(?:\.\d{1,12})?)\s*(\+|-|\*|/|×|÷|plus|minus|times|multiplied by|divided by)\s*([+-]?\d{1,18}(?:\.\d{1,12})?)\s*[?]?", re.I)


# The planner is entered only for an explicit request to produce or change work.
_PROJECT = re.compile(r"^(?:(?:please|can you|could you|would you|will you|i want you to|i need you to)\s+)*(?:build|create|make|write|generate|develop|implement|design|debug|fix|refactor|test|inspect|analyze|organize|rename|move|copy|delete|run|install|set up|work on)\s+\S+", re.I)
_SETTINGS = re.compile(r"\b(?:customi[sz]e|personali[sz]e|configure|settings|preferences|change (?:your|how you|the way you)|(?:make|want) (?:some )?changes to you)\b", re.I)
_SLEEP = {"bye", "goodbye", "good bye", "see you", "see you later", "go to sleep", "go back to sleep", "stand by", "standby", "that's all", "thats all", "talk later"}

def conversational_command(text: str) -> str:
    """Discard a brief conversational lead-in only before an explicit command."""
    stripped = re.sub(r"^(?:(?:okay|ok|alright|right|great|nice|if great|now|thanks)[,!.]\s*|(?:now|okay|ok|alright)\s+(?=(?:can|could|would|will|you|open|launch|start|close|search|find|download|install)\b))+", "", text.strip(), flags=re.I)
    stripped = re.sub(r"^you\s+(?=(?:open|launch|start|close|search|download|install)\b)", "", stripped, flags=re.I)
    repeated = re.fullmatch(r"(?:open|launch|start)\s+(?:it|that app)(?:\s+for me)?\s*,\s*((?:open|launch|start)\s+.+)", stripped, re.I)
    return repeated[1] if repeated else stripped

def sleep_request(text: str) -> bool:
    return re.sub(r"(?:^forge[, ]+|[, ]+forge$)", "", text.casefold().strip(" .!?")) in _SLEEP


def greeting(config, *, startup: bool = False, now: datetime | None = None) -> str:
    name = config.user_name.strip()
    address = f", {name}" if name else ""
    if not startup:
        return f"Hey{address}! How can I help?"
    hour = (now or datetime.now()).hour
    period = "morning" if hour < 12 else "afternoon" if hour < 18 else "evening"
    honorific = {"male": "sir", "female": "ma'am"}.get(config.user_gender, "")
    salutation = f", {honorific}" if honorific else ""
    return f"Hey {name}, good {period}{salutation}. It's nice to see you." if name else f"Good {period}{salutation}. It's nice to see you."


def arithmetic_answer(text: str) -> str | None:
    match = _ARITHMETIC.fullmatch(text.strip())
    if match is None:
        return None
    operations = {"+": operator.add, "plus": operator.add, "-": operator.sub, "minus": operator.sub,
                  "*": operator.mul, "×": operator.mul, "times": operator.mul, "multiplied by": operator.mul,
                  "/": operator.truediv, "÷": operator.truediv, "divided by": operator.truediv}
    try:
        result = operations[match[2].casefold()](Decimal(match[1]), Decimal(match[3]))
        return format(result.normalize(), "f")
    except (DivisionByZero, InvalidOperation):
        return "Cannot divide by zero."


def app_query(text: str) -> str | None:
    text = conversational_command(text)
    match = _OPEN.fullmatch(text.strip())
    if not match:
        return local_app_query(text)
    name = re.sub(r"^(?:the|my)\s+", "", match.group(1).strip(), flags=re.I)
    name = re.sub(r"(?:(?:,\s*|\s+)(?:for me|on my (?:computer|device|pc|system|laptop)|please))+$", "", name, flags=re.I)
    name = re.sub(r"\s*,\s*(?:i (?:don't|do not|can't) know how to (?:do it|open it)|please|thanks|thank you)$", "", name, flags=re.I)
    if normalize(name) in {"your settings", "forge settings"}:
        return None
    if re.search(r"\b(?:and|then|project|directory|terminal command)\b", name, re.I) or (
        re.search(r"\b(?:file|folder)\b", name, re.I) and name.casefold() not in {"file manager", "files", "file explorer", "folder manager"}
    ):
        return None
    return name if name.casefold() in {"browser", "web browser"} else canonical_app_name(name)


def app_acquisition_request(text: str) -> str | None:
    """Extract a single application from a direct install or download request."""
    match = _APP_ACQUISITION.fullmatch(conversational_command(text).strip(" \t\r\n.!?"))
    if match is None:
        return None
    name = re.sub(r"^(?:me\s+)?(?:the\s+)?", "", match[1].strip(), flags=re.I)
    name = re.sub(r"\s+(?:or (?:find|suggest|recommend)(?: me)? (?:an? |some )?alternatives?)$", "", name, flags=re.I)
    name = re.sub(r"(?:\s+(?:for me|please|on (?:my (?:computer|device|pc|laptop|system|machine)|linux|windows)|on this (?:computer|device|pc|laptop|system|machine)))+$", "", name, flags=re.I)
    name = re.sub(r"\s+(?:app|application)$", "", name, flags=re.I).strip()
    if not re.fullmatch(r"[\w .+'-]{1,64}", name) or name.startswith("-"):
        return None
    if re.search(r"\b(?:and|then|using|with|from|into|in|dependencies|requirements|packages|library|libraries|pip|npm|project|file|files|folder|script)\b", name, re.I):
        return None
    return name


def browser_search_request(text: str) -> tuple[str, str, str] | None:
    """Recognize an explicitly requested visible browser search, not inferred research."""
    text = conversational_command(text)
    compound = re.fullmatch(r"^" + _POLITE + r"(?:open(?: up)?|launch|start)\s+(?:the |my )?(.+?)\s+(?:and|then|to)\s+(?:search(?: for)?|look up|google)\s+(.+)", text, re.I)
    named = re.fullmatch(r"^" + _POLITE + r"search(?: for)?\s+(.+)\s+(?:in|on|using)\s+(?:the |my )?(.+)", text, re.I)
    if compound or named:
        name, query = (compound[1], compound[2]) if compound else (named[2], named[1])
        name = canonical_app_name(name.strip(" .!?"))
        if browser_request(name) or normalize(name).endswith("browser"):
            provider = "google" if compound and re.search(r"\b(?:and|then|to)\s+google\b", text, re.I) else "duckduckgo"
            return name, query.strip(" ."), provider
        if normalize(name) == "google":
            return "browser", query.strip(" ."), "google"
    direct = re.fullmatch(r"^" + _POLITE + r"(google|search (?:the web|the internet|online|in (?:the )?browser))(?: for)?\s+(.+)", text, re.I)
    if direct:
        return "browser", direct[2].strip(" ."), "google" if direct[1].casefold()=="google" else "duckduckgo"
    basic = re.fullmatch(r"^" + _POLITE + r"search for\s+(.+)", text, re.I)
    if basic and named is None and not re.search(r"\b(?:in (?:my |the )?(?:file|folder|directory)|on my (?:computer|device))\b", basic[1], re.I):
        return "browser", basic[1].strip(" ."), "duckduckgo"
    return None


def application_search_request(text: str) -> tuple[str, str] | None:
    """Recognize a named in-app query independently of a browser or model."""
    text = conversational_command(text)
    match = re.fullmatch(r"^" + _POLITE + r"(?:search(?: for)?|look up|find)\s+(.+?)\s+(?:in|on|using)\s+(?:the |my )?([^/\\:;\r\n]{1,64})", text, re.I)
    compound = re.fullmatch(r"^" + _POLITE + r"(?:open(?: up)?|launch|start)\s+(?:the |my )?(.+?)\s+(?:and|then|to)\s+(?:search(?: for)?|look up|find)\s+(.+)", text, re.I)
    if not (match or compound):
        return None
    name, query = (compound[1], compound[2]) if compound else (match[2], match[1])
    name = canonical_app_name(name.strip(" .!?"))
    if browser_request(name) or re.search(r"\b(?:file|folder|directory|computer|device|project)\b", name, re.I):
        return None
    return name, query.strip(" .!?")

def explicit_file_request(text: str) -> tuple[str, str, dict] | None:
    """Handle exact, user-selected text file edits without creating a separate project."""
    path = r'(?:"([^"]+)"|([^\r\n]+?))'
    # A single spoken request can identify and edit exactly one file.
    opened_patch = re.fullmatch(r"^" + _POLITE + r'open\s+(?:the )?file\s+' + path + r'\s+(?:and|then)\s+replace\s+"([^"]+)"\s+with\s+"([^"]*)"[.!?]?', text.strip(), re.I)
    if opened_patch:
        return "patch_file", (opened_patch[1] or opened_patch[2]).strip(), {"find": opened_patch[3], "replace": opened_patch[4], "count": 1}
    opened_append = re.fullmatch(r"^" + _POLITE + r'open\s+(?:the )?file\s+' + path + r'\s+(?:and|then)\s+(?:append|add)\s+"([^"]*)"[.!?]?', text.strip(), re.I)
    if opened_append:
        return "append_file", (opened_append[1] or opened_append[2]).strip(), {"content": opened_append[3], "parents": False}
    read = re.fullmatch(r"^" + _POLITE + r"(?:read|open)\s+(?:the )?file\s+" + path, text.strip(), re.I)
    if read and app_query(text) is None:
        return "read_file", (read[1] or read[2]).strip(), {}
    patch = re.fullmatch(r"^" + _POLITE + r'replace\s+"([^"]+)"\s+with\s+"([^"]*)"\s+in\s+(?:the )?file\s+' + path, text.strip(), re.I)
    if patch:
        return "patch_file", (patch[3] or patch[4]).strip(), {"find":patch[1], "replace":patch[2],"count":1}
    append = re.fullmatch(r"^" + _POLITE + r'append\s+"([^"]*)"\s+to\s+(?:the )?file\s+' + path, text.strip(), re.I)
    if append:
        return "append_file",(append[2] or append[3]).strip(),{"content":append[1],"parents":False}
    return None


def close_app_query(text: str) -> str | None:
    text = conversational_command(text).strip(" \t\r\n.!?।！？。")
    if compound_request(text):
        return None
    for pattern in _CLOSE:
        match = re.fullmatch(pattern, text, re.I)
        if match and re.fullmatch(r"[^/\\:;\r\n]{1,64}", match[1]):
            return canonical_app_name(match[1])
    return None


class Assistant:
    def __init__(
        self, service: PlanService, *, graphical: bool = True,
        consent: Callable[[ConsentRequest], bool] | None = None,
        choose_application: Callable[[list[Application]], Application | None] | None = None,
        open_settings: Callable[[], None] | None = None,
    ) -> None:
        self.service = service
        self.graphical = graphical
        self.language = conversation_code(service.config.conversation_language, fallback=service.config.interface_language)
        self.consent = consent or (lambda request: ask(request, graphical=graphical, language=self.language, theme=self.service.config.interface_theme))
        self.notify = lambda title, detail: notify(tr(self.language, title), detail, graphical=graphical, language=self.language, theme=self.service.config.interface_theme)
        self.researcher = Researcher(service, self.consent, self.notify)
        self.researcher.language = self.language
        self.last_question: str | None = None
        self.last_research: ResearchResult | None = None
        self.transparent_research = False
        self.desktop: NativeDesktop | None = None
        self._apps: list[Application] | None = None
        self._update_stop = threading.Event()
        self._update_worker: threading.Thread | None = None
        self.authorization_pending = False
        self.choose_application = choose_application
        self.open_settings = open_settings
        self.conversation: list[dict[str, str]] = []
        self.last_decision: dict = {}
        self.last_application: str | None = None
        self.last_action_failure: str | None = None
        self.runtime_muted: Callable[[], bool] | None = None

    def _decision(self, route: str, reason: str, **details: object) -> None:
        self.last_decision = {"route": route, "reason": reason, **details}

    def _application_action(self, name: str, action: Callable[[], str]) -> str:
        self.last_application = name
        self.last_action_failure = None
        try:
            return action()
        except ForgeError as exc:
            self.last_action_failure = str(exc)
            raise

    def set_language(self, detected: str | None = None, text: str = "") -> str:
        config = self.service.config
        self.language = conversation_code(config.conversation_language, text, detected=detected, fallback=self.language)
        self.researcher.language = self.language
        return self.language

    def _pause_for_authorization(self) -> None:
        self.authorization_pending = True

    def finish_authorization(self, text: str) -> bool:
        if clean_text(text) in {"authorization complete", "cancel authorization", "प्रमाणीकरण पूरा भयो", "प्रमाणीकरण रद्द", "प्रमाणीकरण पूर्ण", "认证完成", "取消授权", "autorización completa", "cancelar autorización", "autorisation terminée", "annuler autorisation", "autorizzazione completata", "annulla autorizzazione"}:
            self.authorization_pending = False
            return True
        return False

    def start_update_checks(self) -> None:
        if not self.service.config.update_checks or self._update_worker is not None:
            return
        self._update_worker = threading.Thread(target=self._check_cached_updates, daemon=True)
        self._update_worker.start()

    def close(self, *, cleanup: bool = True) -> None:
        self._update_stop.set()

    def close_work_apps(self) -> str:
        if self.desktop is None:
            return tr(self.language, "No Forge-opened work windows need closing.")
        closed, pending = self.desktop.close_owned()
        return self._close_summary(closed, pending)

    def _close_summary(self, closed: int, pending: int) -> str:
        if pending:
            return tr(self.language, "Closed {closed} work windows. {pending} may need your attention to save changes.", closed=closed, pending=pending)
        if closed:
            return tr(self.language, "Closed {closed} Forge-opened work windows.", closed=closed)
        return tr(self.language, "No Forge-opened work windows need closing.")

    def _close_app(self, name: str) -> str:
        if not self.service.config.desktop_control:
            return tr(self.language, "Visible desktop control is disabled in settings.")
        self._apps = installed_apps()
        matches = [app for app in self.apps if app.matches(name)]
        if len(matches) != 1:
            return tr(self.language, "Choose one exact installed application to close.")
        if self.desktop is None:
            self.desktop = NativeDesktop(self.service.config)
        app = matches[0]
        closed, pending = self.desktop.close_owned(app)
        if closed or pending:
            return self._close_summary(closed, pending)
        if self.desktop.close_active(app):
            return tr(self.language, "Requested normal closure of {app}. Follow any save prompt.", app=app.name)
        return tr(self.language, "Bring {app} to the foreground to close it safely.", app=app.name)

    def _check_cached_updates(self) -> None:
        config = self.service.config
        path = config.data_dir / "notifications" / "update-notices.json"
        while not self._update_stop.is_set():
            try:
                updates = flatpak_updates(lambda _: False, online=False)
                if updates and not self._update_stop.is_set():
                    previous = read_json(path) if path.is_file() else []
                    previous = previous if isinstance(previous, list) else []
                    identities = [f"{item.app_id}:{item.system}" for item in updates]
                    new = [item for item, identity in zip(updates, identities, strict=True) if identity not in previous]
                    if new:
                        self.notify("Application updates available", ", ".join(item.name for item in new)[:180])
                        path.parent.mkdir(parents=True, exist_ok=True)
                        write_json(path, sorted(set(identities)))
            except (ForgeError, OSError, TypeError):
                pass
            self._update_stop.wait(config.update_check_interval_minutes * 60)

    @property
    def apps(self) -> list[Application]:
        if self._apps is None:
            self._apps = installed_apps()
        return self._apps

    @property
    def vocabulary(self) -> str:
        custom = self.service.config.voice_hotwords.split(",")
        language = getattr(self, "language", conversation_code(self.service.config.conversation_language))
        common = {"calculator", "terminal", "text editor", "file manager"}
        def capability(app: Application) -> str | None:
            return next((label for label in (app.name, *app.aliases) if label.casefold() in common), None)
        preferred = sorted(self.apps, key=lambda app: (
            not app.browser,
            capability(app) is None,
            not (" " not in app.name and any(character.isupper() for character in app.name[1:])),
            len(app.name),
        ))
        phrases = []
        for app in preferred:
            name = capability(app) or app.name
            if app.browser:
                name = re.sub(r"\s+(?:web\s+)?browser$", "", name, flags=re.I)
            if app.browser or capability(app) is not None or (" " not in name and any(character.isupper() for character in name[1:])):
                phrases.append(spoken_command(language, name))
                if language == "ne":
                    phrases.append(f"{name} खोल")
        words: list[str] = []
        seen: set[str] = set()
        verbs = {"ne": "खोल, खोल्नुहोस्, खोल्दे", "hi": "खोलो, खोलिए", "zh": "打开, 启动", "es": "abre, inicia", "fr": "ouvre, lance", "it": "apri, avvia", "en": "Open, launch, start"}
        for raw in [*custom, verbs[language], *phrases, *(app.name for app in preferred)]:
            name = raw.strip()
            if name and name.casefold() not in seen and len(", ".join([*words, name])) <= 240:
                words.append(name)
                seen.add(name.casefold())
        return ", ".join(words)

    def _alternative(self, choices: list[Application]) -> Application | None:
        if getattr(self, "choose_application", None) is not None:
            return self.choose_application(choices)
        print(tr(self.language, "Installed alternatives:"))
        for index, app in enumerate(choices, 1):
            print(f"  {index}. {app.name}")
        try:
            selected = input(tr(self.language, "Choose a browser number, or Enter to cancel: ")).strip()
            if selected.isdecimal() and 1 <= int(selected) <= len(choices):
                return choices[int(selected) - 1]
        except EOFError:
            pass
        return None

    def suggest_spoken_app(self, text: str) -> str | None:
        """Offer an explicit correction for a recognized app with an unclear verb."""
        if browser_search_request(text) is not None or application_search_request(text) is not None or explicit_file_request(text) is not None or app_acquisition_request(text) is not None:
            return None
        request = app_query(text)
        if close_app_query(text) or _QUESTION.search(text) or compound_request(re.sub(r"^and\s+", "", text, flags=re.I)):
            return None
        if request is not None and (browser_request(request) or any(app.matches(request) for app in self.apps)):
            return None
        label = normalize(text)
        if not label or len(label.split()) > 6:
            return None
        language = getattr(self, "language", "en")
        name = canonical_app_name(re.sub(r"^(?:and|on|oh|up|opened|opening)\s+", "", label))
        matches = [app for app in self.apps if app.matches(name)] if request is None else []
        if len(matches) == 1:
            app = matches[0]
            spoken = next((alias for alias in app.aliases if normalize(alias) == normalize(name)), app.name)
            return spoken_command(language, spoken)
        catalog = []
        for app in self.apps:
            names = [app.name, *app.aliases, *aliases_for_app(app.name)]
            canonical = next((item for item in ("Firefox", "Brave", "TLauncher", "Calculator", "File Manager", "Terminal", "Text Editor", "Chrome", "Microsoft Edge") if app.matches(item)), None)
            if canonical:
                names.extend(aliases_for_app(canonical))
            catalog.append((canonical or app.name, [normalize(item) for item in names]))
        if request is None and re.search(r"खोल|open|launch|打开|启动|abre|ouvre|apri", label, re.I):
            mentioned = [canonical for canonical, names in catalog if any(item and f" {item} " in f" {label} " for item in names)]
            if len(set(mentioned)) == 1:
                return spoken_command(language, mentioned[0])
        # Only compare short, explicit or partial native app requests. A fuzzy
        # candidate is a confirmation choice, never a desktop action.
        if request is None and (language not in {"ne", "hi"} or len(label.split()) != 1):
            return None
        needle = normalize(request or label).replace(" ", "")
        if len(needle) >= 4:
            scores = sorted(((max(SequenceMatcher(None, needle, item.replace(" ", "")).ratio() for item in names), canonical)
                             for canonical, names in catalog), reverse=True)
            if scores and scores[0][0] >= .76 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= .09):
                return spoken_command(language, scores[0][1])
        return None

    def _open(self, name: str) -> str:
        # Refresh inventory before an action, since apps may have been installed or removed.
        self._apps = installed_apps()
        _logger.info("assistant.open.request app=%s installed_entries=%s",name,len(self._apps))
        generic = normalize(name) in {"browser", "web browser"}
        available = any(app.matches(name) or generic and app.browser for app in self.apps)
        if not available:
            if browser_request(name):
                choices = [app for app in self.apps if app.browser]
                if choices:
                    alternative = self._alternative(choices)
                    if alternative is not None:
                        name = alternative.name
                        available = True
            if not available:
                return self._download_app(name)
        if not self.service.config.desktop_control:
            return tr(self.language, "Visible desktop control is disabled in settings.")
        if self.desktop is None:
            self.desktop = NativeDesktop(self.service.config)
        return open_visible(name, self.service.config, backend=self.desktop, apps=self.apps,
                            choose_alternative=self._alternative, language=self.language)

    def _search_browser(self, name: str, query: str, provider: str) -> str:
        if not self.service.config.desktop_control:
            return "Visible desktop control is disabled in settings."
        self._apps = installed_apps()
        if self.desktop is None:
            self.desktop = NativeDesktop(self.service.config)
        return open_browser_search(name, query, self.service.config, backend=self.desktop, apps=self.apps,
                                   choose_alternative=self._alternative, provider=provider)

    def _search_application(self, name: str, query: str) -> str:
        if not self.service.config.desktop_control:
            return "Desktop control is disabled in Settings."
        self._apps = installed_apps()
        targets = [app for app in self.apps if app.matches(name)]
        if len(targets) != 1:
            return f"I couldn't find one installed application named {name}."
        if targets[0].browser:
            return self._search_browser(targets[0].name, query, "duckduckgo")
        if self.desktop is None:
            self.desktop = NativeDesktop(self.service.config)
        return open_application_search(targets[0], query, self.service.config, backend=self.desktop, apps=self.apps)

    def _edit_file(self, operation: str, raw_path: str, arguments: dict) -> str:
        # The named file is the whole authorized scope. Reuse the tool shield
        # and exact replacement checks instead of letting a planner infer other files.
        path = Path(raw_path).expanduser()
        if ".." in path.parts or not path.is_file() or path.is_symlink():
            return "Specify the exact path to an existing regular text file."
        path = path.absolute()
        context = ToolContext(path.parent, self.service.config)
        result = self.service.registry.dispatch(operation, {"path":path.name, **arguments}, context,
            consent=ConsentManager(self.service.config, yes=True, prompt=self.consent))
        _logger.info("assistant.file_action operation=%s success=%s", operation,result.ok)
        if not result.ok:
            return result.error or "The requested file action failed."
        if operation == "read_file" and isinstance(result.data,dict):
            return str(result.data.get("content",""))[:4000] or "The file is empty."
        return f"I updated {path.name} as requested."

    def _download_app(self, name: str, *, authorized_search: bool = False) -> str:
        from forge.app_download import AppDownloader
        return AppDownloader(self.service.config, self.consent, getattr(self, "choose_application", None)).find_and_download(name, authorized_search=authorized_search)

    def _research(self, question: str, *, deep: bool = False, transparent: bool = False,
                  source_urls: list[str] | None = None, authorized_by_request: bool = False) -> str:
        self._decision("research", "Explicit research request" if authorized_by_request else "Relevant information required external verification",
                       deep=deep, transparent=transparent or getattr(self, "transparent_research", False), authorized=authorized_by_request)
        self.last_question = question
        self.researcher.language = self.language
        previous = self.researcher.consent
        if authorized_by_request:
            # The user's explicit research request authorizes the bounded
            # search and its validated public sources. Summary saving remains a choice.
            self.researcher.consent = lambda request: True if request.tool in {"research_search", "research_sources"} else previous(request)
        try:
            self.last_research = self.researcher.research(question, deep=deep, transparent=transparent or getattr(self, "transparent_research", False), source_urls=source_urls)
            self.last_decision["sources_reviewed"] = len(getattr(self.last_research, "sources", ()))
            return self.last_research.answer
        finally:
            self.researcher.consent = previous

    def _self_description(self) -> str:
        config = self.service.config
        capabilities = ["have conversations", "answer questions", "plan and build projects"]
        if config.desktop_control:
            capabilities.append("operate installed desktop applications")
        if config.research_enabled:
            capabilities.append("research online with permission")
        if config.app_download_enabled:
            capabilities.append("find and download trusted applications with permission")
        return f"I am Forge, your local personal assistant. I can {', '.join(capabilities[:-1])}, and {capabilities[-1]}."

    def _self_answer(self, text: str) -> str | None:
        config = self.service.config
        question = text.casefold().strip(" .!?")
        if question in {"what is my name", "what's my name", "do you know my name", "who am i"}:
            return f"You asked me to call you {config.user_name}." if config.user_name else "You haven't set a name in my personalization settings yet."
        if question in {"are you self aware", "are you self-aware", "do you know yourself", "what do you know about yourself", "do you know what you are"}:
            return "I know my configured models, voice, enabled capabilities, and conversation state. You can ask me about any of those."
        identity = bool(re.search(r"\b(?:you|your|yourself|forge)\b", question))
        if question in {"what is forge", "what is your purpose", "what are you for", "who is forge", "who are you", "what are you", "introduce yourself", "tell me about yourself", "tell me about forge", "what do you do", "what can you do", "what are your capabilities", "what can forge do"} or (
            identity and re.search(r"\b(?:your (?:capabilities|features)|forge(?:'s)? (?:capabilities|features)|what can (?:you|forge) do|what are you capable of)\b", question)
        ):
            return self._self_description()
        if not identity or re.match(r"^" + _POLITE + r"(?:research|search|look up|download|open|launch|build|create|write|install|run|delete)\b", question, re.I):
            return None
        if re.search(r"\b(?:your version|version of forge|what version (?:are|is|do)|which version)\b", question):
            return f"I am Forge version {__version__}, running on {platform.system()}."
        if re.search(r"\b(?:what (?:os|operating system|platform) (?:are|do|is)|where (?:are you|is forge) (?:installed|running))\b", question):
            return f"I am running on {platform.system()}. My source is installed at {Path(__file__).resolve().parents[1]}." if "installed" in question else f"I am running on {platform.system()}."
        if re.search(r"\b(?:model|models|llm|brain|backend)\b", question) and re.search(r"\b(?:what|which|using|use|run|power|powered)\b", question):
            chat = config.model_chat or config.model_fast
            if chat == config.model_plan == config.model_fast:
                return f"I use {chat} for conversation and projects through {config.llm_provider}."
            if config.model_plan == config.model_fast:
                return f"I use {chat} for conversation and {config.model_plan} for projects through {config.llm_provider}."
            return f"I use {chat} for conversation, {config.model_plan} for planning, and {config.model_fast} for fast tasks through {config.llm_provider}."
        if re.search(r"\b(?:your (?:voice|speaker|speech)|(?:what|which) (?:voice|speaker) (?:do|are|does|is)|how (?:do|does) (?:you|forge) sound)\b", question):
            engine = "Kokoro, with Piper available as a fallback" if config.voice_tts_engine == "auto" else config.voice_tts_engine.capitalize()
            return f"My configured voice is {config.voice_name}, using {engine}. My speaking speed is {config.voice_speed_percent} percent. You can hear or change it in Settings."
        if re.search(r"\b(?:wake (?:word|phrase)|call word|activate|wake you|wake up)\b", question):
            if config.voice_wake_word:
                return f"My wake phrase is {config.voice_wake_phrase}. You can also open my control panel from the application menu."
            return "Wake listening is disabled in my settings. You can use the Speak button or type a request in my control panel."
        if re.search(r"\b(?:are you listening|do you listen|always listening|your microphone|record (?:my|our) (?:voice|speech|audio)|do you record|your recording)\b", question):
            muted = self.runtime_muted() if self.runtime_muted is not None else config.voice_microphone_muted
            state = "My microphone is muted." if muted else "Wake listening is enabled." if config.voice_wake_word else "Wake listening is disabled."
            return state + " I process wake speech locally in memory and listen for follow-up requests after activation. I discard raw microphone recordings."
        if re.search(r"\b(?:your (?:memory|data|privacy)|how do you (?:store|remember|save)|where do you (?:store|save)|work offline|are you offline|are you online|do you (?:use|need) (?:the )?internet|can you (?:access|browse) (?:the )?(?:internet|web)|connected to (?:the )?internet)\b", question):
            if "memory" in question or "data" in question or re.search(r"\b(?:store|save|remember)\b", question):
                return "I keep my learned facts, project history and settings in local files. You can review or forget stored facts in Settings. I do not keep raw microphone recordings."
            if config.llm_provider == "ollama" and config.llm_url.rstrip("/") in {"http://localhost:11434", "http://127.0.0.1:11434"}:
                return "My language models, speech recognition and voice work locally once downloaded. I ask before accessing the internet for research or application downloads."
            return "My speech recognition and voice run locally. My language model uses the endpoint you configured. I ask before accessing the internet for research or application downloads."
        if re.search(r"\b(?:how (?:do|does) (?:you|forge) work|how (?:are|is) (?:you|forge) built|how do you think)\b", question):
            return "I recognize speech using local Whisper, route ordinary conversation to my language model, and use my project planner for explicit work requests. I speak using an offline neural voice and ask for authorization before consequential actions."
        if re.search(r"\b(?:your name|what are you called|what do i call you)\b", question):
            return "My name is Forge."
        if question in {"who made you", "who created you", "who built you"}:
            return "Forge is the local assistant project you are developing. I run the installed Forge source code with your configured Ollama and speech models."
        return None

    def _question(self, question: str) -> str:
        self.last_question = question
        if _FRESH.search(question) and _QUESTION.search(question):
            return self._research(question)
        # Previously corroborated evidence for this exact historical question
        # can be returned without starting embeddings, inference or a new search.
        try:
            key = "research:" + sha256(question.strip().casefold().encode()).hexdigest()[:20]
            fact = self.service.memory.facts.all().get(key)
            value = fact.value if fact is not None else None
            if isinstance(value, dict) and value.get("verification") == "corroborated source excerpts" and isinstance(value.get("question"), str) and clean_text(value["question"]) == clean_text(question):
                claims, sources = value.get("claims", []), value.get("sources", [])
                if isinstance(claims, list) and isinstance(sources, list):
                    statements = [claim["statement"] for claim in claims if isinstance(claim, dict) and isinstance(claim.get("statement"), str)]
                    links = list(dict.fromkeys(source["url"] for source in sources if isinstance(source, dict) and isinstance(source.get("url"), str)))
                    if statements and len(links) >= 2:
                        self._decision("verified_memory", "Exact question matched previously corroborated evidence", sources=len(links))
                        return tr(self.language, "Verified source evidence") + "\n" + "\n".join(statements + links)
        except ForgeError:
            pass
        try:
            facts = self.service.memory.search(question, timeout=2.0) if re.search(r"\b(?:remember|recall|my name|my preferences|my project|previous project)\b", question, re.I) else None
            context = [{"key": hit.fact.key, "value": hit.fact.value} for hit in facts.hits] if facts else []
        except ForgeError:
            context = []
        provider = self.service.router.provider_for(TaskType.THINK)
        config = self.service.config
        if config.model_chat and isinstance(provider, (OllamaProvider, OpenAICompatibleProvider)):
            provider = replace(provider, model=config.model_chat)
        self._decision("conversation_model", "No direct action or stored answer matched; selected conversation provider",
                       provider=config.llm_provider, model=getattr(provider, "model", config.model_chat or config.model_fast),
                       recent_turns=len(self.conversation), memory_matches=len(context))
        if isinstance(provider, OllamaProvider):
            compact = any(marker in provider.model.casefold() for marker in (":0.5b", ":1b", ":1.5b"))
            if compact and self.language != "en" and _FACTUAL.search(question):
                # Very small models can sound fluent despite inventing facts in
                # underrepresented languages. Require evidence for factual queries.
                return self._research(question)
            provider = replace(provider, timeout=min(provider.timeout, 45), temperature=.3,
                               context_tokens=min(provider.context_tokens or 1536, 1536))
        try:
            if isinstance(provider, (OllamaProvider, OpenAICompatibleProvider)):
                system = ("You are Forge, a friendly personal assistant. Reply directly in one to three helpful sentences. "
                          "If a factual answer needs information you lack, reply NEED_RESEARCH. "
                          "For conversation or advice, answer naturally. Never claim to have performed actions. "
                          f"Language: {LANGUAGES[self.language].name}. Style: {config.assistant_style[:200]}.")
                system += f" You use {config.llm_provider}. Your chat model is {config.model_chat or config.model_fast}; your project model is {config.model_plan}. Only describe capabilities you actually have."
                if re.search(r"\b(?:you|your|yourself|forge)\b", question, re.I):
                    system += " " + self._self_description()
                if config.user_name:
                    system += f" The user's name is {config.user_name}."
                if config.assistant_rules:
                    system += f" Conversation preferences: {config.assistant_rules[:1000]}"
                recent = "\n".join(f"{key}: {value[:400]}" for turn in self.conversation[-4:] for key,value in turn.items())
                context_text = f"Relevant facts: {json.dumps(context, ensure_ascii=False)[:700]}\n" if context else ""
                history = f"Recent conversation:\n{recent}\n" if recent else ""
                prompt = f"{context_text}{history}User: {question}"
                try:
                    raw = provider.complete(system, prompt, max_tokens=72).strip()
                except LLMHTTPError as exc:
                    if exc.status_code != 404 or not isinstance(provider, OllamaProvider) or provider.model == config.model_fast:
                        raise
                    fallback = replace(provider, model=config.model_fast)
                    self.last_decision.update({"configured_model": provider.model, "model": fallback.model,
                                               "reason": "Configured conversation model unavailable; using configured fast model"})
                    raw = fallback.complete(system.replace(f"Your chat model is {provider.model}", f"Your chat model is {fallback.model}"),
                                            prompt, max_tokens=72).strip()
                response = {"answer": raw, "needs_research": not raw or raw.upper().strip(" .!?") == "NEED_RESEARCH"}
            else:
                response = parse_json(provider.complete(
                    "You are Forge, a friendly local personal assistant. Respond conversationally, thoughtfully and directly. "
                    "Use the recent turns to understand follow-up requests. Never claim to perform an action. "
                    "Use needs_research only for factual or current information you cannot answer reliably, never for small talk, advice, or conversation. "
                    "Return JSON with answer (string) and needs_research (boolean). "
                    "Set needs_research true if the answer is uncertain, requires fresh information or lacks reliable context. "
                    "Never invent sources or claim to have accessed the internet. "
                    f"Write the answer in {LANGUAGES[self.language].name} ({LANGUAGES[self.language].native}). Preserve exact technical names and code.",
                    json.dumps({"question": question, "remembered_facts": context, "recent_conversation": self.conversation[-6:],
                                "name": self.service.config.user_name, "speaking_style": self.service.config.assistant_style,
                                "conversation_preferences": self.service.config.assistant_rules}, ensure_ascii=False),
                    json_mode=True, max_tokens=256,
                ))
            if isinstance(response, dict) and response.get("needs_research") is False and isinstance(response.get("answer"), str) and response["answer"].strip():
                answer = response["answer"].strip()
                if re.search(r"\b(?:rough|bad|hard|difficult) day\b|\b(?:feel|feeling) (?:sad|tired|stressed)\b", question, re.I) and re.search(r"\b(?:can't|cannot|can not) (?:assist|help)\b", answer, re.I):
                    answer = "That sounds like a tough day. Would you like to talk about what happened or take a moment to unwind?"
                    self.last_decision["response_adjustment"] = "Supportive conversation fallback"
                self.conversation.extend([{"user": question[:1200]}, {"forge": answer[:1200]}])
                self.conversation = self.conversation[-12:]
                return answer
        except LLMConnectionError:
            self.last_decision["outcome"] = "model_connection_unavailable"
            return "The configured AI model is unavailable or still starting. Check the model connection in Settings and retry."
        except LLMHTTPError as exc:
            if exc.status_code == 404:
                self.last_decision["outcome"] = "model_not_found"
                return "The selected AI model could not be found. Prepare it in Settings and retry."
        except (LLMError, ValueError):
            pass
        if _QUESTION.search(question) and not re.match(r"^(?:how (?:are|do) you|can we|would you|do you (?:like|think|feel)|can you (?:suggest|recommend|help|tell me a joke)|what do you think)\b", question, re.I):
            return self._research(question)
        self.last_decision["outcome"] = "clarification_requested"
        return "Could you tell me a little more about what you mean?"

    def _updates(self, text: str) -> str:
        updates = flatpak_updates(self.consent, online=True)
        if not updates:
            return tr(self.language, "No application updates were found in the authorized Flatpak check.")
        if text.casefold().startswith("update "):
            query = text[7:].strip()
            matches = [item for item in updates if query.casefold() in item.name.casefold() or query.casefold() == item.app_id.casefold()]
            if len(matches) == 1:
                return update_request(matches[0], self.consent, on_handoff=self._pause_for_authorization, language=self.language)
        detail = "\n".join(f"- {item.name} ({item.app_id}) — {'system, may require administrator permission' if item.system else 'per-user'}"
                           for item in updates)
        self.notify("Application updates available", f"{len(updates)} Flatpak application(s)")
        return detail

    def route(self, text: str) -> str | None:
        """Return a direct response, or None to dispatch a full project goal."""
        text = text.strip()
        previous_route = getattr(self, "last_decision", {}).get("route")
        self._decision("direct_response", "Matched a built-in conversational response")
        lower = re.sub(r"(?:^forge[, ]+|[, ]+forge$)", "", text.casefold().strip(" .?!"))
        self.set_language(text=text)
        if self.authorization_pending:
            self._decision("authorization_handoff", "Administrator authentication belongs to the user")
            if self.finish_authorization(text):
                return tr(self.language, "Desktop and voice interaction resumed.")
            return tr(self.language, "Forge is paused while you control authentication. Close the trusted prompt, then type 'authorization complete' or 'cancel authorization'.")
        if lower in {"enable conversation logging", "disable conversation logging", "conversation logging status"}:
            from forge.diagnostics import conversation_logging_enabled, set_conversation_logging
            logs_dir = self.service.config.logs_dir
            self._decision("conversation_logging", "Explicit user request to control local debugging capture")
            if lower != "conversation logging status":
                set_conversation_logging(logs_dir, lower == "enable conversation logging")
            return f"Conversation debugging is {'enabled' if conversation_logging_enabled(logs_dir) else 'disabled'}."
        if sleep_request(text):
            self._decision("standby", "User requested goodbye or standby")
            name = self.service.config.user_name
            return f"See you later{', ' + name if name else ''}. Just call me whenever you need me."
        if lower in {"hey", "hi", "hello", "hey there", "hi there", "hello there", "good morning", "good afternoon", "good evening"}:
            return greeting(self.service.config)
        if lower in {"how are you", "how are you doing", "how's it going", "hows it going", "what's up", "whats up"}:
            return "I'm doing well, thanks for asking! How's your day going?"
        if lower in {"thanks", "thank you", "thanks forge", "thank you forge"}:
            return "You're welcome!"
        if lower in {"why", "why not", "why did that fail", "why couldn't you do that", "why can't you do that"} and previous_route in {"open_app", "close_app", "browser_search", "application_search", "action_explanation"} and getattr(self, "last_action_failure", None):
            self._decision("action_explanation", "Follow-up refers to the last recorded application failure")
            reason = self.last_action_failure
            if "user moved the pointer" in reason:
                return "I detected your mouse moving, so I stopped to leave the controls in your hands."
            if "unique visible launcher result" in reason or "unique launch result" in reason:
                return "I couldn't verify a unique launch result, so I stopped before opening the wrong application."
            if "visible application launcher" in reason:
                return "The system menu didn't become visible, so I stopped before typing into another window."
            return reason
        if re.fullmatch(r"(?:nah[,. ]+|no[,. ]+)?(?:now\s+)?(?:i'll|i will)\s+(?:just\s+)?(?:open|launch|start|do)\s+(?:it|that|it myself|that myself)", lower, re.I):
            return "All right. Let me know if you need me."
        search_request = browser_search_request(text)
        if search_request is not None:
            self._decision("browser_search", "Explicit browser search request", browser=search_request[0], provider=search_request[2])
            return self._application_action(search_request[0], lambda: self._search_browser(*search_request))
        in_app = application_search_request(text)
        if in_app is not None:
            self._decision("application_search", "Explicit search within a named application", application=in_app[0])
            return self._application_action(in_app[0], lambda: self._search_application(*in_app))
        file_request = explicit_file_request(text)
        if file_request is not None:
            self._decision("file_action", "Explicit named-file operation", operation=file_request[0])
            return self._edit_file(*file_request)
        acquisition = app_acquisition_request(text)
        if acquisition is not None:
            self._decision("app_acquisition", "Explicit installation or download request; search catalog before downloading", application=acquisition)
            _logger.info("assistant.app_acquisition app=%s", acquisition)
            if any(app.matches(acquisition) for app in installed_apps()):
                return f"{acquisition} is already installed. Ask me to open it if you'd like."
            return self._download_app(acquisition, authorized_search=True)
        if _SETTINGS.search(text) and (re.search(r"\b(?:open|show|change|customi[sz]e|personali[sz]e|configure|make|want|like|adjust)\b", text, re.I) or lower in {"settings", "preferences"}):
            self._decision("settings", "User requested assistant personalization")
            if self.open_settings is not None:
                self.open_settings()
                return "Of course. I've opened your settings so you can make changes."
            return "Open Forge Settings to personalize my voice, behavior and preferences."
        if (self_answer := self._self_answer(text)) is not None:
            self._decision("self_description", "Question matched Forge's actual configuration or capabilities")
            return self_answer
        if self.language == "en" and (answer := arithmetic_answer(text)) is not None:
            self._decision("arithmetic", "Exact arithmetic expression evaluated locally")
            return answer
        if clean_text(text) in {"close work apps", "close the work apps", "close apps you opened", "close forge opened windows", "काम सकियो बन्द गर"}:
            self._decision("close_work_apps", "Explicitly requested closing Forge-owned work windows")
            return self.close_work_apps()
        if clean_text(text) in {"done", "all done", "i'm done", "im done", "finished", "work done", "finish work"}:
            return "All right. Your applications are still available."
        if (name := close_app_query(text)) is not None:
            self._decision("close_app", "Explicit application close request", application=name)
            return self._application_action(name, lambda: self._close_app(name))
        name = app_query(text)
        if name is not None:
            if normalize(name) in {"it", "that", "that app", "the app"}:
                name = getattr(self, "last_application", None)
                if not name:
                    return "Which app should I open?"
            self._decision("open_app", "Explicit application launch request; verify installed application and launcher", application=name)
            return self._application_action(name, lambda: self._open(name))
        if clean_text(text) in {"नमस्कार", "नमस्ते", "hello", "hi", "hey", "你好", "您好", "hola", "bonjour", "salut", "ciao", "namaste", "namaskar"}:
            return LANGUAGES[self.language].sample
        if lower in {"check updates", "check for updates", "app updates", "flatpak updates", "update flatpak", "अपडेट जाँच", "अपडेट जाँच्नुहोस्", "अपडेट हेर्नुहोस्", "अपडेट चेक करो", "检查更新", "buscar actualizaciones", "vérifier les mises à jour", "controlla aggiornamenti"} or (
            lower.startswith("update ") and any(app.matches(lower[7:]) for app in self.apps)
        ):
            self._decision("app_updates", "User requested application update check")
            return self._updates(text)
        localized_update = re.fullmatch(r"(.+?)\s+(?:अपडेट गर|अपडेट गर्नुहोस्|अपडेट करो)", text, re.I) or re.fullmatch(r"(?:更新|actualiza|mets à jour|aggiorna)\s*(.+)", text, re.I)
        if localized_update and any(app.matches(canonical_app_name(localized_update[1])) for app in self.apps):
            self._decision("app_updates", "User requested application update check")
            return self._updates("update " + canonical_app_name(localized_update[1]))
        if lower in {"transparent mode", "transparency mode", "transparancy mode", "show sources", "show research", "पारदर्शी मोड", "स्रोत देखाउनुहोस्", "स्रोत देखाऊ", "स्रोत दिखाओ", "透明模式", "mostrar fuentes", "afficher les sources", "mostra fonti"}:
            self._decision("research_display", "User requested transparent research mode")
            self.transparent_research = True
            if self.last_research is None:
                return "Transparent research is enabled. Tell me what you want me to research."
            self.researcher.reveal(self.last_research)
            return self.last_research.answer
        if lower in {"disable transparent mode", "disable transparency mode", "background research mode"}:
            self._decision("research_display", "User requested background research mode")
            self.transparent_research = False
            return "Background research is enabled."
        if lower in {"research deeper", "do more research", "research in more detail", "deep research", "थप अनुसन्धान गर", "विस्तृत अनुसन्धान गर्नुहोस्", "अझ खोज", "और शोध करो", "深入研究", "investiga más", "approfondir la recherche", "approfondisci"}:
            if self.last_question is None:
                return tr(self.language, "Tell me what topic you want me to research.")
            return self._research(self.last_question, deep=True, authorized_by_request=True)
        transparent = any(term in lower for term in ("transparent mode", "transparency mode", "transparancy mode", "पारदर्शी मोड", "पारदर्शी मोडमा", "透明模式", "modo transparente", "mode transparent", "modalità trasparente"))
        if lower.startswith(("research ", "deep research ", "look up ", "search the internet ", "search online ")):
            question = re.sub(r"^(?:deep research|research|look up|search the internet|search online)\s+", "", text, flags=re.I)
            question = re.sub(r"\b(?:in )?(?:transparent|transparency|transparancy) mode\b", "", question, flags=re.I).strip(" ,")
            if not question:
                question = self.last_question or ""
            return self._research(question, deep=lower.startswith("deep research"), transparent=transparent, authorized_by_request=True) if question else tr(self.language, "What topic should I research?")
        local_research = re.fullmatch(r"(?:कृपया\s+)?(.+?)\s*(?:को बारेमा|बारे)?\s+(?:अनुसन्धान गर्नुहोस्|अनुसन्धान गर|खोज्नुहोस्|खोज|इंटरनेट पर खोजो|के बारे में शोध करो)(?:\s+पारदर्शी मोडमा)?", text, re.I)
        if local_research:
            return self._research(local_research.group(1).strip(), deep="विस्तृत" in text, transparent=transparent, authorized_by_request=True)
        local_prefix = re.match(r"^(?:研究|搜索|investiga(?:r)?|busca(?:r)?|recherche|cherche|ricerca|cerca)\s*(.+)$", text, re.I)
        if local_prefix:
            return self._research(local_prefix.group(1).strip(), transparent=transparent, authorized_by_request=True)
        if _PROJECT.match(text) and not re.search(r"\b(?:a joke|me laugh|me feel|a suggestion|a recommendation|me a story|a poem|a story)\b", text, re.I):
            self._decision("project", "Explicit project creation or change verb matched")
            return None
        return self._question(text)
