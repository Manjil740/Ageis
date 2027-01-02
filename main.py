"""Forge command-line entry point."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import replace
import json
import os
from pathlib import Path
import sys

from forge import __version__
from forge.config import load_config
from forge.doctor import optional_checks, print_checks, run_doctor, voice_benchmark
from forge.errors import ForgeError
from forge.i18n import tr
from forge.events import EventBus
from forge.planner.executor import ControlAction
from forge.planner.schema import Plan, PlanStatus
from forge.service import ControlResult, PlanService, plan_summary
from forge.setup import PROFILES, run_setup
from forge.ui.console import PlanConsole, print_plan, print_plan_list


def _display_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS,
                        help="Use plain console output")


def _execution_flags(parser: argparse.ArgumentParser) -> None:
    _display_flag(parser)
    parser.add_argument("--yes", action="store_true", default=argparse.SUPPRESS,
                        help="Automatically approve low and medium risk only")
    parser.add_argument("--parallel", type=int, choices=range(1, 9),
                        help="Maximum independent steps to run concurrently (default: serial)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="forge",
        description="Local-first autonomous project planning and execution.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--no-color", action="store_true", help="Use plain console output")
    parser.add_argument("--yes", action="store_true", help="Automatically approve low and medium risk only")
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="Check installation and provider readiness")
    doctor.add_argument("--voice", action="store_true", help="Also check optional offline speech assets and dependencies")
    doctor.add_argument("--voice-benchmark", action="store_true", help="Measure local speech synthesis and recognition without microphone recording")
    doctor.add_argument("--desktop", action="store_true", help="Also check the desktop overlay prerequisites")
    doctor.add_argument("--wake", action="store_true", help="Also check wake-word support")
    doctor.add_argument("--piper", action="store_true", help="Also check the Piper fallback")
    doctor.add_argument("--automation", action="store_true", help="Check visible desktop automation")
    _display_flag(doctor)
    setup = commands.add_parser("setup", help="Configure lightweight local models and optional voice assets")
    setup.add_argument("--profile", choices=tuple(PROFILES), default="starter")
    setup.add_argument("--apply-profile", action="store_true", help="Update the model selections in an existing .env")
    setup.add_argument("--pull", action="store_true", help="Download the effective Ollama models")
    setup.add_argument("--voice-models", action="store_true", help="Download local speech model assets")
    from forge.languages import LANGUAGES
    setup.add_argument("--voice-language", action="append", choices=tuple(LANGUAGES), help="Prepare offline assets for a selected language; repeat for more")
    setup.add_argument("--wake-models", action="store_true", help="Download local wake-word models")
    setup.add_argument("--piper-models", action="store_true", help="Download the optional Piper voice")
    _display_flag(setup)

    new = commands.add_parser("new", help="Create and execute a new plan")
    new.add_argument("goal")
    new.add_argument("--workspace", type=Path, help="Existing or new project directory; defaults to a fresh workspace")
    new.add_argument("--constraint", action="append", default=[], help="Add a planning constraint (repeatable)")
    new.add_argument("--plan-only", action="store_true", help="Persist the generated plan without executing it")
    _execution_flags(new)

    run = commands.add_parser("run", help="Execute a ready plan")
    run.add_argument("plan_id", nargs="?", help="Defaults to the latest ready plan")
    _execution_flags(run)
    resume = commands.add_parser("resume", help="Resume an interrupted or paused plan")
    resume.add_argument("plan_id")
    _execution_flags(resume)
    listing = commands.add_parser("ls", help="List plans")
    listing.add_argument("--json", action="store_true", help="Output JSON summaries")
    _display_flag(listing)
    show = commands.add_parser("show", help="Inspect a persisted plan")
    show.add_argument("plan_id")
    show.add_argument("--json", action="store_true", help="Output the complete plan JSON")
    _display_flag(show)
    for name in ("pause", "abort"):
        command = commands.add_parser(name, help=f"Request {name} for a plan")
        command.add_argument("plan_id")
        _display_flag(command)

    voice = commands.add_parser("voice", help="Speak goals and hear local neural voice feedback")
    voice.add_argument("--workspace", type=Path)
    voice.add_argument("--plan-only", action="store_true")
    voice.add_argument("--once", action="store_true", help="Record one goal and exit")
    voice.add_argument("--say", help="Speak this text without recording or creating a plan")
    voice.add_argument("--no-overlay", action="store_true", help="Use voice without the desktop bubble")
    voice.add_argument("--reduce-motion", action="store_true", help="Disable continuous overlay animations")
    voice.add_argument("--wake-word", action=argparse.BooleanOptionalAction, default=None,
                       help="Listen locally for the wake phrase before recording a goal")
    voice.add_argument("--tts-engine", choices=("auto", "kokoro", "piper"))
    voice.add_argument("--language", choices=(*LANGUAGES, "auto"), help="Session language (English supported; other choices are experimental previews)")
    _execution_flags(voice)

    overlay = commands.add_parser("overlay", help="Preview the desktop listening and speaking states")
    overlay.add_argument("--reduce-motion", action="store_true")
    commands.add_parser("ipc", help="Start the token-authenticated localhost plan service")
    settings = commands.add_parser("settings", help="Open local web settings")
    settings.add_argument("--no-browser", action="store_true")
    question = commands.add_parser("ask", help="Ask a question or request a visible desktop action")
    question.add_argument("request")
    question.add_argument("--deep", action="store_true", help="Request detailed research")
    question.add_argument("--transparent", action="store_true", help="Show research pages and evidence")
    question.add_argument("--source", action="append", help="Research an exact public source URL, repeat for additional sources")
    question.add_argument("--no-overlay", action="store_true")
    question.add_argument("--language", choices=(*LANGUAGES, "auto"))
    assistant = commands.add_parser("assistant", help="Start the interactive local assistant")
    assistant.add_argument("--no-overlay", action="store_true")
    assistant.add_argument("--language", choices=(*LANGUAGES, "auto"))
    _execution_flags(assistant)
    commands.add_parser("background", help="Run the console-free desktop assistant with wake listening and hidden controls")
    conversation_log = commands.add_parser("conversation-log", help="Control the persistent local conversation debugging log")
    conversation_log.add_argument("action", choices=("on", "off", "status"))
    return parser


def _exit_status(plan: Plan) -> int:
    if plan.status in {PlanStatus.DONE, PlanStatus.READY, PlanStatus.DRAFT}:
        return 0
    if plan.status is PlanStatus.PAUSED:
        return 3
    if plan.status is PlanStatus.ABORTED:
        return 4
    return 1


def _print_control(result: ControlResult) -> None:
    if result.pending:
        print(f"{result.command.value.capitalize()} requested for {result.plan.id}. Current status: {result.plan.status.value}.")
    else:
        print(f"{result.plan.id}: {result.plan.status.value}")


def _run_plan(service: PlanService, plan_id: str, args: argparse.Namespace, *, resume: bool = False) -> int:
    events = EventBus()
    with PlanConsole(service.store, service.controls, events, plan_id, no_color=args.no_color) as console:
        if resume:
            result = service.resume(plan_id, yes=args.yes, prompt=console.prompt, events=events)
        else:
            result = service.run(plan_id, yes=args.yes, prompt=console.prompt, events=events)
    if isinstance(result, ControlResult):
        _print_control(result)
        return 0
    print_plan(result, no_color=args.no_color)
    return _exit_status(result)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    session_lock = None
    session_path = None
    try:
        from forge.shield.process import ensure_standard_user
        ensure_standard_user()
        installed_root = Path(__file__).resolve().parent
        managed_root = installed_root if (installed_root / ".forge-install.json").is_file() else None
        if managed_root is not None and args.command == "background" and os.environ.get("FORGE_MANAGED_LAUNCH") != "1":
            # All managed entry points share the same supervisor lock.
            from forge_launch import main as launch
            return launch()
        if managed_root is not None:
            from forge.runtime import acquire_managed_session
            session_lock, session_path = acquire_managed_session(managed_root, args.command)
        if args.command == "setup":
            return run_setup(args.profile, apply_profile=args.apply_profile, pull=args.pull,
                             voice_models=args.voice_models, wake_models=args.wake_models,
                             piper_models=args.piper_models, voice_languages=args.voice_language, base_dir=managed_root)
        config = load_config(base_dir=managed_root) if managed_root is not None else load_config()
        if args.command == "conversation-log":
            from forge.diagnostics import CONVERSATION_LOG, conversation_logging_enabled, set_conversation_logging
            path = config.logs_dir / CONVERSATION_LOG
            if args.action != "status":
                path = set_conversation_logging(config.logs_dir, args.action == "on")
            print(f"Conversation logging: {'enabled' if conversation_logging_enabled(config.logs_dir) else 'disabled'}\nLog: {path}")
            return 0
        if getattr(args, "parallel", None) is not None:
            config = replace(config, parallel_workers=args.parallel)
        if getattr(args, "tts_engine", None) is not None:
            config = replace(config, voice_tts_engine=args.tts_engine)
        if getattr(args, "language", None) is not None:
            config = replace(config, conversation_language=args.language, voice_stt_language="preferred")
        elif args.command in {"voice", "assistant", "ask", "new", "doctor", "background"}:
            config = replace(config, interface_language="en", conversation_language="en", voice_stt_language="preferred")
        if args.command == "doctor":
            checks = run_doctor(config)
            if args.voice or args.voice_benchmark or args.desktop or args.wake or args.piper or args.automation:
                checks.extend(optional_checks(
                    config, voice=args.voice or args.voice_benchmark, desktop=args.desktop, wake=args.wake, piper=args.piper,
                    automation=args.automation,
                ))
            if args.voice_benchmark:
                checks.append(voice_benchmark(config))
            print_checks(checks, no_color=args.no_color)
            return 0 if all(check.ok for check in checks) else 1
        if args.command == "overlay":
            from forge.ui.overlay import run_overlay

            return run_overlay(demo=True, reduce_motion=args.reduce_motion or config.reduce_motion, theme=config.interface_theme)
        if args.command == "settings":
            from forge.ui.wizard import serve_wizard
            return serve_wizard("settings", location=managed_root, open_browser=not args.no_browser)
        if args.command == "background":
            from forge.ui.background import run_background
            return run_background(managed_root or Path.cwd())

        service = PlanService(config)
        if args.command in {"assistant", "ask"}:
            from forge.assistant import Assistant

            assistant = Assistant(service, graphical=not args.no_overlay)
            if args.command == "ask":
                request = args.request
                if args.source:
                    print(assistant._research(request, deep=args.deep, transparent=args.transparent, source_urls=args.source, authorized_by_request=True))
                    return 0
                if args.deep or args.transparent:
                    request = ("deep research " if args.deep else "research ") + request + (" in transparent mode" if args.transparent else "")
                result = assistant.route(request)
                print(result if result is not None else assistant._question(request))
                return 0
            print(tr(assistant.language, "Forge is ready. Type a request, 'voice' to speak, or 'q' to quit."))
            import atexit
            assistant.start_update_checks()
            atexit.register(assistant.close)
            while True:
                try:
                    request = input("\n" + tr(assistant.language, "You: ")).strip()
                except EOFError:
                    return 0
                if request.lower() in {"q", "quit", "exit"}:
                    return 0
                if not request:
                    continue
                if assistant.authorization_pending:
                    print(assistant.route(request))
                    continue
                if request.lower() == "voice":
                    from forge.voice.session import run_voice_session
                    run_voice_session(service, once=True, overlay=not args.no_overlay, wake_word=config.voice_wake_word, assistant=assistant)
                    continue
                try:
                    direct = assistant.route(request)
                    if direct is not None:
                        print(direct)
                        continue
                    plan = service.create(request)
                    print(f"Plan: {plan.id}\nWorkspace: {plan.workspace}")
                    _run_plan(service, plan.id, args)
                except ForgeError as exc:
                    print(f"Forge: {exc}", file=sys.stderr)
        if args.command == "ipc":
            from forge.ui.ipc import run_ipc

            return run_ipc(service)
        if args.command == "new":
            if not args.plan_only:
                from forge.assistant import Assistant, app_query, close_app_query

                if app_query(args.goal) is not None or close_app_query(args.goal) is not None:
                    print(Assistant(service).route(args.goal))
                    return 0
            print("Planning your goal…", flush=True)
            plan = service.create(args.goal, args.workspace, constraints=args.constraint)
            print(f"Plan: {plan.id}\nWorkspace: {plan.workspace}", flush=True)
            if args.plan_only:
                print_plan(plan, no_color=args.no_color)
                return 0
            return _run_plan(service, plan.id, args)
        if args.command == "run":
            return _run_plan(service, args.plan_id or service.latest_ready().id, args)
        if args.command == "resume":
            return _run_plan(service, args.plan_id, args, resume=True)
        if args.command == "ls":
            plans = service.store.list_plans()
            if args.json:
                print(json.dumps([plan_summary(plan) for plan in plans], ensure_ascii=False, indent=2))
            else:
                print_plan_list(plans, no_color=args.no_color)
            return 0
        if args.command == "show":
            plan = service.store.load(args.plan_id)
            if args.json:
                print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
            else:
                print_plan(plan, no_color=args.no_color)
            return 0
        if args.command in {"pause", "abort"}:
            _print_control(service.stop(args.plan_id, ControlAction(args.command)))
            return 0
        if args.command == "voice":
            from forge.voice.session import run_voice_session

            return run_voice_session(
                service, workspace=args.workspace, yes=args.yes, no_color=args.no_color,
                plan_only=args.plan_only, once=args.once, say=args.say,
                overlay=not args.no_overlay, reduce_motion=args.reduce_motion or config.reduce_motion,
                wake_word=config.voice_wake_word if args.wake_word is None else args.wake_word,
            )
    except ForgeError as exc:
        print(f"Forge: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nForge interrupted.", file=sys.stderr)
        return 130
    finally:
        if session_lock is not None:
            session_lock.__exit__(None, None, None)
        if session_path is not None:
            session_path.unlink(missing_ok=True)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
