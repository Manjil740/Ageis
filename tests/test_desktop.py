from __future__ import annotations

import numpy as np
import pytest
from types import SimpleNamespace

from forge.assistant import Assistant, app_query, arithmetic_answer, close_app_query
from forge.config import Config
from forge.desktop import Application, NativeDesktop, TextBox, WindowIdentity, open_visible
from forge.errors import ForgeError


class Backend:
    def __init__(self, entries: dict[str, list[TextBox]]) -> None:
        self.entries = entries
        self.actions = []
    def search(self, query):
        self.actions.append(("search", query))
        return self.entries.get(query, [])
    def choose(self, candidate, application):
        self.actions.append(("click", candidate.center, application.name))
        return True
    def dismiss(self):
        self.actions.append(("dismiss",))


def test_visible_firefox_search_click_and_verify() -> None:
    firefox = Application("Firefox Web Browser", "firefox.desktop", True)
    backend = Backend({"Firefox": [TextBox("Firefox Web Browser", .98, (120, 240))]})
    message = open_visible("Firefox", Config(), backend=backend, apps=[firefox])
    assert "Opened Firefox" in message
    assert backend.actions == [("search", "Firefox"), ("click", (120, 240), firefox.name)]


def test_missing_browser_offers_installed_alternatives_and_waits() -> None:
    brave = Application("Brave Browser", "brave.desktop", True)
    edge = Application("Microsoft Edge", "edge.desktop", True)
    backend = Backend({"Brave Browser": [TextBox("Brave Browser", .97, (20, 60))]})
    seen = []
    def select(choices):
        seen.extend(choices)
        return brave
    message = open_visible("Firefox", Config(), backend=backend, apps=[brave, edge], choose_alternative=select)
    assert seen == [brave, edge]
    assert backend.actions == [("search", "Firefox"), ("dismiss",), ("search", brave.name), ("click", (20, 60), brave.name)]
    assert "Brave Browser" in message


def test_ambiguous_result_never_clicks() -> None:
    firefox = Application("Firefox", "firefox.desktop", True)
    backend = Backend({"Firefox": [TextBox("Firefox", .9, (1, 1)), TextBox("Firefox", .9, (2, 2))]})
    with pytest.raises(ForgeError, match="unique"):
        open_visible("Firefox", Config(), backend=backend, apps=[firefox])
    assert all(action[0] != "click" for action in backend.actions)


def test_precise_app_command_routing() -> None:
    assert app_query("Open Firefox.") == "Firefox"
    assert app_query("Please launch my browser") == "browser"
    assert app_query("Open Firefox and download a file") is None
    assert app_query("Build a Flask app") is None
    assert app_query("Open File Manager") == "File Manager"
    assert app_query("Could you please open up File Manager?") == "File Manager"
    assert app_query("Can you open the browser please?") == "browser"


def test_close_commands_are_distinct_from_open_and_compound_requests() -> None:
    assert close_app_query("Close Firefox") == "Firefox"
    assert close_app_query("फाइल म्यानेजर बन्द गर्नुहोस्") == "File Manager"
    assert close_app_query("关闭火狐") == "Firefox"
    assert close_app_query("Could you please close Firefox?") == "Firefox"
    assert close_app_query("close Firefox and open Brave") is None
    assert app_query("Close Firefox") is None


def test_simple_calculation_works_without_local_llm():
    assert arithmetic_answer("What is 17 plus 25?") == "42"
    assert arithmetic_answer("Calculate 12 divided by 3") == "4"
    assert arithmetic_answer("1/0") == "Cannot divide by zero."
    assert arithmetic_answer("open Firefox") is None


def test_work_cleanup_only_closes_exact_new_windows(tmp_path, monkeypatch):
    desktop = NativeDesktop.__new__(NativeDesktop)
    desktop._config = Config(data_dir=tmp_path)
    app = Application("Calculator", "calculator.desktop")
    original = WindowIdentity(101, 1, ("calculator",))
    new = WindowIdentity(102, 2, ("calculator",))
    replaced = WindowIdentity(103, 3, ("calculator",))
    desktop._owned_windows = {new: app, replaced: app}
    current = {101: original, 102: new, 103: WindowIdentity(103, 4, ("different",))}
    requested = []
    monkeypatch.setattr(desktop, "_window_snapshot", lambda: current.copy())
    def close(window):
        if current.get(window.handle) != window:
            return False
        requested.append(window)
        current.pop(window.handle)
        return True
    monkeypatch.setattr(desktop, "_request_window_close", close)
    assert desktop.close_owned() == (1, 0)
    assert requested == [new]
    assert current[101] == original and current[103].process == 4


def test_visible_launch_supports_non_browser_and_registered_alias() -> None:
    launcher = Application("TLauncher", "tlauncher.desktop", window_classes=("TLauncher",))
    editor = Application("Example Editor", "example.desktop", aliases=("Text Editor",))
    backend = Backend({"TLauncher": [TextBox("TLauncher", .98, (40, 80))],
                       "Example Editor": [TextBox("Example Editor", .98, (90, 120))]})
    assert "Opened TLauncher" in open_visible("TLauncher", Config(), backend=backend, apps=[launcher, editor])
    assert "Opened Example Editor" in open_visible("Text Editor", Config(), backend=backend, apps=[launcher, editor])


def test_distinguishes_search_query_from_full_registered_label() -> None:
    app = Application("Firefox Web Browser", "firefox.desktop", True)
    backend = Backend({"Firefox": [TextBox("Firefox", .97, (20, 10)),
                                  TextBox("Firefox Web Browser", .98, (60, 80))]})
    assert "Opened" in open_visible("Firefox", Config(), backend=backend, apps=[app])
    assert backend.actions[-1] == ("click", (60, 80), app.name)


def test_popup_regions_exclude_unrelated_taskbar_changes() -> None:
    pytest.importorskip("cv2")
    before = np.zeros((1080, 1920, 3), dtype=np.uint8)
    after = before.copy()
    after[590:1040, :650] = 120
    after[1030:1080, 1430:1920] = 255
    regions = NativeDesktop._regions(before, after)
    left, top, right, bottom = regions[0]
    assert left == 0 and top < 590 and right < 730 and bottom >= 1040


def test_cinnamon_uses_category_geometry_to_exclude_favorites_and_search(monkeypatch) -> None:
    desktop = NativeDesktop.__new__(NativeDesktop)
    desktop._cinnamon = True
    boxes = [TextBox("All Applications", .99, (259, 628), (198, 616, 320, 641)),
             TextBox("Accessories", .98, (247, 657), (198, 646, 296, 668)),
             TextBox("Graphics", .99, (240, 718), (200, 707, 279, 730)),
             TextBox("Office", .98, (241, 779), (222, 771, 262, 788)),
             TextBox("Calculator", .99, (78, 818), (47, 810, 109, 825))]
    monkeypatch.setattr(desktop, "_regions", lambda *_: [(0, 598, 674, 1080)])
    monkeypatch.setattr(desktop, "_cinnamon_hint", lambda *_: (0, 367, 960, 1080))
    monkeypatch.setattr(desktop, "_cinnamon_probe", lambda *_: boxes)
    markers = desktop._locate_launcher(None, None)
    assert markers[0].text == "All Applications" and desktop._cinnamon_result_left == 320
    left, top, right, bottom = desktop._result_bounds
    assert left > 240 and top <= 630 < bottom and right >= 410
    # The identical favorites label and text input at the bottom-left are outside the result pane.
    assert not left <= 78 < right and not left <= 237 < right


def test_voice_suggestion_uses_exact_installed_alias_and_needs_confirmation() -> None:
    assistant = Assistant.__new__(Assistant)
    assistant.service = SimpleNamespace(config=Config())
    assistant._apps = [Application("Files", "nemo.desktop", aliases=("File Manager",)),
                       Application("TLauncher", "tlauncher.desktop"), Application("Brave", "brave.desktop", True)]
    assert "Open File Manager" in assistant.vocabulary and "Open TLauncher" in assistant.vocabulary
    assert assistant.suggest_spoken_app("And File Manager,") == "Open File Manager"
    assert assistant.suggest_spoken_app("Open Brave") is None
    assert assistant.suggest_spoken_app("And random unregistered app") is None

