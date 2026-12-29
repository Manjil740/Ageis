"""Cross-platform locked, atomic JSON stores."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
import errno
import json
import os
from pathlib import Path
import tempfile
import time
from types import TracebackType
from typing import BinaryIO, NoReturn, TypeAlias, Union

from forge.errors import (
    CorruptDataError,
    LockTimeoutError,
    MigrationError,
    StorageError,
)

if os.name == "nt":
    import msvcrt
else:
    import fcntl


JsonValue: TypeAlias = Union[
    None, bool, int, float, str, list["JsonValue"], dict[str, "JsonValue"]
]
JsonObject: TypeAlias = dict[str, JsonValue]
Migration: TypeAlias = Callable[[JsonObject], JsonObject]

DEFAULT_LOCK_TIMEOUT = 10.0


class FileLock(AbstractContextManager["FileLock"]):
    """An OS-backed exclusive lock released when its holder exits or dies.

    The lock file stays on disk so all processes always lock the same file.
    """

    def __init__(self, path: Path, timeout: float = DEFAULT_LOCK_TIMEOUT) -> None:
        if timeout < 0:
            raise ValueError("Lock timeout cannot be negative")
        self.path = path
        self.timeout = timeout
        self._handle: BinaryIO | None = None

    def __enter__(self) -> FileLock:
        if self._handle is not None:
            raise StorageError(f"Lock is already held: {self.path}")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = self.path.open("a+b")
        except OSError as exc:
            raise StorageError(f"Cannot open lock {self.path}: {exc}") from exc

        try:
            if os.name == "nt":
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()

            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    if os.name == "nt":
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise LockTimeoutError(
                            f"Timed out waiting for lock {self.path}"
                        ) from exc
                    time.sleep(min(0.05, remaining))
        except BaseException as exc:
            handle.close()
            if isinstance(exc, OSError):
                raise StorageError(f"Cannot acquire lock {self.path}: {exc}") from exc
            raise

        self._handle = handle
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        handle = self._handle
        self._handle = None
        if handle is not None:
            # Closing a file descriptor releases the OS-backed lock.
            handle.close()


def _lock_for(path: Path, timeout: float) -> FileLock:
    return FileLock(path.with_name(f"{path.name}.lock"), timeout)


def _reject_constant(value: str) -> NoReturn:
    raise ValueError(f"Invalid JSON constant: {value}")


def _read_unlocked(path: Path) -> JsonValue:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle, parse_constant=_reject_constant)
    except (UnicodeError, ValueError) as exc:
        raise CorruptDataError(f"Invalid JSON in {path}: {exc}") from exc
    except OSError as exc:
        raise StorageError(f"Cannot read {path}: {exc}") from exc


def _write_unlocked(path: Path, value: JsonValue) -> None:
    temporary: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(temporary, path)
        temporary = None
    except (OSError, ValueError, TypeError) as exc:
        raise StorageError(f"Cannot write {path}: {exc}") from exc
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def read_json(path: Path, *, timeout: float = DEFAULT_LOCK_TIMEOUT) -> JsonValue:
    with _lock_for(path, timeout):
        return _read_unlocked(path)


def write_json(
    path: Path, value: JsonValue, *, timeout: float = DEFAULT_LOCK_TIMEOUT
) -> None:
    with _lock_for(path, timeout):
        _write_unlocked(path, value)


def create_json(
    path: Path, value: JsonValue, *, timeout: float = DEFAULT_LOCK_TIMEOUT
) -> None:
    """Create a JSON store exclusively, without replacing an existing file."""
    with _lock_for(path, timeout):
        if path.exists() or path.is_symlink():
            raise StorageError(f"JSON store already exists: {path}")
        _write_unlocked(path, value)


def ensure_json(
    path: Path, default: JsonValue, *, timeout: float = DEFAULT_LOCK_TIMEOUT
) -> JsonValue:
    """Create a missing store without overwriting a concurrent writer."""
    with _lock_for(path, timeout):
        if path.exists():
            return _read_unlocked(path)
        _write_unlocked(path, default)
        return default


def update_json(
    path: Path,
    transform: Callable[[JsonValue], JsonValue],
    *,
    timeout: float = DEFAULT_LOCK_TIMEOUT,
) -> JsonValue:
    """Apply a read-modify-write transaction under a single lock."""
    with _lock_for(path, timeout):
        updated = transform(_read_unlocked(path))
        _write_unlocked(path, updated)
        return updated


def migrate_json(
    path: Path,
    target_version: int,
    migrations: Mapping[int, Migration],
    *,
    version_key: str = "version",
    timeout: float = DEFAULT_LOCK_TIMEOUT,
) -> JsonObject:
    """Apply consecutive upgrades atomically, keyed by the source version."""
    if type(target_version) is not int or target_version < 1:
        raise ValueError("Target version must be a positive integer")

    with _lock_for(path, timeout):
        value = _read_unlocked(path)
        if not isinstance(value, dict):
            raise MigrationError(f"Versioned store {path} must contain an object")
        current = value.get(version_key, 1)
        if type(current) is not int or current < 1:
            raise MigrationError(f"Invalid schema version in {path}: {current!r}")
        if current > target_version:
            raise MigrationError(
                f"{path} uses schema {current}; this Forge supports {target_version}"
            )

        original_version = current
        while current < target_version:
            migration = migrations.get(current)
            if migration is None:
                raise MigrationError(f"No migration for {path} from schema {current}")
            try:
                migrated = migration(value)
            except Exception as exc:
                raise MigrationError(
                    f"Migration of {path} from schema {current} failed: {exc}"
                ) from exc
            if not isinstance(migrated, dict):
                raise MigrationError(f"Migration from schema {current} must return an object")
            current += 1
            value = migrated
            value[version_key] = current

        if current != original_version:
            _write_unlocked(path, value)
        return value
