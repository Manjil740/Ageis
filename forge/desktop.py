"""Installed application discovery and observable desktop launch actions."""

from __future__ import annotations

from dataclasses import dataclass
import ast
from difflib import SequenceMatcher
from hashlib import sha256
import configparser
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from typing import Protocol
from urllib.parse import urlencode

from forge.runtime import external_run
from forge.config import Config
from forge.errors import ForgeError, LockTimeoutError
from forge.i18n import tr
from forge.languages import canonical_app_name
from forge.shield.process import ensure_standard_user
from forge.storage import FileLock


_logger = logging.getLogger(__name__)
_BROWSER_NAMES = ("firefox", "brave", "microsoft edge", "edge", "chromium", "google chrome", "chrome", "opera", "vivaldi", "web browser", "browser")


def normalize(text: str) -> str:
    return " ".join("".join(character if unicodedata.category(character)[0] in {"L", "M", "N"} else " "
                            for character in unicodedata.normalize("NFC", text).casefold()).split())


@dataclass(frozen=True, slots=True)
class Application:
    name: str
    identifier: str
    browser: bool = False
    aliases: tuple[str, ...] = ()
    window_classes: tuple[str, ...] = ()

    def matches(self, query: str) -> bool:
        needle = normalize(query)
        label = normalize(self.name)
        identity = normalize(self.identifier.removesuffix(".desktop"))
        aliases = {label, identity, label.removesuffix(" web browser"), label.removesuffix(" browser"),
                   *(normalize(alias) for alias in self.aliases)}
        return (needle in aliases or needle.replace(" ", "") in {alias.replace(" ", "") for alias in aliases}
                or needle in {"chrome", "edge", "brave", "firefox", "chromium"} and needle in label.split())


def _windows_application(name: str, identifier: str) -> Application:
    label = normalize(name)
    aliases = {
        "file explorer": ("File Manager", "Files"),
        "windows explorer": ("File Manager", "Files"),
        "windows terminal": ("Terminal",),
        "notepad": ("Text Editor",),
    }.get(label, ())
    classes = ("CabinetWClass", "ExploreWClass") if label in {"file explorer", "windows explorer"} else ()
    browser = browser_request(name) or any(brand in label.split() for brand in ("firefox", "brave", "edge", "chrome", "chromium", "opera", "vivaldi"))
    return Application(name, identifier, browser, aliases, classes)


def installed_apps() -> list[Application]:
    applications: dict[str, Application] = {}
    if os.name == "nt":
        roots = [Path(value) / "Microsoft/Windows/Start Menu/Programs"
                 for key in ("APPDATA", "PROGRAMDATA") if (value := os.environ.get(key))]
        for root in roots:
            for path in root.rglob("*.lnk") if root.exists() else ():
                name = path.stem
                applications.setdefault(normalize(name), _windows_application(name, path.name))
        # Start includes registered Store applications as well as shortcut files.
        powershell = shutil.which("powershell.exe")
        if powershell:
            try:
                result = external_run([powershell, "-NoProfile", "-NonInteractive", "-Command",
                    "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
                    capture_output=True, encoding="utf-8", errors="replace", timeout=5, check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode == 0:
                    entries = json.loads(result.stdout)
                    for entry in entries if isinstance(entries, list) else [entries]:
                        if not isinstance(entry, dict) or not isinstance(entry.get("Name"), str) or not isinstance(entry.get("AppID"), str):
                            continue
                        name = entry["Name"]
                        applications.setdefault(normalize(name), _windows_application(name, entry["AppID"]))
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
    else:
        directory_default = ""
        if shutil.which("xdg-mime"):
            try:
                result = external_run(["xdg-mime", "query", "default", "inode/directory"],
                                        capture_output=True, text=True, timeout=2, check=False)
                directory_default = result.stdout.strip()
            except (OSError, subprocess.TimeoutExpired):
                pass
        data_home = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share")))
        roots = [data_home / "applications", Path.home() / ".local/share/flatpak/exports/share/applications",
                 Path("/var/lib/flatpak/exports/share/applications")]
        roots.extend(Path(entry) / "applications" for entry in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":"))
        seen: set[str] = set()
        for root in roots:
            for path in sorted(root.rglob("*.desktop")) if root.is_dir() else ():
                identifier = path.relative_to(root).as_posix().replace("/", "-")
                if identifier in seen:
                    continue
                seen.add(identifier)
                parser = configparser.ConfigParser(interpolation=None, strict=False)
                try:
                    parser.read_string(path.read_text(encoding="utf-8"))
                    entry = parser["Desktop Entry"]
                    name = entry.get("Name", "")
                    if not name or entry.get("Type") != "Application" or entry.getboolean("Hidden", fallback=False) or entry.getboolean("NoDisplay", fallback=False):
                        continue
                    executable = entry.get("TryExec")
                    if executable and not (Path(executable).is_file() or shutil.which(executable)):
                        continue
                    browser = "WebBrowser" in entry.get("Categories", "").split(";") or "x-scheme-handler/http" in entry.get("MimeType", "").split(";")
                    generic = entry.get("GenericName", "").strip()
                    categories = set(entry.get("Categories", "").split(";"))
                    capability_aliases = {"FileManager": "File Manager", "TerminalEmulator": "Terminal",
                                          "TextEditor": "Text Editor", "Calculator": "Calculator"}
                    aliases = [label for category, label in capability_aliases.items() if category in categories]
                    if directory_default == identifier:
                        aliases.append("File Manager")
                    if generic and not browser:
                        aliases.append(generic)
                    window_class = entry.get("StartupWMClass", "").strip()
                    applications.setdefault(normalize(name), Application(
                        name, identifier, browser, tuple(dict.fromkeys(aliases)),
                        (window_class,) if window_class else (),
                    ))
                except (OSError, UnicodeError, ValueError, configparser.Error, KeyError):
                    continue
    return sorted(applications.values(), key=lambda app: app.name.casefold())


def browser_request(name: str) -> bool:
    label = normalize(name)
    return label in _BROWSER_NAMES or label.removesuffix(" web browser").removesuffix(" browser") in _BROWSER_NAMES


def default_browser(apps: list[Application]) -> Application | None:
    browsers = [app for app in apps if app.browser]
    if sys.platform.startswith("linux") and shutil.which("xdg-mime"):
        try:
            result = external_run(["xdg-mime", "query", "default", "x-scheme-handler/http"],
                                    capture_output=True, text=True, timeout=2, check=False)
            found = next((app for app in browsers if app.identifier == result.stdout.strip()), None)
            if found is not None:
                return found
        except (OSError, subprocess.TimeoutExpired):
            pass
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice") as key:
                prog_id = str(winreg.QueryValueEx(key, "ProgId")[0]).casefold()
                for brand, token in (("firefox", "firefox"), ("chrome", "chrome"), ("edge", "msedge"),
                                     ("brave", "brave"), ("opera", "opera")):
                    if token in prog_id:
                        return next((app for app in browsers if app.matches(brand)), None)
        except OSError:
            pass
    return browsers[0] if len(browsers) == 1 else None


@dataclass(frozen=True, slots=True)
class TextBox:
    text: str
    score: float
    center: tuple[int, int]
    bounds: tuple[int, int, int, int] | None = None


@dataclass(frozen=True, slots=True)
class WindowIdentity:
    handle: int
    process: int
    classes: tuple[str, ...]


class DesktopBackend(Protocol):
    def search(self, query: str) -> list[TextBox]: ...
    def choose(self, candidate: TextBox, application: Application) -> bool: ...
    def dismiss(self) -> None: ...


class X11Input:
    """Small XTEST input adapter without the optional Tk desktop utilities."""

    def __init__(self) -> None:
        from Xlib import X, XK, display
        from Xlib.ext import xtest
        self.x, self.keys, self.test = X, XK, xtest
        self.display = display.Display()
        if not self.display.has_extension("XTEST"):
            raise ForgeError("The X11 session does not offer XTEST input")

    def position(self) -> tuple[int, int]:
        pointer = self.display.screen().root.query_pointer()
        return pointer.root_x, pointer.root_y

    def _check(self) -> None:
        if self.position() == (0, 0):
            raise ForgeError("Desktop interaction cancelled at the top-left stop corner")

    def press(self, key: str) -> None:
        self._check()
        symbol = ord(key) if len(key) == 1 and key.isascii() else self.keys.string_to_keysym({"winleft": "Super_L", "esc": "Escape", "enter": "Return", "ctrl": "Control_L"}.get(key, key))
        code = self.display.keysym_to_keycode(symbol)
        if not code:
            raise ForgeError("The current keyboard layout does not support the requested key")
        shift = self.display.keycode_to_keysym(code, 0) != symbol
        shift_code = self.display.keysym_to_keycode(self.keys.string_to_keysym("Shift_L"))
        if shift:
            self.test.fake_input(self.display, self.x.KeyPress, shift_code)
        self.test.fake_input(self.display, self.x.KeyPress, code)
        if key == "winleft":
            # Cinnamon processes its overlay shortcut on release. Give the
            # compositor a real key-down interval before lifting Super.
            self.display.sync()
            time.sleep(.08)
        self.test.fake_input(self.display, self.x.KeyRelease, code)
        if shift:
            self.test.fake_input(self.display, self.x.KeyRelease, shift_code)
        self.display.sync()

    def hotkey(self, *keys: str) -> None:
        self._check()
        modifiers = {"ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L", "win": "Super_L"}
        held = []
        try:
            for key in keys[:-1]:
                code = self.display.keysym_to_keycode(self.keys.string_to_keysym(modifiers.get(key, key)))
                if not code:
                    raise ForgeError("The current keyboard layout does not support the shortcut")
                self.test.fake_input(self.display, self.x.KeyPress, code)
                held.append(code)
            if keys:
                self.press(keys[-1])
        finally:
            for code in reversed(held):
                self.test.fake_input(self.display, self.x.KeyRelease, code)
            self.display.sync()

    def write(self, text: str, interval: float) -> None:
        for key in text:
            self.press(key)
            time.sleep(interval)

    @staticmethod
    def easeInOutQuad(value: float) -> float:
        return 2 * value * value if value < .5 else 1 - ((-2 * value + 2) ** 2) / 2

    def moveTo(self, x: int, y: int, *, duration: float, tween) -> None:
        start = self.position()
        steps = max(1, round(duration * 60))
        previous = start
        for index in range(1, steps + 1):
            self._check()
            current = self.position()
            if abs(current[0] - previous[0]) + abs(current[1] - previous[1]) > 12:
                raise ForgeError("Desktop input stopped because the user moved the pointer")
            ratio = tween(index / steps)
            previous = (round(start[0] + (x - start[0]) * ratio), round(start[1] + (y - start[1]) * ratio))
            self.test.fake_input(self.display, self.x.MotionNotify, x=previous[0], y=previous[1])
            self.display.sync()
            time.sleep(duration / steps)

    def click(self) -> None:
        self._check()
        self.test.fake_input(self.display, self.x.ButtonPress, 1)
        self.test.fake_input(self.display, self.x.ButtonRelease, 1)
        self.display.sync()


def _windows_user32():
    import ctypes
    from ctypes import wintypes
    user = ctypes.windll.user32
    user.GetForegroundWindow.argtypes = []
    user.GetForegroundWindow.restype = wintypes.HWND
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetWindowTextW.restype = ctypes.c_int
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetClassNameW.restype = ctypes.c_int
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.PostMessageW.restype = wintypes.BOOL
    return user


class NativeDesktop:
    """A local X11/Windows input backend, with in-memory screenshot OCR."""

    def __init__(self, config: Config) -> None:
        ensure_standard_user()
        if sys.platform.startswith("linux") and os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
            raise ForgeError("Desktop control needs the compositor's RemoteDesktop permission on Wayland. Use X11 or open the app yourself.")
        if not (sys.platform.startswith("linux") or os.name == "nt"):
            raise ForgeError("Visible desktop control currently supports Windows and X11")
        try:
            from rapidocr_onnxruntime import RapidOCR
            from PIL import ImageGrab
            if sys.platform.startswith("linux"):
                self.input = X11Input()
            else:
                import pyautogui
                self.input = pyautogui
                self.input.FAILSAFE = True
                self.input.PAUSE = 0.05
        except (ImportError, OSError, KeyError) as exc:
            raise ForgeError(f'Install the desktop automation extra and run from a graphical session: {exc}') from exc
        self.grab = ImageGrab
        self.ocr = RapidOCR(intra_op_num_threads=min(2, os.cpu_count() or 1), inter_op_num_threads=1)
        self.motion = config.desktop_motion_ms / 1000
        self._config = config
        self._owned_windows: dict[WindowIdentity, Application] = {}
        self._last_launch: tuple[str, float] | None = None
        self._last_search: tuple[str, str, str, float] | None = None
        self._bounds: tuple[int, int, int, int] | None = None
        self._pointer: tuple[int, int] | None = None
        self._search_label: tuple[int, int] | None = None
        self._launcher_focus: str | None = None
        self._cinnamon_result_left: int | None = None
        self._result_bounds: tuple[int, int, int, int] | None = None
        self._cinnamon = sys.platform.startswith("linux") and "cinnamon" in os.environ.get("XDG_CURRENT_DESKTOP", "").casefold()
        self._panel = self._cinnamon_panel() if self._cinnamon else None

    def _capture(self):
        import numpy as np
        kwargs = {"xdisplay": os.environ.get("DISPLAY")} if sys.platform.startswith("linux") else {}
        screen = np.asarray(self.grab.grab(**kwargs).convert("RGB"))
        if os.name == "nt" and tuple(self.input.size()) != (screen.shape[1], screen.shape[0]):
            raise ForgeError("Desktop input and screenshot coordinates disagree. Check Windows display scaling and retry.")
        return screen

    def _text(self, screen, bounds: tuple[int, int, int, int]) -> list[TextBox]:
        import numpy as np
        left, top, right, bottom = bounds
        image = np.ascontiguousarray(screen[top:bottom, left:right, ::-1])
        rows, _ = self.ocr(image, use_cls=False)
        boxes = []
        for polygon, text, score in rows or []:
            points = np.asarray(polygon)
            center = points.mean(axis=0)
            minimum, maximum = points.min(axis=0), points.max(axis=0)
            rectangle = (round(minimum[0]) + left, round(minimum[1]) + top,
                         round(maximum[0]) + left, round(maximum[1]) + top)
            boxes.append(TextBox(str(text), float(score), (round(center[0]) + left, round(center[1]) + top), rectangle))
        return boxes

    @staticmethod
    def _regions(before, after) -> list[tuple[int, int, int, int]]:
        import cv2
        import numpy as np
        if before.shape != after.shape:
            raise ForgeError("Display layout changed. Retry the application search.")
        # A moving clock, notification or taskbar can change elsewhere on screen.
        # Keep contiguous popup candidates instead of merging distant changes.
        delta = np.max(np.abs(before[::4, ::4].astype(np.int16) - after[::4, ::4]), axis=2)
        if np.count_nonzero(delta > 18) < 400:
            raise ForgeError("The application launcher did not visibly open.")
        regions: list[tuple[int, int, int, int]] = []
        for threshold in (18, 35):
            mask = np.uint8(delta > threshold) * 255
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
            mask = cv2.dilate(mask, np.ones((5, 5), np.uint8))
            _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
            for x, y, width, height, area in sorted(stats[1:], key=lambda item: item[4], reverse=True)[:6]:
                if width < 28 or height < 25 or area < 300:
                    continue
                candidate = (max(0, int(x) * 4 - 10), max(0, int(y) * 4 - 10),
                             min(after.shape[1], int(x + width) * 4 + 10),
                             min(after.shape[0], int(y + height) * 4 + 10))
                if not any(sum(abs(a - b) for a, b in zip(candidate, known, strict=True)) < 90 for known in regions):
                    regions.append(candidate)
        if not regions:
            raise ForgeError("Could not isolate a visible application launcher.")
        return regions[:6]

    @staticmethod
    def _launcher_markers(boxes: list[TextBox]) -> list[TextBox]:
        words = ("search", "applications", "recent", "pinned", "favorites", "all apps", "recommended", "places")
        windows_labels = {"apps", "documents", "best match", "settings", "web"} if os.name == "nt" else set()
        return [box for box in boxes if box.score >= .65 and (normalize(box.text) in windows_labels or any(word in normalize(box.text) for word in words))]

    @staticmethod
    def _cinnamon_panel() -> tuple[int, str, str] | None:
        if not shutil.which("gsettings"):
            return None
        try:
            def setting(name):
                reply = external_run(["gsettings", "get", "org.cinnamon", name], capture_output=True, text=True, timeout=1, check=True)
                return ast.literal_eval(reply.stdout.strip())
            for applet in setting("enabled-applets"):
                match = re.fullmatch(r"panel(\d+):(left|center|right):\d+:menu@cinnamon\.org:\d+", applet)
                if match:
                    for panel in setting("panels-enabled"):
                        panel_id, monitor, edge = panel.split(":", 2)
                        if panel_id == match.group(1) and edge in {"top", "bottom", "left", "right"}:
                            return int(monitor), edge, match.group(2)
        except (OSError, ValueError, TypeError, SyntaxError, subprocess.SubprocessError):
            pass
        return None

    def _cinnamon_hint(self, screen) -> tuple[int, int, int, int]:
        height, width = screen.shape[:2]
        left, top, right, bottom = 0, 0, width, height
        monitor, edge, align = self._panel or (0, "bottom", "left")
        if shutil.which("xrandr"):
            try:
                result = external_run(["xrandr", "--listmonitors"], capture_output=True, text=True, timeout=1, check=True)
                for line in result.stdout.splitlines():
                    match = re.search(r"^\s*(\d+):.*?\s(\d+)/\d+x(\d+)/\d+([+-]\d+)([+-]\d+)\s", line)
                    if match and int(match.group(1)) == monitor:
                        x, y = int(match.group(4)), int(match.group(5))
                        left, top = max(0, x), max(0, y)
                        right, bottom = min(width, x + int(match.group(2))), min(height, y + int(match.group(3)))
                        break
            except (OSError, subprocess.SubprocessError):
                pass
        popup_width = min(right - left, max(740, round((right - left) * .50)))
        popup_height = min(bottom - top, max(570, round((bottom - top) * .66)))
        x = right - popup_width if align == "right" or edge == "right" else left if align == "left" or edge == "left" else (left + right - popup_width) // 2
        y = bottom - popup_height if edge == "bottom" or align == "right" and edge in {"left", "right"} else top
        return x, y, x + popup_width, y + popup_height

    @staticmethod
    def _cinnamon_pane(boxes: list[TextBox]) -> int | None:
        anchor = next((box for box in boxes if box.bounds is not None and box.score >= .65
                       and "all applications" in normalize(box.text)), None)
        if anchor is None:
            return None
        categories = ("all applications", "accessories", "graphics", "internet", "office", "sound video", "system tools", "programming", "preferences", "administration")
        side = [box for box in boxes if box.bounds is not None and box.score >= .65 and
                abs(box.center[0] - anchor.center[0]) < 120 and box.center[1] >= anchor.center[1] - 8 and
                any(normalize(box.text).endswith(category) for category in categories)]
        return max(box.bounds[2] for box in side if box.bounds is not None) if len(side) >= 3 else None

    def _cinnamon_probe(self, screen, hint: tuple[int, int, int, int]) -> list[TextBox]:
        left, top, right, bottom = hint
        # The favorites rail and categories occupy the leading part of the popup.
        # Avoid OCR of unrelated text and the entire result pane on every preflight.
        category_right = left + round((right - left) * .56)
        return self._text(screen, (left, top, category_right, bottom))

    def _locate_launcher(self, before, opened) -> list[TextBox]:
        try:
            regions = self._regions(before, opened)
        except ForgeError:
            if not self._cinnamon or before.shape != opened.shape:
                raise
            # A menu may already be open or appear after the first screenshot.
            # Only independently recognized Cinnamon categories can establish it.
            regions = []
        if self._cinnamon:
            hint = self._cinnamon_hint(opened)
            visible = self._cinnamon_probe(opened, hint)
            result_left = self._cinnamon_pane(visible)
            if result_left is not None:
                anchor = next(box for box in visible if "all applications" in normalize(box.text) and box.bounds is not None)
                x, y = anchor.center
                bounds = next((region for region in regions if region[0] <= x < region[2] and region[1] <= y < region[3]
                               and region[2] > result_left + 120 and region[3] > y + 80), hint)
                # A playing video or another animated window may make the
                # changed region span the whole screen. Keep it inside the
                # observed panel's expected launcher area.
                bounds = (max(bounds[0], hint[0]), max(bounds[1], hint[1]), min(bounds[2], hint[2]), min(bounds[3], hint[3]))
                self._bounds, self._cinnamon_result_left = bounds, result_left
                self._result_bounds = (max(bounds[0], result_left - 8), max(bounds[1], anchor.bounds[1] - 20),
                                       bounds[2], max(y + 70, bounds[3] - 55))
                return self._launcher_markers(visible)
            # Unusual themes may place the categories farther over than expected.
            regions = [bounds for bounds in regions if not (bounds[2] <= hint[0] or bounds[0] >= hint[2]
                       or bounds[3] <= hint[1] or bounds[1] >= hint[3])] + [hint]
        for bounds in regions:
            visible = self._text(opened, bounds)
            markers = self._launcher_markers(visible)
            if self._cinnamon:
                result_left = self._cinnamon_pane(visible)
                if result_left is None:
                    continue
                self._bounds, self._cinnamon_result_left = bounds, result_left
                anchor = next(box for box in visible if "all applications" in normalize(box.text) and box.bounds is not None)
                self._result_bounds = (max(bounds[0], result_left - 8), max(bounds[1], anchor.bounds[1] - 20),
                                       bounds[2], max(anchor.center[1] + 70, bounds[3] - 55))
                return markers
            if markers and (len(markers) >= 2 or any("all applications" in normalize(box.text)
                                                    or "all apps" in normalize(box.text) for box in markers)):
                self._bounds = bounds
                self._cinnamon_result_left = None
                self._result_bounds = bounds
                return markers
        raise ForgeError("Could not verify the visible application launcher. Open the app manually.")

    def _wait_for_launcher(self, before) -> list[TextBox]:
        """Wait for the compositor's popup and verify it before entering text."""
        last_error: ForgeError | None = None
        for attempt, delay in enumerate((.65, .25, .35, .5)):
            time.sleep(delay)
            self._untouched()
            opened = self._capture()
            if getattr(self, "_cinnamon", False) and attempt < 3 and before.shape == opened.shape:
                # Do not run OCR repeatedly against an unchanged desktop while
                # the compositor is still handling the shortcut.
                import numpy as np
                delta = np.max(np.abs(before[::4, ::4].astype(np.int16)-opened[::4, ::4]),axis=2)
                if np.count_nonzero(delta > 18) < 400:
                    last_error = ForgeError("The application launcher did not visibly open.")
                    continue
            focus = self._focus()
            if os.name == "nt" and focus is None:
                last_error = ForgeError("Could not verify the Windows Search foreground window.")
                continue
            try:
                markers = self._locate_launcher(before, opened)
            except ForgeError as exc:
                if before.shape != opened.shape:
                    raise
                last_error = exc
                continue
            self._launcher_focus = focus
            self._verify_focus()
            _logger.info("desktop.launcher.verified focus=%s", focus is not None)
            return markers
        assert last_error is not None
        _logger.warning("desktop.launcher.unverified reason=%s", last_error)
        raise last_error

    def _untouched(self) -> None:
        if self._pointer is not None:
            current = tuple(self.input.position())
            if abs(current[0] - self._pointer[0]) + abs(current[1] - self._pointer[1]) > 12:
                raise ForgeError("Desktop input stopped because the user moved the pointer")

    def _focus(self) -> str | None:
        if os.name == "nt":
            handle = _windows_user32().GetForegroundWindow()
            return str(handle) if handle else None
        if isinstance(getattr(self, "input", None), X11Input):
            from Xlib import error
            try:
                display = self.input.display
                prop = display.screen().root.get_full_property(display.intern_atom("_NET_ACTIVE_WINDOW"), self.input.x.AnyPropertyType)
                return hex(int(prop.value[0])) if prop is not None and len(prop.value) else None
            except (OSError, AttributeError, error.XError):
                return None
        if shutil.which("xprop"):
            try:
                result = external_run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], capture_output=True, text=True, timeout=1)
                if result.returncode == 0:
                    match = re.search(r"0x[0-9a-fA-F]+", result.stdout)
                    return match.group() if match else None
            except (OSError, subprocess.TimeoutExpired):
                pass
        return None

    def _verify_focus(self) -> None:
        if self._launcher_focus is not None and self._focus() != self._launcher_focus:
            raise ForgeError("Desktop interaction stopped because the foreground window changed")

    @staticmethod
    def _windows_app_results(boxes: list[TextBox]) -> list[TextBox]:
        """Retain visible local-app result labels and prefer the best-match row."""
        type_labels = [box for box in boxes if normalize(box.text) in {"app", "desktop app", "application"} and box.score >= .70]
        candidates = [box for box in boxes if normalize(box.text) not in {"app", "desktop app", "application", "best match"}
                      and any(0 < label.center[1] - box.center[1] <= 54
                              and abs(label.center[0] - box.center[0]) <= 180 for label in type_labels)]
        best = [box for box in boxes if normalize(box.text) == "best match" and box.score >= .70]
        if len(best) == 1:
            anchor = best[0]
            preferred = [box for box in candidates if 8 < box.center[1] - anchor.center[1] < 150
                         and abs(box.center[0] - anchor.center[0]) < 180]
            if preferred:
                return preferred
        return candidates


    def _select_windows_apps_category(self, markers: list[TextBox]) -> None:
        tabs = [box for box in markers if normalize(box.text) == "apps" and box.score >= .75]
        if len(tabs) != 1:
            raise ForgeError("Could not verify the local Apps category in Windows Search. Open the app manually.")
        tab = tabs[0]
        self._untouched()
        self._verify_focus()
        visible = self._text(self._capture(), self._bounds)
        if not any(normalize(box.text) == "apps" and box.score >= .75 and
                   abs(box.center[0] - tab.center[0]) + abs(box.center[1] - tab.center[1]) < 24
                   for box in visible):
            raise ForgeError("The local Apps category changed before selection.")
        self.input.moveTo(*tab.center, duration=self.motion, tween=self.input.easeInOutQuad)
        self._pointer = tab.center
        self._untouched()
        self._verify_focus()
        self.input.click()
        self._pointer = tuple(self.input.position())
        time.sleep(.25)
        self._verify_focus()


    def search(self, query: str) -> list[TextBox]:
        started = time.monotonic()
        _logger.info("desktop.search.start query=%s os=%s", query[:64], sys.platform)
        if not query.isascii() or not re.fullmatch(r"[A-Za-z0-9 ._+-]{1,64}", query):
            raise ForgeError("The app search requires a short plain application name")
        self._pointer = tuple(self.input.position())
        before = self._capture()
        original_focus = self._focus()
        self._untouched()
        if os.name == "nt":
            # Windows Search is a visible native launcher and avoids the focus
            # handoff from the Start menu to SearchHost when typing.
            self.input.hotkey("win", "s")
        else:
            self.input.press("winleft")
        try:
            markers = self._wait_for_launcher(before)
        except ForgeError:
            if not self._cinnamon:
                raise
            self._untouched()
            current = self._capture()
            if original_focus is None or self._focus() != original_focus or before.shape != current.shape:
                raise
            # Retry once if Super toggled a previously verified menu closed, or
            # if no popup was observed at all and the user's focus is unchanged.
            prior_menu = self._cinnamon_pane(self._cinnamon_probe(before, self._cinnamon_hint(before))) is not None
            try:
                self._regions(before, current)
            except ForgeError as exc:
                unchanged = str(exc) == "The application launcher did not visibly open."
            else:
                unchanged = False
            if not (prior_menu or unchanged):
                raise
            _logger.info("desktop.launcher.retry prior_menu=%s unchanged=%s", prior_menu, unchanged)
            before = current
            self.input.press("winleft")
            markers = self._wait_for_launcher(before)
        search = [box for box in markers if "search" in normalize(box.text)]
        self._search_label = search[0].center if search else None
        if os.name == "nt":
            # Select the local apps category before entering a user-specific name.
            self._select_windows_apps_category(markers)
        self._untouched()
        self._verify_focus()
        self.input.write(query, interval=.035)
        time.sleep(.4)
        self._untouched()
        self._verify_focus()
        result = self._text(self._capture(), self._result_bounds or self._bounds)
        if os.name == "nt":
            # Only let app-type search results through. Search can display a
            # web result with the same text as an installed program.
            result = self._windows_app_results(result)
        if self._cinnamon_result_left is not None:
            result = [box for box in result if box.bounds is not None and box.bounds[0] >= self._cinnamon_result_left - 8]
        if self._search_label is not None:
            x, y = self._search_label
            result = [box for box in result if not (normalize(box.text) == normalize(query)
                       and abs(box.center[1] - y) <= 22 and abs(box.center[0] - x) < 180)]
        _logger.info("desktop.search.complete query=%s boxes=%s elapsed_ms=%.0f", query[:64], len(result), (time.monotonic()-started)*1000)
        return result

    def dismiss(self) -> None:
        self._untouched()
        self._verify_focus()
        self.input.press("winleft" if self._cinnamon else "esc")

    def choose(self, candidate: TextBox, application: Application) -> bool:
        if self._bounds is None:
            raise ForgeError("The launcher has not been observed")
        self._untouched()
        self._verify_focus()
        # Confirm the same label at the same position immediately before clicking.
        screen = self._capture()
        region = self._result_bounds or self._bounds
        if candidate.bounds is not None:
            l, t, r, b = candidate.bounds
            region = (max(region[0], l - 18), max(region[1], t - 12), min(region[2], r + 18), min(region[3], b + 12))
        current = self._text(screen, region)
        if not current and region != (self._result_bounds or self._bounds):
            current = self._text(screen, self._result_bounds or self._bounds)
        if not any(normalize(box.text) == normalize(candidate.text) and
                   abs(box.center[0] - candidate.center[0]) + abs(box.center[1] - candidate.center[1]) < 30
                   for box in current):
            raise ForgeError("The application result changed before selection")
        self._untouched()
        self.input.moveTo(*candidate.center, duration=self.motion, tween=self.input.easeInOutQuad)
        self._pointer = candidate.center
        self._untouched()
        self._verify_focus()
        previous = self._window_snapshot()
        self._untouched()
        self.input.click()
        self._last_launch = (application.identifier, time.monotonic())
        _logger.info("desktop.launch.clicked app=%s score=%.2f", application.name, candidate.score)
        self._pointer = tuple(self.input.position())
        return self._wait_for_app(application, previous)

    def _wait_for_app(self, application: Application, previous: dict[int, WindowIdentity] | None) -> bool:
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            self._untouched()
            if self._active_matches(application):
                current = self._window_snapshot()
                handle = self._active_handle()
                if previous is not None and current is not None and handle in current and handle not in previous:
                    window = current[handle]
                    if window.process and window.classes:
                        self._owned_windows[window] = application
                _logger.info("desktop.launch.verified app=%s elapsed_ms=%.0f", application.name, (time.monotonic()-self._last_launch[1])*1000)
                return True
            time.sleep(.25)
        _logger.warning("desktop.launch.unverified app=%s timeout_s=12", application.name)
        return False

    def activate_existing(self, application: Application) -> bool:
        """Bring an already open, identified X11 window into view without relaunching it."""
        if not sys.platform.startswith("linux") or not isinstance(getattr(self, "input", None), X11Input):
            return False
        windows = self._window_snapshot()
        if not windows:
            return False
        names = {normalize(value) for value in (*application.window_classes, application.identifier.removesuffix(".desktop").split(".")[-1])}
        matches = [window for window in windows.values() if window.process and names.intersection(map(normalize, window.classes))]
        if not matches:
            return False
        self._pointer = tuple(self.input.position())
        focus = self._active_handle()
        target = matches[0]
        self._untouched()
        if self._active_handle() != focus or (self._window_snapshot() or {}).get(target.handle) != target:
            raise ForgeError("Desktop interaction stopped because the window changed")
        from Xlib import X, error, protocol
        display = self.input.display
        try:
            event = protocol.event.ClientMessage(window=target.handle, client_type=display.intern_atom("_NET_ACTIVE_WINDOW"),
                                                  data=(32, [2, X.CurrentTime, focus or 0, 0, 0]))
            display.screen().root.send_event(event, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
            display.sync()
        except (OSError, error.XError):
            return False
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            self._untouched()
            if self._active_handle() == target.handle and self.is_active(application):
                _logger.info("desktop.existing_window.activated app=%s", application.name)
                return True
            time.sleep(.1)
        raise ForgeError(f"{application.name} is already open, but its window could not be brought forward.")

    def launch_registered(self, application: Application) -> bool:
        """Use Cinnamon's visible Run dialog for one exact registered desktop ID."""
        if not self._cinnamon or not shutil.which("gtk-launch") or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,125}\.desktop", application.identifier):
            return False
        self._untouched()
        original = self._focus()
        before = self._capture()
        height, width = before.shape[:2]
        region = (width // 5, height // 4, width * 4 // 5, height * 3 // 4)
        self.input.hotkey("alt", "F2")
        markers = []
        for _ in range(4):
            time.sleep(.35)
            self._untouched()
            screen = self._capture()
            if screen.shape != before.shape:
                raise ForgeError("Display layout changed during application launch")
            import numpy as np
            left, top, right, bottom = region
            delta = np.max(np.abs(before[top:bottom:4,left:right:4].astype(np.int16) - screen[top:bottom:4,left:right:4]),axis=2)
            if np.count_nonzero(delta > 18) < 150:
                continue
            markers = self._text(screen, region)
            if any(normalize(box.text) == "run a command" and box.score >= .75 for box in markers):
                break
        else:
            _logger.warning("desktop.registered_launch.dialog_unverified app=%s", application.name)
            return False
        self._launcher_focus = self._focus()
        self._untouched()
        self._verify_focus()
        if original is None or self._launcher_focus is None:
            return False
        title = next(box for box in markers if normalize(box.text) == "run a command" and box.score >= .75)
        command = "gtk-launch " + application.identifier.removesuffix(".desktop")
        self.input.hotkey("ctrl", "a")
        self.input.write(command, interval=.025)
        time.sleep(.25)
        self._untouched()
        self._verify_focus()
        visible = self._text(self._capture(), region)
        entry = [box for box in visible if box.score >= .65 and 8 <= box.center[1] - title.center[1] <= 160
                 and abs(box.center[0] - title.center[0]) <= 400]
        # OCR can separate the executable and desktop ID into adjacent boxes.
        # Confirm the complete typed row, not just one matching word.
        verified = any(normalize(box.text) == normalize(command) and box.score >= .72 for box in entry)
        if not verified:
            for first in entry:
                if normalize(first.text) != "gtk launch" or first.bounds is None:
                    continue
                verified = any(second.bounds is not None and 0 <= second.bounds[0]-first.bounds[2] <= 35
                               and abs(second.center[1]-first.center[1]) <= 13
                               and normalize(f"{first.text} {second.text}") == normalize(command) for second in entry)
                if verified:
                    break
        if not verified:
            _logger.info("desktop.registered_launch.echo_unverified app=%s matching_boxes=%s", application.name,
                         [box.text[:80] for box in entry if "gtk" in normalize(box.text) or normalize(application.name) in normalize(box.text)])
            self.input.press("esc")
            raise ForgeError(f"I couldn't verify the typed launcher for {application.name}.")
        previous = self._window_snapshot()
        self._untouched()
        self._verify_focus()
        self.input.press("enter")
        self._last_launch = (application.identifier, time.monotonic())
        _logger.info("desktop.registered_launch.submitted app=%s", application.name)
        return self._wait_for_app(application, previous)

    def is_active(self, application: Application) -> bool:
        return self._active_matches(application)

    def recently_selected(self, application: Application) -> bool:
        selected = getattr(self, "_last_launch", None)
        return bool(selected and selected[0] == application.identifier and time.monotonic() - selected[1] < 18)

    def search_web(self, application: Application, query: str, *, provider: str = "duckduckgo") -> bool:
        if not application.browser or not self.is_active(application):
            raise ForgeError("I could not verify the requested browser is in the foreground.")
        if not query.strip() or len(query) > 500 or any(ord(character) < 32 for character in query):
            raise ForgeError("Use a short, plain browser search phrase.")
        signature = (application.identifier, provider, sha256(query.encode("utf-8")).hexdigest())
        previous = getattr(self, "_last_search", None)
        if previous and previous[:3] == signature and time.monotonic() - previous[3] < 8:
            _logger.info("desktop.browser_search.duplicate_prevented app=%s", application.name)
            return False
        base = "https://www.google.com/search?" if provider == "google" else "https://duckduckgo.com/?"
        address = base + urlencode({"q": query})
        self._pointer = tuple(self.input.position())
        self._launcher_focus = self._focus()
        if self._launcher_focus is None:
            raise ForgeError("Could not verify the browser window before typing.")
        self._untouched()
        self._verify_focus()
        # A new tab preserves the page the user was working on.
        self.input.hotkey("ctrl", "t")
        time.sleep(.25)
        self._untouched()
        self._verify_focus()
        self.input.hotkey("ctrl", "l")
        self._verify_focus()
        for index in range(0, len(address), 24):
            self._untouched()
            self._verify_focus()
            self.input.write(address[index:index+24], interval=.012)
        self._untouched()
        self._verify_focus()
        self.input.press("enter")
        self._last_search = (*signature, time.monotonic())
        _logger.info("desktop.browser_search.submitted app=%s provider=%s query_chars=%s", application.name, provider, len(query))
        return True

    def _search_bar_bounds(self, screen, *, expanded: bool = False) -> tuple[int, int, int, int]:
        height, width = screen.shape[:2]
        left, top, right, bottom = 0, 0, width, height
        if isinstance(getattr(self, "input", None), X11Input):
            from Xlib import error
            try:
                display = self.input.display
                window = display.create_resource_object("window", self._active_handle())
                geometry = window.get_geometry()
                position = display.screen().root.translate_coords(window, 0, 0)
                left, top = max(0, position.x), max(0, position.y)
                right, bottom = min(width, position.x + geometry.width), min(height, position.y + geometry.height)
            except (OSError, AttributeError, TypeError, error.XError):
                pass
        w, h = right - left, bottom - top
        if w < 100 or h < 100:
            left, top, right, bottom = 0, 0, width, height
            w, h = width, height
        return (left + w // (8 if expanded else 4), top, right - w // (8 if expanded else 4),
                min(bottom, top + (max(180,h // 4) if expanded else min(140,h))))

    def search_application(self, application: Application, query: str) -> bool:
        """Use a verified app's documented search control and leave its results visible."""
        if not application.matches("Spotify"):
            raise ForgeError(f"I don't have a verified in-app search control for {application.name} yet.")
        if not self.is_active(application) or not query.strip() or len(query) > 250 or not query.isascii() or any(ord(c) < 32 for c in query):
            raise ForgeError("I couldn't verify the app or search phrase.")
        self._pointer = tuple(self.input.position())
        self._launcher_focus = self._focus()
        if self._launcher_focus is None:
            raise ForgeError("I couldn't verify Spotify's foreground window.")
        self._untouched()
        self._verify_focus()
        search = []
        previous_query = getattr(self, "_last_application_query", None)
        labels = {"search for anything", "what do you want to play", "search spotify", "search for a song artist or album"}
        if previous_query is not None:
            labels.add(normalize(previous_query))
        # An app's foreground window can be created before its web-based UI is
        # ready. Observe the actual search field first, then navigate if needed.
        for attempt in range(5):
            self._untouched()
            self._verify_focus()
            screen = self._capture()
            bounds = self._search_bar_bounds(screen, expanded=attempt >= 3)
            boxes = self._text(screen, bounds)
            if any(box.score >= .75 and normalize(box.text) == normalize(query) for box in boxes):
                self._last_application_query = query
                _logger.info("desktop.application_search.already_visible app=%s query_chars=%s", application.name, len(query))
                return True
            search = [box for box in boxes if box.score >= .72 and normalize(box.text) in labels]
            if search:
                break
            if attempt in {1,3}:
                self.input.hotkey("ctrl", "l")
            time.sleep(.65)
        if not search:
            raise ForgeError("Spotify opened, but I couldn't verify its search box.")
        if len(search) != 1:
            raise ForgeError("Spotify displayed more than one possible search box.")
        self._untouched()
        self._verify_focus()
        self.input.moveTo(*search[0].center, duration=self.motion, tween=self.input.easeInOutQuad)
        self._pointer = search[0].center
        self._untouched()
        self._verify_focus()
        self.input.click()
        self.input.hotkey("ctrl", "a")
        self.input.write(query, interval=.025)
        time.sleep(.6)
        self._untouched()
        self._verify_focus()
        x, y = search[0].center
        verification = (max(bounds[0], x - 260), max(bounds[1], y - 40), min(bounds[2], x + 260), min(bounds[3], y + 40))
        visible = self._text(self._capture(), verification)
        if not any(normalize(query) in normalize(box.text) and box.score >= .65 for box in visible):
            visible = self._text(self._capture(), bounds)
        if not any(normalize(query) in normalize(box.text) and box.score >= .65 for box in visible):
            raise ForgeError("I typed the search but couldn't verify it appeared in Spotify.")
        self._last_application_query = query
        _logger.info("desktop.application_search.verified app=%s query_chars=%s", application.name, len(query))
        return True


    def _active_handle(self) -> int | None:
        focus = self._focus()
        try:
            return int(focus, 0) if focus else None
        except ValueError:
            return None

    def _window_snapshot(self) -> dict[int, WindowIdentity] | None:
        """Identify managed windows without touching their content or their focus."""
        windows: dict[int, WindowIdentity] = {}
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            user = _windows_user32()
            callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            @callback_type
            def collect(hwnd, _):
                # Include hidden top-level windows so activating one is not new ownership.
                pid = wintypes.DWORD()
                user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                name = ctypes.create_unicode_buffer(256)
                user.GetClassNameW(hwnd, name, len(name))
                if pid.value and name.value:
                    windows[int(hwnd)] = WindowIdentity(int(hwnd), pid.value, (name.value,))
                return True

            user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
            user.EnumWindows.restype = wintypes.BOOL
            return windows if user.EnumWindows(collect, 0) else None
        try:
            from Xlib import X, error
            display = self.input.display
            root = display.screen().root
            client_list = root.get_full_property(display.intern_atom("_NET_CLIENT_LIST"), X.AnyPropertyType)
            if client_list is None:
                return None
            for handle in client_list.value:
                try:
                    window = display.create_resource_object("window", int(handle))
                    pid = window.get_full_property(display.intern_atom("_NET_WM_PID"), X.AnyPropertyType)
                    classes = window.get_wm_class() or ()
                    windows[int(handle)] = WindowIdentity(int(handle), int(pid.value[0]) if pid is not None and len(pid.value) else 0, tuple(classes))
                except error.XError:
                    continue
            return windows
        except (AttributeError, OSError):
            return None

    def _request_window_close(self, window: WindowIdentity) -> bool:
        current = self._window_snapshot()
        if current is None or current.get(window.handle) != window:
            return False
        if os.name == "nt":
            post = _windows_user32().PostMessageW
            return bool(post(window.handle, 0x0010, 0, 0))  # WM_CLOSE
        try:
            from Xlib import X, error, protocol
            display = self.input.display
            event = protocol.event.ClientMessage(window=window.handle, client_type=display.intern_atom("_NET_CLOSE_WINDOW"),
                data=(32, [X.CurrentTime, 2, 0, 0, 0]))
            display.screen().root.send_event(event, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
            display.sync()
            return True
        except (OSError, error.XError):
            return False

    def close_owned(self, application: Application | None = None) -> tuple[int, int]:
        """Request normal window closure once, preserving save prompts and existing windows."""
        requested = 0
        pending: list[WindowIdentity] = []
        with FileLock(self._config.controls_dir / "desktop-input.lock", timeout=0):
            for window, owner in list(self._owned_windows.items()):
                if application is not None and owner.identifier != application.identifier:
                    continue
                self._owned_windows.pop(window)
                if self._request_window_close(window):
                    requested += 1
                    pending.append(window)
            deadline = time.monotonic() + 2
            while pending and time.monotonic() < deadline:
                current = self._window_snapshot()
                if current is None:
                    break
                pending = [window for window in pending if current.get(window.handle) == window]
                if pending:
                    time.sleep(.1)
        return requested - len(pending), len(pending)

    def close_active(self, app: Application) -> bool:
        """An explicitly requested close may target the verified foreground app."""
        with FileLock(self._config.controls_dir / "desktop-input.lock", timeout=0):
            handle = self._active_handle()
            current = self._window_snapshot()
            if handle is None or current is None or handle not in current or not self._active_matches(app):
                return False
            if self._active_handle() != handle:
                return False
            window = current[handle]
            if not window.process or not window.classes:
                return False
            if self._request_window_close(window):
                self._owned_windows.pop(window, None)
                return True
            return False

    def _active_matches(self, app: Application) -> bool:
        labels = []
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            user32 = _windows_user32()
            kernel32 = ctypes.windll.kernel32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return False
            title = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, title, len(title))
            labels.append(title.value)
            window_class = ctypes.create_unicode_buffer(256)
            if user32.GetClassNameW(hwnd, window_class, len(window_class)):
                labels.append(window_class.value)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            handle = kernel32.OpenProcess(0x1000, False, pid.value)
            if handle:
                try:
                    image = ctypes.create_unicode_buffer(1024)
                    length = wintypes.DWORD(len(image))
                    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
                    if kernel32.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(length)):
                        labels.append(Path(image.value).stem)
                finally:
                    kernel32.CloseHandle(handle)
        elif isinstance(getattr(self, "input", None), X11Input):
            try:
                from Xlib import error
                ident = self._active_handle()
                if ident is not None:
                    window = self.input.display.create_resource_object("window", ident)
                    labels.extend(window.get_wm_class() or ())
            except (OSError, error.XError):
                return False
        elif shutil.which("xprop"):
            try:
                active = external_run(["xprop", "-root", "_NET_ACTIVE_WINDOW"], capture_output=True, text=True, timeout=1).stdout
                match = re.search(r"0x[0-9a-fA-F]+", active)
                if match:
                    ident = int(match.group(), 16)
                    result = external_run(["xprop", "-id", hex(ident), "WM_CLASS"], capture_output=True, text=True, timeout=1)
                    if result.returncode == 0:
                        labels.extend(re.findall(r'"([^"]+)"', result.stdout))
            except (OSError, ValueError, subprocess.TimeoutExpired):
                return False
        if any(normalize(label) == normalize(cls) for label in labels for cls in app.window_classes):
            return True
        identity = app.identifier.removesuffix(".desktop").removesuffix(".lnk").split(".")[-1]
        words = set(normalize(app.name).split()) - {"web", "browser", "application"}
        if identity and any(normalize(identity) == normalize(label) for label in labels):
            return True
        if any(brand in words for brand in {"firefox", "brave", "chrome", "edge", "chromium", "opera", "vivaldi"}):
            words -= {"google", "microsoft", "mozilla"}
            if words == {"edge"} and any(normalize(label) == "msedge" for label in labels):
                return True
        return bool(words) and any(words <= set(normalize(label).split()) for label in labels)


def open_visible(name: str, config: Config, *, backend: DesktopBackend | None = None,
                 apps: list[Application] | None = None, choose_alternative=None, language: str = "en") -> str:
    name = canonical_app_name(name)
    if backend is not None and not isinstance(backend, NativeDesktop):
        return _open_visible(name, config, backend=backend, apps=apps, choose_alternative=choose_alternative, language=language)
    try:
        with FileLock(config.controls_dir / "desktop-input.lock", timeout=0):
            return _open_visible(name, config, backend=backend, apps=apps, choose_alternative=choose_alternative, language=language)
    except LockTimeoutError as exc:
        raise ForgeError("Another Forge session is already controlling the desktop. Try again when it finishes.") from exc


def open_browser_search(name: str, query: str, config: Config, *, backend: NativeDesktop,
                        apps: list[Application], choose_alternative=None, provider: str = "duckduckgo") -> str:
    if not config.desktop_control:
        raise ForgeError("Desktop interaction is disabled in settings.")
    browsers = [app for app in apps if app.browser]
    generic = normalize(name) in {"browser", "web browser"}
    target = default_browser(apps) if generic else next((app for app in browsers if app.matches(name)), None)
    if target is None and browsers and choose_alternative is not None:
        target = choose_alternative(browsers)
    if target is None:
        return "I couldn't select an installed browser. Choose an available browser and try again."
    try:
        with FileLock(config.controls_dir / "desktop-input.lock", timeout=0):
            if not backend.is_active(target):
                outcome = _open_visible(target.name, config, backend=backend, apps=browsers, choose_alternative=choose_alternative, language="en")
                if not backend.is_active(target):
                    return outcome
            if backend.search_web(target, query, provider=provider) is False:
                return "Those search results are already open."
    except LockTimeoutError as exc:
        raise ForgeError("Another Forge session is already controlling the desktop.") from exc
    return f"I opened the search results in {target.name}."


def open_application_search(application: Application, query: str, config: Config, *, backend: NativeDesktop,
                            apps: list[Application]) -> str:
    if not config.desktop_control:
        raise ForgeError("Desktop interaction is disabled in settings.")
    if not application.matches("Spotify"):
        return f"I can open {application.name}, but its in-app search control is not supported yet."
    try:
        with FileLock(config.controls_dir / "desktop-input.lock", timeout=0):
            if not backend.is_active(application):
                outcome = _open_visible(application.name, config, backend=backend, apps=apps, choose_alternative=None)
                if not backend.is_active(application):
                    return outcome
            backend.search_application(application, query)
    except LockTimeoutError as exc:
        raise ForgeError("Another Forge session is already controlling the desktop.") from exc
    return f"I searched {application.name} for {query}."


def _open_visible(name: str, config: Config, *, backend: DesktopBackend | None,
                  apps: list[Application] | None, choose_alternative, language: str = "en") -> str:
    if not config.desktop_control:
        raise ForgeError("Desktop interaction is disabled in settings.")
    apps = installed_apps() if apps is None else apps
    generic = normalize(name) in {"browser", "web browser"}
    matches = [app for app in apps if app.matches(name)]
    exact = [app for app in matches if normalize(app.name) == normalize(name)]
    if not generic and len(exact or matches) > 1:
        return "More than one installed application matches that name. Choose the full application name: " + ", ".join(app.name for app in exact or matches) + "."
    target = default_browser(apps) if generic else next(iter(exact or matches), None)
    if generic and target is None:
        browsers = [app for app in apps if app.browser]
        if browsers and choose_alternative is not None:
            target = choose_alternative(browsers)
        if target is None:
            return "No unambiguous default browser was selected."
    backend = backend if backend is not None else NativeDesktop(config)
    if target is not None and isinstance(backend, NativeDesktop):
        if backend.is_active(target):
            _logger.info("desktop.launch.already_active app=%s", target.name)
            return f"{target.name} is already open and active."
        if backend.activate_existing(target):
            return f"I brought {target.name} forward."
        if backend.recently_selected(target):
            _logger.info("desktop.launch.duplicate_prevented app=%s", target.name)
            return f"I already selected {target.name}. Give its window time to appear before retrying."
    query = target.name if target is not None and (generic or normalize(name) not in normalize(target.name)) else name
    try:
        results = backend.search(query)
    except ForgeError as exc:
        # Only recover when the launcher was not observed. Never continue after
        # pointer movement, screen-layout changes, or an unsafe focus change.
        if target is not None and isinstance(backend, NativeDesktop) and ("visible application launcher" in str(exc) or "launcher did not visibly open" in str(exc)):
            _logger.info("desktop.launch.fallback app=%s", target.name)
            if backend.launch_registered(target):
                return f"Opened {target.name} through the registered desktop launcher."
        raise
    if target is None:
        backend.dismiss()
        choices = [app for app in apps if app.browser] if browser_request(name) else []
        if choices:
            if choose_alternative is None:
                return tr(language, "{name} is unavailable. Installed alternatives: {choices}.", name=name, choices=", ".join(app.name for app in choices))
            target = choose_alternative(choices)
            if target is not None:
                results = backend.search(target.name)
            else:
                return tr(language, "{name} is unavailable. Installed alternatives: {choices}.", name=name, choices=", ".join(app.name for app in choices))
        else:
            return tr(language, "I could not find an installed application matching {name}.", name=name)
    assert target is not None
    matches = [box for box in results if box.score >= .75 and target.matches(box.text)]
    if len(matches) > 1 and normalize(target.name) != normalize(query):
        registered_label = [box for box in matches if normalize(box.text) == normalize(target.name)]
        if len(registered_label) == 1:
            matches = registered_label
    # Never click an ambiguous text match or a result inferred only from inventory.
    _logger.info("desktop.launch.matches app=%s count=%s", target.name, len(matches))
    if len(matches) != 1:
        # Restrict diagnostic OCR snippets to labels resembling the requested app.
        near = [f"{box.text[:60]} ({box.score:.2f})" for box in results
                if SequenceMatcher(None, normalize(box.text), normalize(target.name)).ratio() >= .65][:5]
        _logger.info("desktop.launch.near_labels app=%s labels=%s", target.name, near)
        backend.dismiss()
        if isinstance(backend, NativeDesktop) and backend.launch_registered(target):
            return f"Opened {target.name} through the registered desktop launcher."
        raise ForgeError(f"I found {target.name} in the app inventory, but could not verify a unique visible launcher result.")
    if not backend.choose(matches[0], target):
        raise ForgeError(f"I selected {target.name}, but could not verify its window appeared.")
    return tr(language, "Opened {app} through the desktop launcher.", app=target.name)
