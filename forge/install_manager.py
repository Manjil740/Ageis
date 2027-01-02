"""Per-user Forge setup, repair and removal with a recorded ownership manifest."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
import base64
import json
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4
import zipfile
from urllib.request import Request, build_opener, ProxyHandler

from forge.config import Config, initialize_data, load_config
from forge.runtime import external_popen, external_run, WINDOWS_RUNTIME_DIR
from forge.windows_runtime import prepare_windows_runtime, remove_windows_runtime, runtime_executable
from forge.errors import ConfigError, ForgeError, LockTimeoutError
from forge.settings import merge_values, save_configuration, _atomic_text
from forge.storage import FileLock, JsonObject, read_json, write_json


MANIFEST = ".forge-install.json"
REMOVED = ".forge-removed.json"
SOURCE_ROOT = Path(__file__).resolve().parent.parent
_ROOT_FILES = {"main.py", "install.py", "uninstall.py", "forge_launch.py", "pyproject.toml",
               "README.md", "SETUP.md", "TODO.md", "requirements.txt", "prompt.md"}
_DATA_ENTRIES = {"plans", "memory", "logs", "controls", "voice", "approvals", "research", "notifications", "downloads",
                 "settings.json", "settings.json.lock", ".forge-data.json", "ollama-start.log"}
Progress = Callable[[str], None]
INSTALL_CHOICES = ("voice", "desktop", "automation", "wake", "piper", "pull_models", "download_voice", "shortcut", "startup", "windows_executable")


def default_install_dir() -> Path:
    if os.name == "nt":
        return Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "Forge"
    return Path(os.getenv("XDG_DATA_HOME", str(Path.home() / ".local/share"))) / "forge"


def default_data_dir() -> Path:
    return default_install_dir().with_name(default_install_dir().name + "-data")


def ollama_executable() -> str | None:
    command = shutil.which("ollama")
    if command is None and os.name == "nt":
        candidate = Path(os.getenv("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
        command = str(candidate) if candidate.is_file() else None
    if command is None and sys.platform.startswith("linux"):
        for candidate in (Path("/usr/local/bin/ollama"), Path.home() / ".local/bin/ollama"):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return command


def hardware_summary() -> JsonObject:
    ram = 0
    if sys.platform.startswith("linux"):
        try:
            line = next(line for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemTotal:"))
            ram = round(int(line.split()[1]) / 1024 / 1024, 1)
        except (OSError, ValueError, StopIteration):
            pass
    elif os.name == "nt":
        import ctypes
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in ("total", "avail", "total_page", "avail_page",
                                                      "total_virtual", "avail_virtual", "avail_extended")
            ]
        state = MemoryStatus()
        state.length = ctypes.sizeof(state)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
            ram = round(state.total / 1024**3, 1)
    root = default_install_dir()
    parent = next((path for path in root.parents if path.exists()), Path.home())
    gpu = "Unknown or integrated"
    if shutil.which("nvidia-smi"):
        try:
            result = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                                    capture_output=True, text=True, timeout=2, check=False,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            if result.returncode == 0 and result.stdout.strip():
                gpu = result.stdout.strip().splitlines()[0]
        except (OSError, subprocess.TimeoutExpired):
            pass
    inputs, outputs = ["default"], ["default"]
    try:
        # Some audio drivers block during enumeration, so bound the probe independently.
        probe = subprocess.run([sys.executable, "-c", "import json,sounddevice; print(json.dumps(list(sounddevice.query_devices())))"],
                               capture_output=True, text=True, timeout=4, check=True,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        for device in json.loads(probe.stdout):
            name = str(device["name"])
            if device["max_input_channels"] and name not in inputs:
                inputs.append(name)
            if device["max_output_channels"] and name not in outputs:
                outputs.append(name)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass
    models: list[str] = []
    if ollama_executable() is not None:
        try:
            opener = build_opener(ProxyHandler({}))
            with opener.open("http://127.0.0.1:11434/api/tags", timeout=1.0) as response:
                catalog = json.loads(response.read(1024 * 1024))
            models = [item["name"] for item in catalog.get("models", []) if isinstance(item, dict) and isinstance(item.get("name"), str)]
        except (OSError, ValueError, AttributeError):
            pass
    return {"os": platform.system(), "architecture": platform.machine(), "python": platform.python_version(),
            "cpu_threads": os.cpu_count() or 1, "ram_gb": ram,
            "free_disk_gb": round(shutil.disk_usage(parent).free / 1024**3, 1),
            "ollama": ollama_executable() is not None, "gpu": gpu,
            "installed_models": models, "input_devices": inputs, "output_devices": outputs}


def _safe_root(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if path.is_symlink():
        raise ConfigError("Installation and data directories must be real directories")
    root = path.resolve()
    if root in {Path.home().resolve(), Path(root.anchor)}:
        raise ConfigError("Choose a dedicated directory for Forge")
    return root


def _manifest(root: Path) -> JsonObject:
    path = root / MANIFEST
    if not path.is_file() or path.is_symlink():
        raise ConfigError("No managed Forge installation was found at this location")
    data = read_json(path)
    if not isinstance(data, dict) or data.get("version") != 1 or data.get("root") != str(root):
        raise ConfigError("The installation manifest is invalid")
    if not isinstance(data.get("id"), str) or not isinstance(data.get("files"), list):
        raise ConfigError("The installation manifest is incomplete")
    return data


def data_locations(manifest: JsonObject) -> list[dict]:
    locations = manifest.get("data_locations")
    if isinstance(locations, list) and all(isinstance(item, dict) and isinstance(item.get("path"), str)
                                           and isinstance(item.get("id"), str) for item in locations):
        return locations
    if isinstance(manifest.get("data_dir"), str) and isinstance(manifest.get("data_id"), str):
        return [{"path": manifest["data_dir"], "id": manifest["data_id"]}]
    return []


def attach_data(root: Path, manifest: JsonObject, data: Path) -> None:
    data = _safe_root(data)
    if data == root or data.is_relative_to(root) or root.is_relative_to(data):
        raise ConfigError("Choose separate installation and data directories")
    locations = data_locations(manifest)
    for item in locations:
        old = Path(item["path"])
        if old != data and (old.is_relative_to(data) or data.is_relative_to(old)):
            raise ConfigError("Choose a new data directory separate from previously retained data")
    marker = data / ".forge-data.json"
    data.mkdir(parents=True, exist_ok=True)
    if marker.exists():
        if marker.is_symlink():
            raise ConfigError("Invalid Forge data marker")
        existing = read_json(marker)
        if not isinstance(existing, dict) or not isinstance(existing.get("id"), str):
            raise ConfigError("Invalid Forge data ownership marker")
        owner = existing.get("owner_root")
        if isinstance(owner, str) and owner != str(root) and (Path(owner) / MANIFEST).is_file():
            raise ConfigError("This data directory is still attached to another Forge installation")
        data_id = existing["id"]
    else:
        if any((data / name).exists() or (data / name).is_symlink() for name in _DATA_ENTRIES):
            # A previous source-based Forge setup is recognizable by its stores.
            try:
                valid_legacy = all(not (data / name).is_symlink() for name in ("settings.json", "memory", "memory/facts.json", "memory/vectors.json")) and (
                    isinstance(read_json(data / "settings.json"), dict)
                    and isinstance(read_json(data / "memory" / "facts.json"), dict)
                    and isinstance(read_json(data / "memory" / "vectors.json"), list)
                )
            except ForgeError:
                valid_legacy = False
            if not valid_legacy:
                raise ConfigError("Choose a dedicated data directory or an existing recognized Forge data store")
        data_id = uuid4().hex
    write_json(marker, {"id": data_id, "owner_root": str(root)})
    locations = [item for item in locations if item["path"] != str(data)]
    locations.append({"path": str(data), "id": data_id})
    manifest.update({"data_dir": str(data), "data_id": data_id, "data_locations": locations})
    write_json(root / MANIFEST, manifest)


def _managed_path(root: Path, relative: str) -> Path:
    part = Path(relative)
    if part.is_absolute() or ".." in part.parts or not part.parts:
        raise ConfigError("Unsafe path in installation manifest")
    if part.parts[0] not in _ROOT_FILES | {"forge", ".env"}:
        raise ConfigError("Attempted to remove an unmanaged path")
    target = root / part
    if target.parent.resolve() != target.parent or not target.parent.is_relative_to(root):
        raise ConfigError("Managed path traverses a link or leaves the installation")
    return target


def _run(command: list[str], cwd: Path, progress: Progress, cancel: threading.Event) -> None:
    if cancel.is_set():
        raise ConfigError("Installation cancelled")
    env = {key: value for key, value in os.environ.items() if not key.startswith("FORGE_")}
    if binary := ollama_executable():
        env["PATH"] = str(Path(binary).parent) + os.pathsep + env.get("PATH", "")
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, errors="replace",
                               start_new_session=os.name != "nt",
                               creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if os.name == "nt" else 0)
    def output() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            safe = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", line)
            safe = re.sub(r"://[^/\s@]+@", "://[redacted]@", safe)
            if safe.strip():
                progress(safe.strip()[-400:])
    reader = threading.Thread(target=output, daemon=True)
    reader.start()
    while process.poll() is None:
        if cancel.wait(0.15):
            try:
                if os.name == "nt":
                    # Hidden Windows processes have no console to receive CTRL_BREAK.
                    from forge.tools.shell import _kill_process_tree
                    _kill_process_tree(process)
                else:
                    os.killpg(process.pid, signal.SIGTERM)
            except (OSError, ValueError):
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            reader.join(timeout=2)
            raise ConfigError("Installation cancelled")
    reader.join(timeout=2)
    if process.returncode:
        raise ConfigError(f"Installation step failed (exit {process.returncode}): {Path(command[0]).name}")


def _python(root: Path) -> Path:
    return root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _ensure_venv(root: Path, progress: Progress, cancel: threading.Event, source: Path = SOURCE_ROOT) -> None:
    if (root / ".venv").is_symlink():
        raise ConfigError("Refusing to use a linked virtual environment")
    if _python(root).is_file():
        try:
            _run([str(_python(root)), "-m", "pip", "--version"], root, progress, cancel)
            return
        except ConfigError:
            if cancel.is_set():
                raise
    progress("Preparing an isolated Python environment")
    try:
        _run([sys.executable, "-m", "venv", str(root / ".venv")], root, progress, cancel)
    except ConfigError:
        if cancel.is_set():
            raise
        progress("Using an existing Python pip to prepare the isolated environment")
        _run([sys.executable, "-m", "venv", "--without-pip", "--clear", str(root / ".venv")], root, progress, cancel)
        # Existing development checkouts may have a working pip even when
        # the distribution's plain system Python omits pip and ensurepip.
        candidates = list(dict.fromkeys([Path(sys.executable), _python(source)]))
        last_error: ConfigError | None = None
        for candidate in candidates:
            if not candidate.is_file():
                continue
            try:
                _run([str(candidate), "-m", "pip", "--version"], root, progress, cancel)
                _run([str(candidate), "-m", "pip", "--python", str(_python(root)), "install", "pip"],
                     root, progress, cancel)
                return
            except ConfigError as exc:
                if cancel.is_set():
                    raise
                last_error = exc
        raise ConfigError("Python's venv/ensurepip or pip prerequisite is missing. Install the appropriate Python virtual-environment package as the user, then retry.") from last_error


def _start_local_ollama(config: Config, progress: Progress, cancel: threading.Event) -> None:
    if config.llm_provider != "ollama" or config.llm_url.rstrip("/") not in {"http://localhost:11434", "http://127.0.0.1:11434"}:
        return
    opener = build_opener(ProxyHandler({}))
    def ready() -> bool:
        try:
            with opener.open(Request(config.llm_url + "/api/tags"), timeout=1) as reply:
                return reply.status == 200
        except OSError:
            return False
    if cancel.is_set() or ready():
        return
    # A Linux system service can still be starting at sign-in. Starting a
    # second user-owned server immediately can bind the port first and expose
    # an empty model catalog instead of the existing system cache.
    if sys.platform.startswith("linux") and shutil.which("systemctl"):
        try:
            state = external_run(["systemctl", "show", "ollama.service", "--property=ActiveState", "--value"],
                                 capture_output=True, text=True, timeout=1, check=False)
            if state.returncode == 0 and state.stdout.strip() in {"activating", "active", "reloading"}:
                progress("Waiting for the existing system Ollama service")
                for _ in range(24):
                    if cancel.wait(.25) or ready():
                        return
        except (OSError, subprocess.TimeoutExpired):
            pass
    binary = ollama_executable()
    if binary is None:
        raise ConfigError("Install Ollama using the official installer and retry.")
    progress("Starting the existing Ollama installation as the current user")
    config.data_dir.mkdir(parents=True, exist_ok=True)
    with (config.data_dir / "ollama-start.log").open("a", encoding="utf-8") as log:
        environment = os.environ.copy()
        environment["OLLAMA_HOST"] = "127.0.0.1:11434"
        process = external_popen([binary, "serve"], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                   env=environment, start_new_session=os.name != "nt",
                                   creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if os.name == "nt" else 0)
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline and process.poll() is None and not cancel.is_set():
        if ready():
            return
        time.sleep(.25)
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    if cancel.is_set():
        return
    raise ConfigError("Ollama could not start. Check ollama-start.log or start Ollama from its official application.")


def _xcb_package_verified(path: Path) -> bool:
    """Verify a cached distribution package against APT's local metadata."""
    try:
        def query(*command: str) -> str:
            return subprocess.run(command, check=True, capture_output=True, text=True, timeout=6).stdout.strip()
        if query("dpkg-deb", "-f", str(path), "Package") != "libxcb-cursor0":
            return False
        if query("dpkg-deb", "-f", str(path), "Architecture") != query("dpkg", "--print-architecture"):
            return False
        version = query("dpkg-deb", "-f", str(path), "Version")
        metadata = query("apt-cache", "show", f"libxcb-cursor0={version}")
        hashes = re.findall(r"^SHA256: ([0-9a-fA-F]{64})$", metadata, re.M)
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        return digest in {value.lower() for value in hashes}
    except (OSError, subprocess.SubprocessError):
        return False


def _prepare_x11_library(root: Path, source: Path, progress: Progress, cancel: threading.Event) -> None:
    """Prepare the optional X11 cursor library in Forge's own environment."""
    platform = os.environ.get("QT_QPA_PLATFORM", "").split(":", 1)[0]
    if not sys.platform.startswith("linux") or platform not in {"", "xcb"} or os.environ.get("WAYLAND_DISPLAY") or not os.environ.get("DISPLAY"):
        return
    probe = [str(_python(root)), "-c", "from forge.ui.native import prepare_desktop_runtime; prepare_desktop_runtime()"]
    try:
        check = subprocess.run(probe, cwd=root, capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return
    if check.returncode == 0 or "libxcb-cursor0" not in check.stderr:
        return
    if not all(shutil.which(name) for name in ("apt-get", "apt-cache", "dpkg", "dpkg-deb")):
        return
    progress("Preparing the X11 cursor library inside Forge's private environment")
    target = root / ".venv" / "forge-native"
    if target.is_symlink():
        raise ConfigError("Refusing to use a linked native library directory")
    cached = source / ".venv" / "forge-native"
    try:
        with tempfile.TemporaryDirectory(prefix="forge-x11-", dir=root / ".venv") as temporary:
            staging = Path(temporary)
            package = next((path for path in sorted(cached.glob("libxcb-cursor0_*.deb"))
                            if path.is_file() and not path.is_symlink() and _xcb_package_verified(path)), None)
            if package is None:
                _run(["apt-get", "-o", "Acquire::http::Timeout=15", "-o", "Acquire::https::Timeout=15",
                      "-o", "Acquire::Retries=0", "download", "libxcb-cursor0"], staging, progress, cancel)
                package = next((path for path in staging.glob("libxcb-cursor0_*.deb") if _xcb_package_verified(path)), None)
            if package is None:
                raise ConfigError("The X11 package could not be verified against the configured APT repository")
            extracted = staging / "extracted"
            _run(["dpkg-deb", "-x", str(package), str(extracted)], staging, progress, cancel)
            library = next((path for path in (extracted / "usr" / "lib").glob("*/libxcb-cursor.so.0")
                            if path.is_file() and path.resolve().is_relative_to(extracted.resolve())), None)
            if library is None:
                raise ConfigError("The verified package did not contain a compatible X11 cursor library")
            destination = target / library.relative_to(extracted)
            if destination.is_symlink() or any(parent.is_symlink() for parent in destination.parents if parent.is_relative_to(target)):
                raise ConfigError("Refusing to write a linked private library path")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as handle:
                temporary_library = Path(handle.name)
            try:
                shutil.copy2(library, temporary_library)
                os.replace(temporary_library, destination)
            finally:
                temporary_library.unlink(missing_ok=True)
        _run(probe, root, progress, cancel)
        progress("Private X11 cursor library is ready")
    except (ConfigError, OSError) as exc:
        if cancel.is_set():
            raise
        progress(f"X11 library preparation needs attention: {exc}")


def _reuse_cached_voice_models(root: Path, source: Path, options: JsonObject, progress: Progress, cancel: threading.Event) -> None:
    try:
        source_data = load_config(base_dir=source).data_dir
    except ForgeError:
        source_data = source / "data"
    if not (source_data / "voice").is_dir():
        return
    script = ("from pathlib import Path; import sys; from forge.config import load_config; "
              "from forge.voice.models import reuse_voice_assets; "
              "count = reuse_voice_assets(load_config(), Path(sys.argv[1]), include_piper=sys.argv[2] == '1'); "
              "print(f'Reused {count} existing local speech asset files.' if count else 'No additional reusable speech assets found.')")
    try:
        _run([str(_python(root)), "-c", script, str(source_data), "1" if options.get("piper") else "0"], root, progress, cancel)
    except ConfigError as exc:
        if cancel.is_set():
            raise
        progress(f"Could not reuse the local speech asset cache: {exc}")


def _copy_source(source: Path, root: Path, manifest: JsonObject) -> None:
    files = [source / name for name in sorted(_ROOT_FILES - {"TODO.md", "prompt.md", "SETUP.md"}) if (source / name).is_file()]
    files += sorted(path for path in (source / "forge").rglob("*") if path.is_file()
                    and "__pycache__" not in path.parts and path.suffix in {".py", ".html", ".css", ".js", ".svg"})
    if source.resolve() == root:
        return
    for path in files:
        relative = path.relative_to(source).as_posix()
        target = _managed_path(root, relative)
        if target.is_symlink():
            raise ConfigError(f"Refusing to replace linked managed file: {target.name}")
        if target.exists() and relative not in manifest["files"]:
            raise ConfigError(f"Refusing to overwrite an unmanaged file: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        if relative not in manifest["files"]:
            manifest["files"].append(relative)
        write_json(root / MANIFEST, manifest)
        shutil.copy2(path, target)


def install_forge(
    location: str, config: Config, options: JsonObject, progress: Progress,
    cancel: threading.Event, *, source: Path = SOURCE_ROOT,
) -> JsonObject:
    from dataclasses import replace
    if os.name == "nt":
        progress("Detected Windows. Preparing the Windows installation.")
    elif sys.platform.startswith("linux"):
        progress("Detected Linux. Preparing the Linux installation.")
    else:
        raise ConfigError("Managed installation currently supports Windows and Linux. macOS support is coming soon.")
    requested_executable = options.get("windows_executable") is True
    windows_executable = requested_executable and os.name == "nt" and options.get("desktop") is True
    options = {**options, "windows_executable": windows_executable}
    if requested_executable and os.name != "nt":
        progress("Windows-only executable listener skipped on this operating system. Continuing with the native installation workflow.")
    config = replace(config, voice_wake_word=bool(options.get("voice") and options.get("wake", config.voice_wake_word)),
                     desktop_close_owned_apps=False, desktop_control=bool(options.get("automation") and config.desktop_control),
                     start_with_system=bool(options.get("desktop") and options.get("startup")))
    root = _safe_root(location)
    data = _safe_root(config.data_dir)
    if root == source.resolve() or data == source.resolve():
        raise ConfigError("Choose an installation location separate from the source project")
    if data == root or root.is_relative_to(data) or data.is_relative_to(root):
        raise ConfigError("Choose separate installation and data directories")
    if config.llm_provider == "ollama" and options.get("pull_models") and ollama_executable() is None:
        raise ConfigError("Install Ollama using the official installer link, start it, then retry Forge setup.")
    root.mkdir(parents=True, exist_ok=True)
    if (root / MANIFEST).exists():
        with FileLock(root / ".forge-session-gate.lock", timeout=1):
            manifest = _manifest(root)
            _stop_managed_launcher(root, progress)
            _check_sessions(root)
            manifest["status"] = "installing"
            write_json(root / MANIFEST, manifest)
    else:
        receipt_path = root / REMOVED
        receipt = read_json(receipt_path) if receipt_path.is_file() and not receipt_path.is_symlink() else None
        previously_removed = isinstance(receipt, dict) and receipt.get("version") == 1 and receipt.get("root") == str(root)
        if any(root.iterdir()) and not previously_removed:
            raise ConfigError("Installation directory must be empty or an existing managed Forge installation")
        if previously_removed and any((root / name).exists() or (root / name).is_symlink() for name in (".venv", ".env", "forge.egg-info", WINDOWS_RUNTIME_DIR)):
            raise ConfigError("The previous installation has unmanaged files remaining. Choose another directory.")
        manifest = {"version": 1, "id": uuid4().hex, "root": str(root), "files": [], "status": "installing"}
        if previously_removed:
            manifest["data_locations"] = data_locations(receipt)
    manifest.update({"status": "installing", "data_dir": str(data), "owned_venv": True, "owned_metadata": True})
    write_json(root / MANIFEST, manifest)
    (root / REMOVED).unlink(missing_ok=True)
    progress("Copying Forge application files")
    _copy_source(source, root, manifest)
    _ensure_venv(root, progress, cancel, source)
    python = _python(root)
    extras = [name for name in ("voice", "desktop", "automation", "piper") if options.get(name)]
    if windows_executable:
        extras.append("windows-executable")
    if config.voice_wake_word and config.voice_wake_phrase.casefold() == "hey jarvis":
        extras.append("wake")
    if "voice" in extras and (config.conversation_language in {"ne", "auto"} or config.voice_tts_engine == "piper") and "piper" not in extras:
        extras.append("piper")
    if "voice" in extras and config.conversation_language in {"ne", "auto"} and config.voice_nepali_recognizer != "whisper":
        extras.append("nepali")
    package = str(root) + ("[" + ",".join(extras) + "]" if extras else "")
    progress("Installing selected Python dependencies")
    _run([str(python), "-m", "pip", "install", "-e", package], root, progress, cancel)
    if options.get("desktop"):
        _prepare_x11_library(root, source, progress, cancel)
    attach_data(root, manifest, data)
    save_configuration(root, config)
    initialize_data(config)
    if ".env" not in manifest["files"]:
        manifest["files"].append(".env")
    write_json(root / MANIFEST, manifest)
    if options.get("voice"):
        _reuse_cached_voice_models(root, source, options, progress, cancel)
    flags = []
    if options.get("pull_models"):
        flags.append("--pull")
    for key, flag in (("voice", "--voice-models"), ("piper", "--piper-models")):
        if options.get(key) and options.get("download_voice"):
            flags.append(flag)
    if config.voice_wake_word and config.voice_wake_phrase.casefold() == "hey jarvis" and options.get("download_voice"):
        flags.append("--wake-models")
    if flags:
        progress("Preparing selected local models")
        if options.get("pull_models"):
            _start_local_ollama(config, progress, cancel)
        _run([str(python), "-m", "main", "setup", *flags], root, progress, cancel)
    if windows_executable:
        prepare_windows_runtime(root, python, extras, manifest, progress, cancel, _run)
    elif os.name == "nt" and manifest.get("owned_windows_runtime") is True:
        remove_windows_runtime(root, manifest)
    background = bool(options.get("desktop"))
    manifest["desktop_background"] = background
    manifest["features"] = {name: options.get(name) is True for name in INSTALL_CHOICES}
    write_json(root / MANIFEST, manifest)
    for startup, desired in ((False, bool(options.get("shortcut")) and background), (True, bool(options.get("startup")) and background)):
        _sync_shortcut(root, manifest, startup=startup, desired=desired, background=background)
    manifest["status"] = "installed"
    write_json(root / MANIFEST, manifest)
    progress("Forge is installed. Checking runtime readiness.")
    try:
        doctor = ["--" + name for name in ("voice", "desktop", "wake", "piper", "automation") if options.get(name)]
        _run([str(python), "-m", "main", "doctor", "--no-color", *doctor], root, progress, cancel)
        manifest["doctor_ok"] = True
    except ConfigError:
        if cancel.is_set():
            raise
        manifest["doctor_ok"] = False
        progress("Forge was installed. Complete any model or Ollama prerequisites reported by doctor.")
    write_json(root / MANIFEST, manifest)
    if manifest.get("doctor_ok") and options.get("startup") and background:
        try:
            _start_background(root)
            progress("Forge is ready in the background. Open Forge from the application menu for controls, or say your wake phrase.")
        except OSError as exc:
            progress(f"Forge is installed. Start it from the application menu: {exc}")
    return manifest


def _shortcut_location(startup: bool, background: bool = True) -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft/Windows/Start Menu/Programs"
        name = "Forge.lnk" if background else "Forge.cmd"
        return base / "Startup" / name if startup else base / name
    base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "autostart" if startup else (
        Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share"))) / "applications"
    )
    return base / "forge-assistant.desktop"


def _shortcut_paths(startup: bool) -> set[Path]:
    paths = {_shortcut_location(startup, True), _shortcut_location(startup, False)}
    if os.name == "nt":
        # Existing releases used a VBScript launcher. Only remove an unchanged,
        # recorded shortcut when migrating an installation.
        paths.add(_shortcut_location(startup, True).with_suffix(".vbs"))
    return paths


def _shortcut_identity(path: Path) -> str:
    if path.suffix.casefold() == ".lnk":
        return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    return path.read_text(encoding="utf-8")


def _owned_shortcut(path: Path, expected: object) -> bool:
    if not isinstance(expected, str) or path.is_symlink() or not path.is_file():
        return False
    try:
        return _shortcut_identity(path) == expected
    except (OSError, UnicodeError):
        return False


def _create_windows_link(path: Path, root: Path, startup: bool, executable: bool = False) -> str:
    """Create a native Windows shell link without requiring the VBScript engine."""
    powershell = shutil.which("powershell.exe")
    if not powershell:
        raise ConfigError("Windows PowerShell is needed to create the Forge application and sign-in shortcuts.")
    if executable:
        target = runtime_executable(root)
        arguments = subprocess.list2cmdline(["--startup"] if startup else [])
    else:
        target = _python(root).with_name("pythonw.exe")
        arguments = subprocess.list2cmdline([str(root / "forge_launch.py"), *(["--startup"] if startup else [])])
    if not target.is_file() or target.is_symlink():
        raise ConfigError("The selected Windows listener executable is missing. Repair the Forge installation.")
    path.parent.mkdir(parents=True, exist_ok=True)

    def literal(value: str | Path) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    with tempfile.TemporaryDirectory(prefix="forge-shortcut-", dir=path.parent) as temporary:
        link = Path(temporary) / "Forge.lnk"
        script = (
            "$ErrorActionPreference = 'Stop'\n"
            "$shell = New-Object -ComObject WScript.Shell\n"
            f"$link = $shell.CreateShortcut({literal(link)})\n"
            f"$link.TargetPath = {literal(target)}\n"
            f"$link.Arguments = {literal(arguments)}\n"
            f"$link.WorkingDirectory = {literal(root)}\n"
            "$link.Description = 'Forge local personal assistant'\n"
            "$link.Save()\n"
        )
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        try:
            result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
                                    creationflags=subprocess.CREATE_NO_WINDOW, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ConfigError(f"Could not create the Forge Windows shortcut: {exc}") from exc
        if result.returncode or not link.is_file() or link.stat().st_size == 0:
            raise ConfigError("Windows could not create the Forge shell shortcut. Check PowerShell and Windows Script Host availability.")
        identity = _shortcut_identity(link)
        os.replace(link, path)
    return identity


def _create_shortcut(root: Path, manifest: JsonObject, *, startup: bool = False, background: bool = True) -> None:
    path = _shortcut_location(startup, background)
    previous = manifest.get("shortcuts", {})
    if not isinstance(previous, dict):
        previous = {}
    if path.is_symlink() or (path.exists() and str(path) not in previous):
        raise ConfigError("A shortcut with this name already exists; select a different installation or omit shortcuts")
    if path.exists() and not _owned_shortcut(path, previous.get(str(path))):
        raise ConfigError("The existing Forge shortcut has been modified; restore or remove it before changing startup.")

    if os.name == "nt" and background:
        features = manifest.get("features", {})
        executable = isinstance(features, dict) and features.get("windows_executable") is True
        content = _create_windows_link(path, root, startup, executable)
    else:
        target = root / "forge_launch.py"
        python = _python(root)
        if os.name == "nt":
            content = f'@echo off\n"{python}" "{target}"\n'
        else:
            def desktop_quote(value: Path) -> str:
                return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'
            terminal = "false" if background else "true"
            argument = " --startup" if startup else ""
            content = f"[Desktop Entry]\nType=Application\nName=Forge\nExec={desktop_quote(python)} {desktop_quote(target)}{argument}\nTerminal={terminal}\nCategories=Utility;\n"
        _atomic_text(path, content)
    manifest["shortcuts"] = {**previous, str(path): content}
    write_json(root / MANIFEST, manifest)


def _sync_shortcut(root: Path, manifest: JsonObject, *, startup: bool, desired: bool, background: bool) -> None:
    previous = manifest.get("shortcuts", {})
    if not isinstance(previous, dict):
        previous = {}
    chosen = _shortcut_location(startup, background)
    manifest["shortcuts"] = previous
    # Create the replacement first, so a failed migration keeps the working
    # legacy launcher available. Refuse to duplicate a user-modified legacy link.
    if desired:
        for old in _shortcut_paths(startup) - {chosen}:
            if (old.exists() or old.is_symlink()) and str(old) in previous and not _owned_shortcut(old, previous[str(old)]):
                raise ConfigError("A previous Forge shortcut was modified. Review or remove it before creating the replacement.")
        _create_shortcut(root, manifest, startup=startup, background=background)
    previous = dict(manifest["shortcuts"])
    for path in _shortcut_paths(startup):
        if desired and path == chosen:
            continue
        if _owned_shortcut(path, previous.get(str(path))):
            path.unlink()
            previous.pop(str(path), None)
    manifest["shortcuts"] = previous
    write_json(root / MANIFEST, manifest)


def _start_background(root: Path) -> None:
    if _launcher_active(root):
        return
    python = _python(root)
    command = [str(python), str(root / "forge_launch.py"), "--silent"]
    if os.name == "nt":
        manifest = _manifest(root)
        features = manifest.get("features", {})
        if isinstance(features, dict) and features.get("windows_executable") is True:
            exe = runtime_executable(root)
            if not exe.is_file() or exe.is_symlink():
                raise OSError("The Windows Forge.exe listener is missing. Repair the installation.")
            command = [str(exe), "--silent"]
        else:
            command[0] = str(python.with_name("pythonw.exe"))
    process = subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=os.name != "nt", creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    deadline = time.monotonic() + 15
    while not (root / ".forge-ready").is_file() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(.1)
    if process.poll() is not None or not (root / ".forge-ready").is_file():
        raise OSError("The background launcher did not start. Open Forge from the application menu after checking its prerequisites.")


def backup_data(data: Path, destination: Path) -> None:
    destination = destination.expanduser().resolve()
    if destination.is_relative_to(data) or destination.exists():
        raise ConfigError("Choose a new backup archive outside the data directory")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in _DATA_ENTRIES:
            item = data / name
            paths = [item] if item.is_file() else item.rglob("*") if item.is_dir() else []
            for path in paths:
                if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(data):
                    archive.write(path, path.relative_to(data))


def _launcher_active(root: Path) -> bool:
    try:
        with FileLock(root / ".forge-running.lock", timeout=0):
            (root / ".forge-running").unlink(missing_ok=True)
            (root / ".forge-ready").unlink(missing_ok=True)
            return False
    except LockTimeoutError:
        return True


def _stop_managed_launcher(root: Path, progress: Progress) -> None:
    if _launcher_active(root):
        progress("Requesting Forge to stop")
        _atomic_text(root / ".forge-stop", "stop\n")
        deadline = time.monotonic() + 18
        while _launcher_active(root) and time.monotonic() < deadline:
            time.sleep(0.1)
        if _launcher_active(root):
            raise ConfigError("Forge is still running. Quit Forge from its control panel, close Settings, then retry.")


def _check_sessions(root: Path) -> None:
    directory = root / ".forge-sessions"
    if directory.is_symlink():
        raise ConfigError("The Forge session directory is a link")
    if not directory.is_dir():
        return
    for path in directory.glob("*.lock"):
        if path.is_symlink():
            raise ConfigError("The Forge session marker is a link")
        try:
            with FileLock(path, timeout=0):
                pass
        except LockTimeoutError as exc:
            raise ConfigError("Close open Forge commands, voice sessions and settings windows, then retry") from exc
        path.unlink(missing_ok=True)


def uninstall_forge(location: str, *, delete_data: bool, confirmation: str = "",
                    backup: str = "", progress: Progress) -> JsonObject:
    root = _safe_root(location)
    _manifest(root)
    with FileLock(root / ".forge-session-gate.lock", timeout=1):
        result = _uninstall_managed(root, delete_data=delete_data, confirmation=confirmation, backup=backup, progress=progress)
    return result


def _uninstall_managed(root: Path, *, delete_data: bool, confirmation: str,
                       backup: str, progress: Progress) -> JsonObject:
    manifest = _manifest(root)
    if Path(sys.prefix).resolve().is_relative_to(root / ".venv") or Path(sys.executable).absolute().is_relative_to(root / ".venv"):
        raise ConfigError("Run uninstall.py using your system Python rather than the Forge environment")
    data = _safe_root(str(manifest["data_dir"]))
    locations = data_locations(manifest)
    owned_data: list[Path] = []
    if delete_data:
        if confirmation != "DELETE":
            raise ConfigError("Type DELETE to confirm removal of recorded and learned data")
        for location in locations:
            path = _safe_root(location["path"])
            marker_path = path / ".forge-data.json"
            if not path.exists():
                continue
            if marker_path.is_symlink():
                raise ConfigError("Cannot verify ownership of a linked data marker")
            marker = read_json(marker_path)
            if not isinstance(marker, dict) or marker.get("id") != location["id"] or marker.get("owner_root") not in (None, str(root)):
                raise ConfigError("Cannot verify ownership of a selected data directory")
            owned_data.append(path)
    if backup:
        if Path(backup).expanduser().resolve().is_relative_to(root):
            raise ConfigError("Choose a backup archive outside the installation directory")
        progress("Creating a data backup")
        destination = Path(backup).expanduser().resolve()
        if destination.exists() or any(destination.is_relative_to(Path(item["path"])) for item in locations):
            raise ConfigError("Choose a new backup archive outside all Forge data locations")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(destination, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            for index, location in enumerate(locations, 1):
                source = Path(location["path"])
                for name in _DATA_ENTRIES:
                    item = source / name
                    paths = [item] if item.is_file() else item.rglob("*") if item.is_dir() else []
                    for path in paths:
                        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(source):
                            archive.write(path, f"data-{index}/" + path.relative_to(source).as_posix())
    _stop_managed_launcher(root, progress)
    _check_sessions(root)
    progress("Removing managed Forge application files")
    for relative in manifest["files"]:
        path = _managed_path(root, str(relative))
        path.unlink(missing_ok=True)
    if os.name == "nt" and manifest.get("owned_windows_runtime") is True:
        remove_windows_runtime(root, manifest)
    if manifest.get("owned_venv") and (root / ".venv").exists():
        if (root / ".venv").is_symlink():
            (root / ".venv").unlink()
        else:
            shutil.rmtree(root / ".venv")
    if manifest.get("owned_metadata") and (root / "forge.egg-info").is_dir() and not (root / "forge.egg-info").is_symlink():
        shutil.rmtree(root / "forge.egg-info")
    for raw, expected in dict(manifest.get("shortcuts", {})).items():
        path = Path(raw)
        if path in _shortcut_paths(False) | _shortcut_paths(True) and _owned_shortcut(path, expected):
            path.unlink()
    if delete_data:
        progress("Removing selected recorded and learned data")
        for directory in owned_data:
            for name in _DATA_ENTRIES:
                path = directory / name
                if path.is_symlink() or path.is_file():
                    path.unlink()
                elif path.is_dir():
                    shutil.rmtree(path)
    else:
        for location in locations:
            marker_path = Path(location["path"]) / ".forge-data.json"
            if marker_path.is_file() and not marker_path.is_symlink():
                marker = read_json(marker_path)
                if isinstance(marker, dict) and marker.get("id") == location["id"] and marker.get("owner_root") in (None, str(root)):
                    write_json(marker_path, {"id": location["id"], "owner_root": None})
    write_json(root / REMOVED, {"version": 1, "root": str(root), "data_locations": [] if delete_data else locations})
    for path in (root / ".forge-stop", root / ".forge-show", root / ".forge-running.lock", root / MANIFEST):
        path.unlink(missing_ok=True)
    for parent in sorted({(root / str(relative)).parent for relative in manifest["files"]}, key=lambda path: len(path.parts), reverse=True):
        cache = parent / "__pycache__"
        if cache.is_dir() and not cache.is_symlink():
            shutil.rmtree(cache)
        if parent != root:
            try:
                parent.rmdir()
            except OSError:
                pass
    progress("Removal finished. Your project workspaces have been preserved.")
    return {"removed": True, "data_kept": not delete_data, "data_dir": str(data)}
