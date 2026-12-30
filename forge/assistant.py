"""Route direct user requests to desktop actions, Q&A, research or planning."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal, InvalidOperation, DivisionByZero
from difflib import SequenceMatcher
from hashlib import sha256
import json
import operator
import re
import threading
from typing import Callable

from forge.desktop import Application, NativeDesktop, browser_request, installed_apps, normalize, open_visible
from forge.errors import ForgeError, LLMConnectionError, LLMHTTPError, LLMError
from forge.i18n import tr
from forge.languages import LANGUAGES, aliases_for_app, canonical_app_name, compound_request, conversation_code, local_app_query, clean_text, spoken_command
from forge.llm.jsonmode import parse_json
from forge.llm.ollama import OllamaProvider
from forge.llm.router import TaskType
from forge.privilege import Update, flatpak_updates, update_request
from forge.research import ResearchResult, Researcher
from forge.service import PlanService
from forge.shield.consent import ConsentRequest
from forge.storage import read_json, write_json
from forge.ui.notice import ask, notify


_POLITE = r"(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?"
_OPEN = re.compile(r"^" + _POLITE + r"(?:open(?:\s+up)?|launch|start)\s+([^/\\:;\r\n]{1,64}?)(?:\s+please)?[.!?।]?$", re.I)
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
    match = _OPEN.fullmatch(text.strip())
    if not match:
        return local_app_query(text)
    name = re.sub(r"^(?:the|my)\s+", "", match.group(1).strip(), flags=re.I)
    if re.search(r"\b(?:and|then|project|directory|terminal command)\b", name, re.I) or (
        re.search(r"\b(?:file|folder)\b", name, re.I) and name.casefold() not in {"file manager", "files", "file explorer", "folder manager"}
    ):
        return None
    return name if name.casefold() in {"browser", "web browser"} else canonical_app_name(name)


def close_app_query(text: str) -> str | None:
    text = text.strip(" \t\r\n.!?।！？。")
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

    def _download_app(self, name: str) -> str:
        from forge.app_download import AppDownloader
        return AppDownloader(self.service.config, self.consent, getattr(self, "choose_application", None)).find_and_download(name)

    def _research(self, question: str, *, deep: bool = False, transparent: bool = False, source_urls: list[str] | None = None) -> str:
        self.last_question = question
        self.researcher.language = self.language
        self.last_research = self.researcher.research(question, deep=deep, transparent=transparent or getattr(self, "transparent_research", False), source_urls=source_urls)
        return self.last_research.answer

    def _question(self, question: str) -> str:
        self.last_question = question
        if _FRESH.search(question):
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
                        return tr(self.language, "Verified source evidence") + "\n" + "\n".join(statements + links)
        except ForgeError:
            pass
        try:
            facts = self.service.memory.search(question, timeout=2.0)
            context = [{"key": hit.fact.key, "value": hit.fact.value} for hit in facts.hits]
        except ForgeError:
            context = []
        provider = self.service.router.provider_for(TaskType.THINK)
        if isinstance(provider, OllamaProvider):
            compact = any(marker in provider.model.casefold() for marker in (":0.5b", ":1b", ":1.5b"))
            if compact and self.language != "en" and _FACTUAL.search(question):
                # Very small models can sound fluent despite inventing facts in
                # underrepresented languages. Require evidence for factual queries.
                return self._research(question)
            provider = replace(provider, timeout=min(provider.timeout, 30))
        try:
            response = parse_json(provider.complete(
                "Answer an ordinary question locally. Return JSON with answer (string) and needs_research (boolean). "
                "Set needs_research true if the answer is uncertain, requires fresh information or lacks reliable context. "
                "Never invent sources or claim to have accessed the internet. "
                f"Write the answer in {LANGUAGES[self.language].name} ({LANGUAGES[self.language].native}). Preserve exact technical names and code.",
                json.dumps({"question": question, "remembered_facts": context}, ensure_ascii=False),
                json_mode=True, max_tokens=256,
            ))
            if isinstance(response, dict) and response.get("needs_research") is False and isinstance(response.get("answer"), str) and response["answer"].strip():
                return response["answer"]
        except LLMConnectionError:
            return "The configured AI model is unavailable or still starting. Check the model connection in Settings and retry."
        except LLMHTTPError as exc:
            if exc.status_code == 404:
                return "The selected AI model could not be found. Prepare it in Settings and retry."
        except (LLMError, ValueError):
            pass
        return self._research(question)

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
        lower = text.casefold().strip(" .?!")
        self.set_language(text=text)
        if self.authorization_pending:
            if self.finish_authorization(text):
                return tr(self.language, "Desktop and voice interaction resumed.")
            return tr(self.language, "Forge is paused while you control authentication. Close the trusted prompt, then type 'authorization complete' or 'cancel authorization'.")
        if self.language == "en" and (answer := arithmetic_answer(text)) is not None:
            return answer
        if clean_text(text) in {"close work apps", "close the work apps", "close apps you opened", "close forge opened windows", "काम सकियो बन्द गर"}:
            return self.close_work_apps()
        if clean_text(text) in {"done", "all done", "i'm done", "im done", "finished", "work done", "finish work"}:
            return "All right. Your applications are still available."
        if (name := close_app_query(text)) is not None:
            return self._close_app(name)
        download = re.fullmatch(r"(?:please\s+)?download\s+([^/\\:;\r\n]{1,64})", text, re.I)
        if download:
            return self._download_app(download.group(1).strip())
        name = app_query(text)
        if name is not None:
            return self._open(name)
        if clean_text(text) in {"नमस्कार", "नमस्ते", "hello", "hi", "hey", "你好", "您好", "hola", "bonjour", "salut", "ciao", "namaste", "namaskar"}:
            return LANGUAGES[self.language].sample
        if lower in {"check updates", "check for updates", "app updates", "flatpak updates", "update flatpak", "अपडेट जाँच", "अपडेट जाँच्नुहोस्", "अपडेट हेर्नुहोस्", "अपडेट चेक करो", "检查更新", "buscar actualizaciones", "vérifier les mises à jour", "controlla aggiornamenti"} or (
            lower.startswith("update ") and any(app.matches(lower[7:]) for app in self.apps)
        ):
            return self._updates(text)
        localized_update = re.fullmatch(r"(.+?)\s+(?:अपडेट गर|अपडेट गर्नुहोस्|अपडेट करो)", text, re.I) or re.fullmatch(r"(?:更新|actualiza|mets à jour|aggiorna)\s*(.+)", text, re.I)
        if localized_update and any(app.matches(canonical_app_name(localized_update[1])) for app in self.apps):
            return self._updates("update " + canonical_app_name(localized_update[1]))
        if lower in {"transparent mode", "transparency mode", "transparancy mode", "show sources", "show research", "पारदर्शी मोड", "स्रोत देखाउनुहोस्", "स्रोत देखाऊ", "स्रोत दिखाओ", "透明模式", "mostrar fuentes", "afficher les sources", "mostra fonti"}:
            self.transparent_research = True
            if self.last_research is None:
                return "Transparent research is enabled. Tell me what you want me to research."
            self.researcher.reveal(self.last_research)
            return self.last_research.answer
        if lower in {"disable transparent mode", "disable transparency mode", "background research mode"}:
            self.transparent_research = False
            return "Background research is enabled."
        if lower in {"research deeper", "do more research", "research in more detail", "deep research", "थप अनुसन्धान गर", "विस्तृत अनुसन्धान गर्नुहोस्", "अझ खोज", "और शोध करो", "深入研究", "investiga más", "approfondir la recherche", "approfondisci"}:
            if self.last_question is None:
                return tr(self.language, "Tell me what topic you want me to research.")
            return self._research(self.last_question, deep=True)
        transparent = any(term in lower for term in ("transparent mode", "transparency mode", "transparancy mode", "पारदर्शी मोड", "पारदर्शी मोडमा", "透明模式", "modo transparente", "mode transparent", "modalità trasparente"))
        if lower.startswith(("research ", "deep research ", "look up ", "search the internet ", "search online ")):
            question = re.sub(r"^(?:deep research|research|look up|search the internet|search online)\s+", "", text, flags=re.I)
            question = re.sub(r"\b(?:in )?(?:transparent|transparency|transparancy) mode\b", "", question, flags=re.I).strip(" ,")
            if not question:
                question = self.last_question or ""
            return self._research(question, deep=lower.startswith("deep research"), transparent=transparent) if question else tr(self.language, "What topic should I research?")
        local_research = re.fullmatch(r"(?:कृपया\s+)?(.+?)\s*(?:को बारेमा|बारे)?\s+(?:अनुसन्धान गर्नुहोस्|अनुसन्धान गर|खोज्नुहोस्|खोज|इंटरनेट पर खोजो|के बारे में शोध करो)(?:\s+पारदर्शी मोडमा)?", text, re.I)
        if local_research:
            return self._research(local_research.group(1).strip(), deep="विस्तृत" in text, transparent=transparent)
        local_prefix = re.match(r"^(?:研究|搜索|investiga(?:r)?|busca(?:r)?|recherche|cherche|ricerca|cerca)\s*(.+)$", text, re.I)
        if local_prefix:
            return self._research(local_prefix.group(1).strip(), transparent=transparent)
        if _QUESTION.search(text) or text.endswith(("?", "？")) or re.search(r"(?:के हो|कसरी|किन|कति|कहिले|कुन|बताउनुहोस्|क्या|क्यों|कैसे|कब|多少|什么|为什么|怎么|cómo|qué|cuándo|dónde|comment|pourquoi|quand|come|perché|quando)", text, re.I):
            return self._question(text)
        return None
