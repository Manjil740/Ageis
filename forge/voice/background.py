"""Background assistant loop, independent of a terminal or GUI event loop."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import fields, replace
from pathlib import Path
from queue import Empty, Queue
import re
import logging
import threading
import time

from forge.assistant import Assistant, app_acquisition_request, app_query, browser_search_request, explicit_file_request, greeting, sleep_request
from forge.config import Config, load_config
from forge.desktop import Application, installed_apps
from forge.errors import ForgeError
from forge.events import EventBus
from forge.planner.control import ControlCommand
from forge.planner.schema import Plan, PlanStatus
from forge.service import ControlResult, PlanService
from forge.voice.local import LocalVoice, MICROPHONE_OVERLOAD
from forge.voice.session import spoken_summary
from forge.voice.state import VoiceState, VoiceUpdate
from forge.voice.wake import wake_command
from forge.ui.notice import ask
from forge.shield.consent import ConsentRequest


_logger = logging.getLogger(__name__)

def normalize_speech(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def approval_reply(text: str) -> bool | None:
    normalized = normalize_speech(text)
    if normalized in {"yes", "yes please", "yes go ahead", "go ahead", "i approve", "allow", "approve"}:
        return True
    if normalized in {"no", "no thanks", "no thank you", "deny", "cancel", "don t", "no don t"}:
        return False
    return None


class BackgroundAssistant:
    def __init__(self, root: Path, publish: Callable[[VoiceUpdate], None],
                 confirm: Callable[[str], str | None], choose: Callable[[list[Application]], Application | None],
                 notify: Callable[[str, str], None], *, open_settings: Callable[[], None] | None = None,
                 show_panel: Callable[[], None] | None = None, hide_panel: Callable[[], None] | None = None, startup: bool = False) -> None:
        self.root = root
        self.publish = publish
        self.confirm = confirm
        self.choose = choose
        self.notify = notify
        self.open_settings = open_settings
        self.show_panel = show_panel
        self.hide_panel = hide_panel
        self.startup = startup
        self._greeted = False
        self._spoken_request = False
        self._last_spoken = ""
        self._last_spoken_at = 0.0
        self.stop = threading.Event()
        self.muted = threading.Event()
        self.settings_open = threading.Event()
        self.speech_active = threading.Event()
        self.speech_interrupt = threading.Event()
        self.requests: Queue[str | None] = Queue()
        self.plan_control: ControlCommand | None = None
        self.authorization_pending = False
        self._backend_thread: threading.Thread | None = None
        self.active_plan: tuple[PlanService, str] | None = None
        self._config = self._load()
        if self._config.voice_microphone_muted:
            self.muted.set()
        self._signature = self._settings_signature()
        self._next_poll = 0.0
        self._changed = False

    @property
    def config(self) -> Config:
        return self._config

    def _load(self) -> Config:
        return replace(load_config(base_dir=self.root), conversation_language="en", interface_language="en", voice_stt_language="preferred")

    def _settings_signature(self) -> tuple[int, int]:
        def stamp(path: Path) -> int:
            try:
                return path.stat().st_mtime_ns
            except OSError:
                return 0
        return stamp(self.root / ".env"), stamp(self._config.settings_path)

    def _configuration_changed(self) -> bool:
        if self._changed:
            return True
        now = time.monotonic()
        if now >= self._next_poll:
            self._next_poll = now + 1
            self._changed = self._settings_signature() != self._signature
        return self._changed

    def _cancel_listening(self) -> bool:
        return self.stop.is_set() or self.muted.is_set() or self.settings_open.is_set() or not self.requests.empty() or self._configuration_changed()

    def set_muted(self, muted: bool) -> None:
        if muted:
            self.muted.set()
        else:
            self.muted.clear()

    def submit(self, request: str) -> None:
        if request.strip():
            self.requests.put(request.strip())

    def request_voice(self) -> None:
        self.requests.put(None)

    def stop_speaking(self) -> None:
        self.speech_interrupt.set()

    def control_project(self, command: ControlCommand) -> bool:
        active = self.active_plan
        if active is None:
            return False
        service, plan_id = active
        self.plan_control = service.controls.request(plan_id, command).command
        return True

    def shutdown(self) -> None:
        self.stop.set()
        self.stop_speaking()
        try:
            self.control_project(ControlCommand.PAUSE)
        except ForgeError:
            pass

    def _microphone_state(self, assistant: Assistant, voice: LocalVoice, *, manual: bool = False) -> str:
        if assistant.authorization_pending:
            return "Waiting for your administrator handoff"
        if self.settings_open.is_set():
            return "Microphone paused while Settings is open"
        if self.muted.is_set():
            return "Microphone muted"
        if not manual and not self._config.voice_wake_word:
            return "Wake listening disabled. Use Speak for a voice request."
        if not voice.models.whisper_ready():
            return "Prepare offline voice assets in Settings"
        return ""

    def _speak(self, voice: LocalVoice, response: str) -> None:
        if self.stop.is_set() or self.authorization_pending or not self.requests.empty() or not voice.models.language_ready("en", self._config.voice_tts_engine):
            return
        message = re.sub(r"https?://\S+", "", response).strip()
        if not message:
            return
        self.speech_interrupt.clear()
        self.speech_active.set()
        started = time.monotonic()
        _logger.info("speech.started characters=%s",len(message))
        try:
            spoken = message[:800]
            voice.speak(spoken, cancel=lambda: self.stop.is_set() or self.speech_interrupt.is_set() or not self.requests.empty())
            self._last_spoken = normalize_speech(spoken)
            self._last_spoken_at = time.monotonic()
            # Let speaker output and the OS audio buffer drain before reopening the microphone.
            self.stop.wait(.35)
        finally:
            self.speech_active.clear()
            _logger.info("speech.finished elapsed_ms=%.0f", (time.monotonic()-started)*1000)

    def _approval(self, voice: LocalVoice, request: ConsentRequest) -> bool:
        def cancelled() -> bool:
            return self.stop.is_set() or self.plan_control in {ControlCommand.PAUSE, ControlCommand.ABORT}

        if cancelled():
            return False
        _logger.info("approval.requested tool=%s risk=%s",request.tool,request.risk.value)
        if not self._spoken_request or self.muted.is_set() or not voice.models.language_ready("en", self._config.voice_tts_engine):
            return ask(request, theme=self._config.interface_theme, cancel=cancelled)

        # The native card remains available while the voice reply is captured.
        finished = threading.Event()
        voice_decided = threading.Event()
        result = [False]

        def graphical() -> None:
            try:
                result[0] = ask(request, theme=self._config.interface_theme,
                                cancel=lambda: cancelled() or voice_decided.is_set())
            finally:
                finished.set()

        threading.Thread(target=graphical, daemon=True, name="forge-approval").start()
        approved = False
        original_hints = voice.hotwords
        try:
            description = request.preview.strip() or f"Allow {request.tool.replace('_', ' ')}?"
            # Speak the consequential action alongside the reason on the card.
            if request.tool == "privilege_request":
                description += f" The requested action is {request.arguments.get('action', '')}."
            elif request.tool == "research_sources":
                urls = request.arguments.get("urls", [])
                if isinstance(urls, list):
                    from urllib.parse import urlsplit
                    description += " Sources: " + ", ".join(urlsplit(str(url)).hostname or str(url) for url in urls) + "."
            elif request.tool == "research_search":
                description += f" The topic is {request.arguments.get('query', '')}."
            elif "command" in request.arguments:
                command = request.arguments["command"]
                description += " Action: " + (" ".join(map(str, command)) if isinstance(command, list) else str(command)) + "."
            self._speak(voice, description[:650] + " Say yes to approve, or no to decline.")
            deadline = time.monotonic() + 15
            def stop_capture() -> bool:
                return cancelled() or finished.is_set() or self.muted.is_set() or self.settings_open.is_set() or time.monotonic() >= deadline
            voice.hotwords = None
            if not stop_capture():
                audio = voice.record(stop_capture)
                if audio is not None and not stop_capture():
                    reply = voice.transcribe(audio)
                    del audio
                    if not stop_capture():
                        decision = approval_reply(reply)
                        if decision is not None:
                            approved = decision
                            voice_decided.set()
            # If speech was unclear, leave the exact action card available.
            if not voice_decided.is_set():
                while not finished.wait(.15):
                    if cancelled() or self.muted.is_set() or self.settings_open.is_set():
                        voice_decided.set()
                        break
            finished.wait(3)
            return (approved if voice_decided.is_set() else result[0]) and not cancelled()
        finally:
            voice.hotwords = original_hints
            voice_decided.set()

    def _run_project(self, service: PlanService, assistant: Assistant, plan: Plan, *, resume: bool) -> str:
        self.active_plan = service, plan.id
        self.plan_control = ControlCommand.RUN
        events = EventBus()
        titles = {step.id: step.title for step in plan.steps}

        def progress(event):
            _logger.info("project.event name=%s plan=%s step=%s",event.name,plan.id,event.payload.get("step_id",""))
            if event.name == "step.started":
                title = titles.get(event.payload.get("step_id"), "Working on project…")
                self.publish(VoiceUpdate(VoiceState.THINKING, title))
            elif event.name == "plan.paused":
                self.plan_control = ControlCommand.PAUSE
                self.publish(VoiceUpdate(VoiceState.REVIEWING, "Project paused. Resume when ready."))
            elif event.name == "plan.resumed":
                self.plan_control = ControlCommand.RUN
                self.publish(VoiceUpdate(VoiceState.THINKING, "Continuing project…"))

        def consent(request):
            if self.stop.is_set():
                return False
            if request.tool == "run_tests" and re.search(r"\b(?:test|tests|testing|pytest)\b", plan.goal, re.I):
                _logger.info("approval.explicit_test_request plan=%s",plan.id)
                return True
            self.publish(VoiceUpdate(VoiceState.REVIEWING, f"Waiting for approval: {request.tool}"))
            approved = assistant.consent(request)
            self.publish(VoiceUpdate(VoiceState.THINKING, "Continuing project…" if approved else "Approval declined"))
            return approved

        events.subscribe("*", progress)
        try:
            if self.stop.is_set():
                return f"Project saved. Resume it later from Forge.\nWorkspace: {plan.workspace}"
            completed = (service.resume(plan.id, yes=True, prompt=consent, events=events) if resume else
                         service.run(plan.id, yes=True, prompt=consent, events=events))
            if isinstance(completed, ControlResult):
                return f"Resume requested for project {plan.id}."
            if completed.status is PlanStatus.PAUSED:
                summary = "The project is paused. Choose Resume last project to continue."
            elif completed.status is PlanStatus.FAILED:
                failed = next((step for step in completed.steps if step.error), None)
                summary = f"The project stopped at {failed.title}: {failed.error}" if failed else "The project stopped with an error."
            else:
                summary = spoken_summary(completed)
            return f"{summary}\nWorkspace: {completed.workspace}\nPlan: {completed.id}"
        finally:
            self.active_plan = None
            self.plan_control = None

    def _route_request(self, service: PlanService, assistant: Assistant, request: str) -> str:
        if not assistant.authorization_pending and request.casefold().strip(" .!?") in {"resume last project", "resume project", "continue last project"}:
            plan = next((item for item in service.store.list_plans()
                         if item.status in {PlanStatus.PAUSED, PlanStatus.RUNNING, PlanStatus.READY, PlanStatus.FAILED}), None)
            if plan is None:
                return "There are no unfinished projects to resume."
            return self._run_project(service, assistant, plan, resume=True)
        app = app_query(request)
        search = browser_search_request(request)
        file_action = explicit_file_request(request)
        acquisition = app_acquisition_request(request)
        if search:
            _logger.info("request.route browser_search browser=%s query_chars=%s",search[0],len(search[1]))
        elif file_action:
            _logger.info("request.route file_action=%s",file_action[0])
        elif acquisition:
            _logger.info("request.route app_acquisition app=%s", acquisition)
        elif app:
            _logger.info("request.route app=%s",app)
        else:
            _logger.info("request.route conversation_or_project text_chars=%s",len(request))
        response = assistant.route(request)
        if response is not None:
            return response
        plan = service.create(request)
        return self._run_project(service, assistant, plan, resume=False)

    def _prepare_backend(self) -> None:
        # Keep wake listening and direct desktop commands available while the
        # existing local Ollama service starts.
        if self._config.llm_provider != "ollama" or self._config.llm_url.rstrip("/") not in {"http://localhost:11434", "http://127.0.0.1:11434"}:
            return
        if self._backend_thread is not None and self._backend_thread.is_alive():
            return
        config = self._config

        def prepare() -> None:
            from forge.install_manager import _start_local_ollama
            try:
                _start_local_ollama(config, logging.getLogger(__name__).info, self.stop)
            except (ForgeError, OSError) as exc:
                if not self.stop.is_set():
                    self.notify("Local AI needs attention", str(exc))

        self._backend_thread = threading.Thread(target=prepare, daemon=True, name="forge-local-backend")
        self._backend_thread.start()

    def run(self) -> None:
        assistant: Assistant | None = None
        previous: Assistant | None = None
        cached_voice: LocalVoice | None = None
        while not self.stop.is_set():
            try:
                if self._configuration_changed():
                    updated = self._load()
                    if updated.voice_microphone_muted != self._config.voice_microphone_muted:
                        self.set_muted(updated.voice_microphone_muted)
                    self._config = updated
                    self._signature = self._settings_signature()
                    self._changed = False
                self._prepare_backend()
                service = PlanService(self._config)
                assistant = Assistant(service, graphical=True, choose_application=self.choose,
                    open_settings=self.open_settings)
                assistant.authorization_pending = self.authorization_pending
                assistant.runtime_muted = self.muted.is_set
                if previous is not None and previous.service.config.data_dir == self._config.data_dir:
                    assistant.conversation = previous.conversation
                    assistant.last_question = previous.last_question
                    assistant.last_research = previous.last_research
                    assistant.transparent_research = previous.transparent_research
                    if self._config.desktop_control and previous.desktop is not None:
                        assistant.desktop = previous.desktop
                        assistant.desktop.motion = self._config.desktop_motion_ms / 1000
                        assistant.desktop._config = self._config
                previous = None
                assistant.notify = self.notify
                assistant.researcher.notify = self.notify
                if cached_voice is not None and all(
                        getattr(cached_voice.config, field.name) == getattr(self._config, field.name)
                        for field in fields(Config) if field.name.startswith("voice_") or field.name in {"data_dir", "conversation_language", "interface_language"}):
                    voice = cached_voice
                    voice.config = self._config
                else:
                    voice = LocalVoice(self._config, self.publish)
                cached_voice = None
                voice.hotwords = assistant.vocabulary or None
                voice.start_wait_seconds = 12
                assistant.consent = lambda request: self._approval(voice, request)
                assistant.researcher.consent = assistant.consent
                assistant.start_update_checks()
                self._serve(service, assistant, voice)
                previous, cached_voice = assistant, voice
            except ForgeError as exc:
                self.publish(VoiceUpdate(VoiceState.ERROR, str(exc)))
                self.notify("Forge needs attention", str(exc))
                self.stop.wait(2)
            except Exception as exc:
                logging.getLogger(__name__).exception("Unexpected background assistant failure")
                self.publish(VoiceUpdate(VoiceState.ERROR, f"Forge encountered a {type(exc).__name__}. Retrying…"))
                self.notify("Forge needs attention", "The background assistant will retry. Check Settings if the error recurs.")
                self.stop.wait(2)
            finally:
                if assistant is not None:
                    self.authorization_pending = assistant.authorization_pending
                    assistant.close(cleanup=False)
                    assistant = None
        self.publish(VoiceUpdate(VoiceState.IDLE, "Forge stopped"))

    def _serve(self, service: PlanService, assistant: Assistant, voice: LocalVoice) -> None:
        prior_state = ""
        warmed = False
        active = False
        if self.startup and not self._greeted:
            self._greeted = True
            if self._config.startup_greeting:
                message = greeting(self._config, startup=True)
                self.notify("Forge", message)
                self._speak(voice, message)
                self.publish(VoiceUpdate(VoiceState.IDLE))
        while not self.stop.is_set() and not self._configuration_changed():
            spoken = False
            manual = False
            try:
                request = self.requests.get_nowait()
                manual = request is None
            except Empty:
                state = self._microphone_state(assistant, voice, manual=active)
                if state:
                    active = False
                    if state != prior_state:
                        self.publish(VoiceUpdate(VoiceState.IDLE, state))
                        prior_state = state
                    try:
                        request = self.requests.get(timeout=.25)
                        manual = request is None
                    except Empty:
                        continue
                else:
                    prior_state = ""
                    try:
                        if not warmed:
                            self.publish(VoiceUpdate(VoiceState.IDLE, "Preparing local voice…"))
                            voice.prewarm()
                            warmed = True
                        if active:
                            request = None
                            spoken = True
                        else:
                            wake_started = time.monotonic()
                            activation = voice.wait_for_wake_word(self._cancel_listening)
                            if activation is None:
                                continue
                            _logger.info("wake.detected inline=%s wait_ms=%.0f",bool(activation),(time.monotonic()-wake_started)*1000)
                            active = True
                            request = activation or None
                            spoken = True
                    except ForgeError as exc:
                        self._voice_error(exc)
                        continue
            prior_state = ""
            if request is None:
                blocked = self._microphone_state(assistant, voice, manual=manual or active)
                if blocked:
                    self.notify("Microphone", blocked)
                    continue
                try:
                    if not warmed:
                        voice.prewarm()
                        warmed = True
                    capture_started = time.monotonic()
                    audio = voice.record(self._cancel_listening)
                    _logger.info("microphone.capture detected=%s elapsed_ms=%.0f",audio is not None,(time.monotonic()-capture_started)*1000)
                    if audio is None:
                        active = False
                        self.publish(VoiceUpdate(VoiceState.IDLE))
                        continue
                    # Ordinary conversation uses unbiased English decoding; app names
                    # are recovered only when the first pass actually sounds like an app command.
                    original_hints = getattr(voice, "hotwords", None)
                    voice.hotwords = None
                    asr_started = time.monotonic()
                    request = voice.transcribe(audio)
                    _logger.info("recognition.finished text_chars=%s issue=%s elapsed_ms=%.0f",len(request or ""),voice.last_recognition.get("issue","none"),(time.monotonic()-asr_started)*1000)
                    primary_app = app_query(request) if request else None
                    if primary_app and original_hints and not any(app.matches(primary_app) for app in assistant.apps):
                        first = request
                        first_recognition = dict(voice.last_recognition)
                        voice.hotwords = original_hints
                        voice._capture_confirmed = True
                        alternative = voice.transcribe(audio)
                        query = app_query(alternative)
                        if query and any(app.matches(query) for app in assistant.apps):
                            voice.last_recognition.setdefault("alternatives", []).append(alternative)
                            request = first
                        else:
                            voice.last_recognition = first_recognition
                    voice.hotwords = original_hints
                    del audio
                    spoken = True
                except ForgeError as exc:
                    self._voice_error(exc)
                    continue
            if spoken:
                if self._cancel_listening():
                    continue
                if not request:
                    if voice.last_recognition.get("issue") == "clipping":
                        self.notify("Microphone", MICROPHONE_OVERLOAD)
                    elif manual:
                        self.notify("Microphone", "No clear speech recognized. Try speaking again.")
                    active = False
                    self.publish(VoiceUpdate(VoiceState.IDLE))
                    continue
                normalized = normalize_speech(request)
                if len(normalized.split()) >= 3 and time.monotonic() - self._last_spoken_at < 8 and f" {normalized} " in f" {self._last_spoken} ":
                    # A recently played response can still reach the physical microphone.
                    # Discard exact multi-word playback fragments before any dispatch.
                    self.publish(VoiceUpdate(VoiceState.IDLE))
                    continue
                inline = wake_command(request, self._config.voice_wake_phrase)
                if inline is not None:
                    request = inline or "Hello"
                if app_query(request):
                    assistant._apps = installed_apps()
                    voice.hotwords = assistant.vocabulary or None
                candidate = assistant.suggest_spoken_app(request)
                primary = app_query(request)
                if (primary or candidate) and (not primary or not any(app.matches(primary) for app in assistant.apps)):
                    for alternative in voice.last_recognition.get("alternatives", []):
                        query = app_query(alternative)
                        if query and any(app.matches(query) for app in assistant.apps):
                            candidate = alternative
                            break
                if candidate and candidate.casefold() != request.casefold():
                    # An uncertain app name is the exception to hands-free dispatch.
                    question = f"Did you mean {candidate}?"
                    self.publish(VoiceUpdate(VoiceState.REVIEWING, question))
                    self._speak(voice, question + " Say yes or no.")
                    deadline = time.monotonic() + 10
                    audio = voice.record(lambda: self._cancel_listening() or time.monotonic() >= deadline)
                    if audio is None or approval_reply(voice.transcribe(audio)) is not True:
                        active = False
                        self.publish(VoiceUpdate(VoiceState.IDLE))
                        continue
                    request = candidate
                if self._cancel_listening():
                    continue
            if self.stop.is_set():
                break
            try:
                voice.release_recognition()
                self.publish(VoiceUpdate(VoiceState.THINKING, request))
                self._spoken_request = spoken
                request_started = time.monotonic()
                lower = request.casefold().strip(" .!?")
                if lower in {"mute microphone", "mute yourself", "mute", "stop listening"}:
                    self.set_muted(True)
                    response = "Microphone muted. Open Forge from the application menu to unmute."
                    active = False
                elif lower in {"show forge", "open forge", "show controls", "open control panel"} and self.show_panel:
                    self.show_panel()
                    response = "Here are your controls."
                else:
                    response = self._route_request(service, assistant, request)
                if sleep_request(request):
                    active = False
                    if self.hide_panel:
                        self.hide_panel()
                elif spoken and not self.muted.is_set():
                    active = True
                self.authorization_pending = assistant.authorization_pending
                _logger.info("request.finished elapsed_ms=%.0f response_chars=%s",(time.monotonic()-request_started)*1000,len(response))
                self.notify("Forge", response)
                self._speak(voice, response)
                self.publish(VoiceUpdate(VoiceState.IDLE))
            except ForgeError as exc:
                _logger.warning("request.failed error=%s", exc)
                self.notify("Forge", str(exc))
                self.publish(VoiceUpdate(VoiceState.ERROR, str(exc)))
                try:
                    self._speak(voice, str(exc))
                except ForgeError as voice_exc:
                    _logger.warning("failure_feedback.speech_error=%s",voice_exc)
            finally:
                self._spoken_request = False

    def _voice_error(self, exc: ForgeError) -> None:
        _logger.warning("microphone.error %s",exc)
        self.publish(VoiceUpdate(VoiceState.ERROR, str(exc)))
        self.notify("Microphone unavailable", str(exc))
        if "overflowed" in str(exc).casefold():
            self.stop.wait(.3)
        else:
            self.set_muted(True)
