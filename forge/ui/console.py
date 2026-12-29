"""Responsive terminal progress, consent handling and readable plan summaries."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import io
import os
import select
import sys
import time
from typing import Any

from forge.events import Event, EventBus
from forge.planner.control import ControlStore
from forge.planner.executor import check_control_action
from forge.planner.schema import Plan, PlanStatus, Step, StepStatus
from forge.planner.store import PlanStore
from forge.shield.consent import ConsentRequest, console_prompt


_STATUS_COLORS = {
    "draft": "dim", "ready": "cyan", "running": "bright_cyan",
    "pending": "dim", "done": "bright_green", "paused": "bright_yellow",
    "failed": "bright_red", "aborted": "red", "skipped": "dim",
}
_VISIBLE_EVENTS = {
    "plan.started", "plan.resumed", "plan.paused", "plan.failed", "plan.done", "plan.aborted",
    "plan.replanned", "plan.budget_exhausted", "step.started", "step.done", "step.failed",
    "step.consent_denied", "step.skipped", "step.restored", "step.retry_wait",
    "step.retry_ready", "step.resumed",
}


def _flush_terminal_input() -> None:
    if not sys.stdin.isatty():
        return
    try:
        if os.name == "nt":
            import msvcrt

            while msvcrt.kbhit():
                msvcrt.getwch()
        else:
            import termios

            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except (OSError, ValueError, io.UnsupportedOperation):
        return


def _windows_line(message: str, check: Callable[[], None]) -> str:
    import msvcrt

    print(message, end="", flush=True)
    characters: list[str] = []
    while True:
        check()
        if not msvcrt.kbhit():
            time.sleep(0.08)
            continue
        character = msvcrt.getwch()
        if character in ("\r", "\n"):
            print(flush=True)
            check()
            return "".join(characters)
        if character == "\x03":
            raise KeyboardInterrupt
        if character in ("\x00", "\xe0"):
            msvcrt.getwch()
        elif character == "\b":
            if characters:
                characters.pop()
                print("\b \b", end="", flush=True)
        elif character.isprintable():
            characters.append(character)
            print(character, end="", flush=True)


def read_controlled_line(message: str, check: Callable[[], None]) -> str:
    """Read terminal input while checking control signals on native consoles."""
    check()
    try:
        if os.name == "nt" and sys.stdin.isatty():
            return _windows_line(message, check)
        if os.name != "nt":
            try:
                descriptor = sys.stdin.fileno()
            except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
                descriptor = None
            if descriptor is not None:
                print(message, end="", flush=True)
                while True:
                    check()
                    readable, _, _ = select.select([descriptor], [], [], 0.08)
                    if readable:
                        line = sys.stdin.readline()
                        if not line:
                            raise EOFError
                        check()
                        return line.rstrip("\r\n")
        value = input(message)
        check()
        return value
    except BaseException:
        _flush_terminal_input()
        raise


def _one_line(value: str, limit: int = 80) -> str:
    text = " ".join(value.split())
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


def _plan_elapsed(plan: Plan, at: float) -> float:
    for entry in reversed(plan.log):
        elapsed = entry.get("elapsed_seconds")
        timestamp = entry.get("t")
        if type(elapsed) in (int, float) and type(timestamp) in (int, float):
            extra = max(0.0, at - timestamp) if plan.status is PlanStatus.RUNNING else 0.0
            return float(elapsed) + extra
    return 0.0


def _step_elapsed(plan: Plan, step: Step, at: float) -> str:
    if step.started_at is None:
        return "—"
    start: float | None = None
    finish: float | None = None
    for entry in reversed(plan.log):
        if entry.get("step_id") != step.id:
            continue
        elapsed = entry.get("elapsed_seconds")
        if type(elapsed) not in (int, float):
            continue
        if finish is None and entry.get("event") in {"step.done", "step.failed", "step.skipped", "step.consent_denied"}:
            finish = float(elapsed)
        if entry.get("event") == "step.started":
            start = float(elapsed)
            break
    if start is not None:
        end = finish if finish is not None and step.status is not StepStatus.RUNNING else _plan_elapsed(plan, at)
        seconds = max(0.0, end - start)
    else:
        seconds = max(0.0, (step.finished_at or at) - step.started_at)
    return f"{seconds:.1f}s" if seconds < 60 else f"{int(seconds // 60)}m {int(seconds % 60):02d}s"


def _rich_available(no_color: bool) -> bool:
    if no_color or not sys.stdout.isatty():
        return False
    try:
        import rich.console
    except ImportError:
        return False
    return True


def render_plan(plan: Plan) -> Any:
    from rich import box
    from rich.console import Group
    from rich.table import Table
    from rich.text import Text

    done = sum(step.status is StepStatus.DONE for step in plan.steps)
    heading = Text()
    heading.append("FORGE  ", style="bold bright_cyan")
    heading.append(f"{plan.status.value.upper()}", style=f"bold {_STATUS_COLORS[plan.status.value]}")
    heading.append(f"  {done}/{len(plan.steps)} complete", style="dim")
    goal = Text(_one_line(plan.goal, 110), style="bold")
    workspace = Text(str(plan.workspace), style="dim")
    table = Table(
        box=box.ROUNDED, border_style="bright_black", expand=True,
        padding=(0, 1), header_style="bold", show_lines=False,
    )
    table.add_column("Step", style="cyan", no_wrap=True)
    table.add_column("Task", ratio=1)
    table.add_column("Status", no_wrap=True)
    table.add_column("Attempts", justify="right", no_wrap=True)
    table.add_column("Elapsed", justify="right", no_wrap=True)
    at = time.time()
    for step in plan.steps:
        table.add_row(
            Text(step.id[:16]), Text(_one_line(step.title, 100)),
            Text(step.status.value, style=_STATUS_COLORS[step.status.value]),
            f"{step.attempts}/{step.max_attempts}", _step_elapsed(plan, step, at),
        )
    return Group(heading, goal, workspace, table)


def print_plan(plan: Plan, *, no_color: bool = False) -> None:
    if _rich_available(no_color):
        from rich.console import Console
        from rich.text import Text

        console = Console()
        console.print(render_plan(plan))
        for step in plan.steps:
            if step.error:
                console.print(Text(f"{step.id}: {step.error}", style="bright_red" if step.status is StepStatus.FAILED else "dim"))
        reason = plan.log[-1].get("reason") if plan.log else None
        if isinstance(reason, str):
            console.print(Text(reason))
        return

    done = sum(step.status is StepStatus.DONE for step in plan.steps)
    print(f"Forge | {plan.id} | {plan.status.value} | {done}/{len(plan.steps)} complete")
    print(f"Goal: {plan.goal}")
    print(f"Workspace: {plan.workspace}")
    print(f"{'Step':<10} {'Status':<10} {'Attempts':<9} {'Elapsed':<9} Task")
    for step in plan.steps:
        print(f"{step.id[:10]:<10} {step.status.value:<10} {str(step.attempts) + '/' + str(step.max_attempts):<9} "
              f"{_step_elapsed(plan, step, time.time()):<9} {_one_line(step.title, 90)}")
        if step.error:
            print(f"  {step.error}")
    reason = plan.log[-1].get("reason") if plan.log else None
    if isinstance(reason, str):
        print(reason)


def print_plan_list(plans: Sequence[Plan], *, no_color: bool = False) -> None:
    if not plans:
        print("No plans yet. Create one with forge new.")
        return
    if _rich_available(no_color):
        from rich import box
        from rich.console import Console
        from rich.table import Table
        from rich.text import Text

        table = Table(box=box.ROUNDED, border_style="bright_black", title="Forge plans")
        for label in ("Plan", "Status", "Progress", "Goal"):
            table.add_column(label)
        for plan in plans:
            done = sum(step.status is StepStatus.DONE for step in plan.steps)
            table.add_row(
                Text(plan.id, style="cyan"), Text(plan.status.value, style=_STATUS_COLORS[plan.status.value]),
                f"{done}/{len(plan.steps)}", Text(_one_line(plan.goal, 70)),
            )
        Console().print(table)
        return
    width = max(len("Plan"), *(len(plan.id) for plan in plans))
    print(f"{'Plan':<{width}}  {'Status':<10} {'Progress':<9} Goal")
    for plan in plans:
        done = sum(step.status is StepStatus.DONE for step in plan.steps)
        print(f"{plan.id:<{width}}  {plan.status.value:<10} {f'{done}/{len(plan.steps)}':<9} {_one_line(plan.goal, 70)}")


class PlanConsole:
    def __init__(
        self, store: PlanStore, controls: ControlStore, events: EventBus, plan_id: str,
        *, no_color: bool = False,
    ) -> None:
        self.store = store
        self.controls = controls
        self.events = events
        self.plan_id = plan_id
        self.rich = _rich_available(no_color)
        self.plan = store.load(plan_id)
        self._live: Any = None
        self._unsubscribe: Callable[[], None] | None = None

    def __enter__(self) -> PlanConsole:
        if self.rich:
            from rich.live import Live

            self._live = Live(
                get_renderable=lambda: render_plan(self.plan),
                refresh_per_second=4, transient=True,
                redirect_stdout=False, redirect_stderr=False,
            )
            self._live.start(refresh=True)
        self._unsubscribe = self.events.subscribe("*", self._on_event)
        return self

    def __exit__(self, *args: object) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
        if self._live is not None:
            self._live.stop()

    def _on_event(self, event: Event) -> None:
        if event.payload.get("plan_id") != self.plan_id or event.name not in _VISIBLE_EVENTS:
            return
        self.plan = self.store.load(self.plan_id)
        if self._live is not None:
            self._live.refresh()
            return
        step_id = event.payload.get("step_id")
        if isinstance(step_id, str):
            step = next((item for item in self.plan.steps if item.id == step_id), None)
            if step is not None:
                print(f"[{step.status.value}] {step.id} {step.title} ({step.attempts}/{step.max_attempts})", flush=True)
                return
        reason = event.payload.get("reason")
        print(f"[{self.plan.status.value}] {event.name}" + (f" · {reason}" if isinstance(reason, str) else ""), flush=True)

    def prompt(self, request: ConsentRequest) -> bool:
        def check() -> None:
            if request.plan_id is not None:
                check_control_action(self.controls.action(request.plan_id))

        if self._live is not None:
            self._live.stop()
        try:
            return console_prompt(request, read=lambda message: read_controlled_line(message, check))
        finally:
            if self._live is not None:
                self._live.start(refresh=True)
