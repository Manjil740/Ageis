"""Push-to-talk voice goals, local speech feedback and the optional desktop overlay."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
import re
import sys

from forge.errors import ForgeError, VoiceError
from forge.i18n import tr
from forge.languages import conversation_code
from forge.assistant import Assistant, app_query
from forge.events import Event, EventBus
from forge.planner.schema import Plan, PlanStatus, StepStatus
from forge.service import PlanService
from forge.shield.consent import ConsentRequest
from forge.ui.console import PlanConsole, print_plan
from forge.voice.local import LocalVoice, VoicePublisher, MICROPHONE_OVERLOAD
from forge.voice.overlay_client import OverlayClient
from forge.voice.state import VoiceState, VoiceUpdate


def spoken_summary(plan: Plan, language: str = "en") -> str:
    completed = sum(step.status is StepStatus.DONE for step in plan.steps)
    if plan.status is PlanStatus.DONE:
        return tr(language, "Your project is finished. I completed {done} of {total} steps.", done=completed, total=len(plan.steps))
    if plan.status is PlanStatus.READY:
        return tr(language, "I created a plan with {total} steps. It is ready for review.", total=len(plan.steps))
    if plan.status is PlanStatus.PAUSED:
        return tr(language, "The plan is paused. You can resume it from the terminal when you are ready.")
    if plan.status is PlanStatus.ABORTED:
        return tr(language, "The plan was aborted. The completed work has been saved.")
    return tr(language, "The plan stopped with an error. I saved the progress and the terminal has the details.")


def _run_goal(
    service: PlanService,
    goal: str,
    workspace: Path | None,
    *,
    yes: bool,
    no_color: bool,
    plan_only: bool,
    publish: VoicePublisher,
) -> Plan:
    publish(VoiceUpdate(VoiceState.THINKING, "Planning your project…"))
    print("Planning your goal…", flush=True)
    plan = service.create(goal, workspace)
    print(f"Plan: {plan.id}\nWorkspace: {plan.workspace}", flush=True)
    if plan_only:
        print_plan(plan, no_color=no_color)
        return plan

    events = EventBus()

    def update(event: Event) -> None:
        if event.name == "step.started":
            current = service.store.load(plan.id)
            step = next((item for item in current.steps if item.id == event.payload.get("step_id")), None)
            if step is not None:
                publish(VoiceUpdate(VoiceState.THINKING, step.title))
        elif event.name == "plan.paused":
            publish(VoiceUpdate(VoiceState.REVIEWING, "Plan paused"))

    events.subscribe("*", update)
    with PlanConsole(service.store, service.controls, events, plan.id, no_color=no_color) as console:
        def prompt(request: ConsentRequest) -> bool:
            publish(VoiceUpdate(VoiceState.REVIEWING, f"Waiting for approval: {request.tool}"))
            approved = console.prompt(request)
            publish(VoiceUpdate(VoiceState.THINKING, "Continuing the plan…" if approved else "Approval denied"))
            return approved

        completed = service.run(plan.id, yes=yes, prompt=prompt, events=events)
    print_plan(completed, no_color=no_color)
    return completed


def _status_code(plan: Plan) -> int:
    if plan.status in {PlanStatus.DONE, PlanStatus.READY}:
        return 0
    if plan.status is PlanStatus.PAUSED:
        return 3
    if plan.status is PlanStatus.ABORTED:
        return 4
    return 1


def run_voice_session(
    service: PlanService,
    *,
    workspace: Path | None = None,
    yes: bool = False,
    no_color: bool = False,
    plan_only: bool = False,
    once: bool = False,
    say: str | None = None,
    overlay: bool = True,
    reduce_motion: bool = False,
    wake_word: bool = False,
    force_plan: bool = False,
    assistant: Assistant | None = None,
) -> int:
    language = conversation_code(service.config.conversation_language, fallback=service.config.interface_language)
    with ExitStack() as stack:
        client = stack.enter_context(OverlayClient(reduce_motion=reduce_motion)) if overlay else None

        def publish(update: VoiceUpdate) -> None:
            if client is not None:
                active = update.language if update.language != "en" else language
                subtitle = update.subtitle if update.state is VoiceState.SPEAKING else tr(active, update.subtitle)
                client.send(VoiceUpdate(update.state, subtitle, update.level, active))

        voice = LocalVoice(service.config, publish)
        if say is not None:
            if not say.strip():
                raise VoiceError("Supply some text to speak")
            if hasattr(voice, "set_language"):
                voice.set_language(conversation_code(service.config.conversation_language, say, fallback=language))
            voice.speak(say)
            return 0
        engine = service.config.voice_tts_engine
        tts_ready = voice.models.language_ready(language, engine) if hasattr(voice.models, "language_ready") else (
            voice.models.piper_ready() if engine == "piper"
            else voice.models.kokoro_ready() or (engine == "auto" and voice.models.piper_ready())
        )
        if not voice.models.whisper_ready() or not tts_ready:
            raise VoiceError(
                "Offline voice assets are missing. Run forge setup --voice-models "
                "and, for Piper, forge setup --piper-models while online."
            )
        if assistant is None:
            assistant = Assistant(service, graphical=overlay)
            assistant.start_update_checks()
            stack.callback(assistant.close, cleanup=not once)
        if hasattr(voice, "hotwords"):
            voice.hotwords = assistant.vocabulary or None
        if hasattr(voice, "prewarm"):
            voice.prewarm()

        if wake_word:
            from forge.voice.wake import WAKE_PHRASE

            print(f'Wake-word mode is active. Say "{WAKE_PHRASE}", then wait for the prompt. Ctrl+C quits.')
        else:
            print(tr(language, "Forge is ready. The microphone only records after you press Enter."))
        while True:
            publish(VoiceUpdate(VoiceState.IDLE))
            try:
                if wake_word:
                    voice.wait_for_wake_word()
                    print("Wake phrase detected. Speak your goal now.", flush=True)
                else:
                    try:
                        action = input("\n" + tr(language, "Press Enter to speak a goal, or type q to quit: ")).strip().lower()
                    except EOFError:
                        return 0
                    if action in {"q", "quit", "exit"}:
                        return 0
                    if action:
                        print(tr(language, "Press Enter without typing to start recording."))
                        continue
                audio = voice.record()
                if audio is None:
                    print(tr(language, "No speech detected. Try again."))
                    if once:
                        return 1
                    continue
                goal = voice.transcribe(audio)
                del audio
                voice.release_recognition()
                if not goal:
                    issue = getattr(voice, "last_recognition", {}).get("issue")
                    print(tr(language, MICROPHONE_OVERLOAD if issue == "clipping" else "No recognizable speech. Try again."))
                    if once:
                        return 1
                    continue
                language = assistant.set_language(getattr(voice, "last_recognition", {}).get("language"), goal)
                if hasattr(voice, "set_language"):
                    voice.set_language(language)
                if hasattr(voice, "hotwords"):
                    voice.hotwords = assistant.vocabulary or None
                publish(VoiceUpdate(VoiceState.REVIEWING, goal, language=language))
                print(tr(language, "Heard: {text}", text=goal))
                suggestion = assistant.suggest_spoken_app(goal) if not plan_only and not force_plan else None
                alternatives = getattr(voice, "last_recognition", {}).get("alternatives", [])
                alternative = next((item for item in alternatives if isinstance(item, str) and item and item != goal), None)
                if alternative and not plan_only and not force_plan:
                    print(tr(language, "Alternative transcription: {text}", text=alternative))
                    primary = app_query(goal)
                    if not primary or not any(app.matches(primary) for app in assistant.apps):
                        candidate = app_query(alternative)
                        alternate_suggestion = alternative if candidate and any(app.matches(candidate) for app in assistant.apps) else assistant.suggest_spoken_app(alternative)
                        if alternate_suggestion and (suggestion is None or suggestion == alternate_suggestion):
                            suggestion = alternate_suggestion
                try:
                    prompt = tr(language, "Did you mean: {text}?", text=suggestion) + " [y/N/e] " if suggestion else tr(language, "Use this request? [y/N/e to edit] ")
                    if alternative:
                        prompt += tr(language, "[a: alternative] ")
                    if suggestion:
                        publish(VoiceUpdate(VoiceState.REVIEWING, tr(language, "Did you mean: {text}?", text=suggestion)))
                    decision = input(prompt).strip()
                    if decision.lower() == "e":
                        goal = input(tr(language, "Corrected request: ")).strip()
                        confirmed = bool(goal)
                        publish(VoiceUpdate(VoiceState.REVIEWING, goal))
                    elif decision.lower() == "a" and alternative:
                        goal = assistant.suggest_spoken_app(alternative) or alternative
                        print(tr(language, "Corrected request: ") + goal)
                        confirmed = input(tr(language, "Use this request? [y/N/e to edit] ")).strip().casefold() in {"y", "yes", "हो", "हुन्छ", "हाँ", "是", "sí", "si", "oui", "sì"}
                    else:
                        confirmed = decision.casefold() in {"y", "yes", "हो", "हुन्छ", "हाँ", "是", "sí", "si", "oui", "sì"}
                        if confirmed and suggestion:
                            goal = suggestion
                except EOFError:
                    return 0
                if not confirmed:
                    publish(VoiceUpdate(VoiceState.IDLE))
                    if once:
                        return 0
                    continue

                if not plan_only and not force_plan:
                    direct = assistant.route(goal)
                    if direct is not None:
                        language = assistant.language
                        if hasattr(voice, "set_language"):
                            voice.set_language(language)
                        print(direct, flush=True)
                        spoken = re.sub(r"\[[^\]]+\]\(https?://[^)]+\)", "", direct)
                        spoken = re.sub(r"https?://\S+", "", spoken).strip()
                        voice.speak(spoken or "The result is displayed in the terminal.")
                        while assistant.authorization_pending:
                            print("Microphone and desktop control are paused during authentication.")
                            try:
                                typed = input("After closing the trusted prompt, type 'authorization complete' or 'cancel authorization': ")
                            except EOFError:
                                return 0
                            assistant.finish_authorization(typed)
                        if once:
                            return 0
                        continue
                plan = _run_goal(
                    service, goal, workspace, yes=yes, no_color=no_color,
                    plan_only=plan_only, publish=publish,
                )
                voice.speak(spoken_summary(plan, language))
                if plan.status is PlanStatus.DONE and service.config.desktop_close_owned_apps:
                    result = assistant.close_work_apps()
                    if assistant.desktop is not None:
                        print(result, flush=True)
                if once or plan.status is not PlanStatus.DONE and plan.status is not PlanStatus.READY:
                    return _status_code(plan)
            except VoiceError as exc:
                publish(VoiceUpdate(VoiceState.ERROR, str(exc)))
                raise
            except ForgeError as exc:
                print(f"Forge: {exc}", file=sys.stderr)
                voice.speak("I could not finish that request. Check the terminal for details.")
                if once:
                    return 1
            finally:
                publish(VoiceUpdate(VoiceState.IDLE))
