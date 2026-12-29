"""Path checks shared by filesystem and command tools."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path, PureWindowsPath

from forge.errors import PolicyViolationError


def is_system_path(path: Path) -> bool:
    """Identify OS directories where Forge must never write."""
    if path == Path(path.anchor):
        return True
    if os.name == "nt":
        system_drive = Path(os.environ.get("SystemDrive", "C:") + "\\")
        protected = [
            Path(os.environ.get("SystemRoot", str(system_drive / "Windows"))),
            Path(os.environ.get("ProgramFiles", str(system_drive / "Program Files"))),
            Path(os.environ.get("ProgramFiles(x86)", str(system_drive / "Program Files (x86)"))),
            Path(os.environ.get("ProgramData", str(system_drive / "ProgramData"))),
        ]
        if path.anchor:
            protected.extend(
                Path(path.anchor) / name
                for name in ("Windows", "Program Files", "Program Files (x86)", "ProgramData")
            )
    else:
        protected = [
            Path(folder)
            for folder in (
                "/bin", "/sbin", "/usr", "/etc", "/boot", "/lib", "/lib64",
                "/proc", "/sys", "/dev", "/run", "/var/lib", "/var/log",
                "/var/spool", "/var/cache",
            )
        ]
    return any(path.is_relative_to(folder) for folder in protected)


def _parse_path(value: str | Path) -> Path:
    raw = os.fspath(value)
    if not raw.strip() or "\x00" in raw:
        raise PolicyViolationError("Path must be non-empty and contain no NUL characters")

    windows = PureWindowsPath(raw)
    if os.name != "nt":
        if windows.drive or raw.startswith("\\"):
            raise PolicyViolationError(f"Windows absolute path is invalid on this host: {raw}")
        raw = raw.replace("\\", "/")
    elif (windows.drive or windows.root) and not windows.is_absolute():
        raise PolicyViolationError(f"Drive-relative or rooted path is ambiguous: {raw}")

    path = Path(raw)
    if ".." in path.parts:
        raise PolicyViolationError(f"Parent traversal is forbidden: {value}")
    if os.name == "nt":
        for part in path.parts:
            if part == path.anchor:
                continue
            if ":" in part or PureWindowsPath(part).is_reserved():
                raise PolicyViolationError(f"Reserved Windows path component: {part}")
            if part.endswith((" ", ".")):
                raise PolicyViolationError(f"Ambiguous Windows path component: {part}")
    return path


@dataclass(frozen=True, slots=True)
class WorkspaceJail:
    root: Path
    protected: tuple[Path, ...] = ()

    def __post_init__(self) -> None:
        try:
            root = self.root.resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as exc:
            raise PolicyViolationError(f"Cannot resolve workspace {self.root}: {exc}") from exc
        if not root.is_dir():
            raise PolicyViolationError(f"Workspace is not a directory: {root}")
        if root == Path(root.anchor):
            raise PolicyViolationError("A filesystem root cannot be used as a workspace")
        object.__setattr__(self, "root", root)
        try:
            protected = tuple(path.resolve(strict=False) for path in self.protected)
        except (OSError, RuntimeError, ValueError) as exc:
            raise PolicyViolationError(f"Cannot resolve Forge state paths: {exc}") from exc
        object.__setattr__(self, "protected", protected)

    def resolve(
        self,
        value: str | Path,
        *,
        for_write: bool = False,
        allow_root: bool = True,
        entry: bool = False,
    ) -> Path:
        """Resolve a path, rejecting even intermediate symlinks outside the workspace.

        Entry mode preserves the final link itself for deletion.
        """
        path = _parse_path(value)
        candidate = path if path.is_absolute() else self.root / path
        if not candidate.is_relative_to(self.root):
            raise PolicyViolationError(f"Path is outside the workspace: {value}")

        relative = candidate.relative_to(self.root)
        resolved = self.root
        try:
            for part in relative.parts:
                resolved = (resolved / part).resolve(strict=False)
                if not resolved.is_relative_to(self.root):
                    raise PolicyViolationError(f"Path escapes the workspace through a link: {value}")
            if not allow_root and resolved == self.root:
                raise PolicyViolationError("This action cannot target the workspace root")
            if any(resolved.is_relative_to(path) for path in self.protected):
                raise PolicyViolationError(f"Direct tool access to Forge runtime state is forbidden: {resolved}")
            if entry and for_write and any(path.is_relative_to(resolved) for path in self.protected):
                raise PolicyViolationError(f"Deleting this path would include Forge runtime state: {resolved}")
            if for_write and is_system_path(resolved):
                raise PolicyViolationError(f"Writes to system directories are forbidden: {resolved}")
            if entry and relative.parts:
                # The parent was checked above. Preserve only the final directory entry.
                return candidate.parent.resolve(strict=False) / candidate.name
            return resolved
        except (OSError, RuntimeError, ValueError) as exc:
            raise PolicyViolationError(f"Cannot safely resolve {value}: {exc}") from exc
