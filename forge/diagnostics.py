"""Bounded runtime diagnostics and explicitly enabled local conversation traces."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
from pathlib import Path
from typing import Any

from forge.errors import ForgeError
from forge.storage import FileLock


_CONVERSATION_MARKER = "conversation-log.enabled"
CONVERSATION_LOG = "conversation-test.jsonl"
_CONVERSATION_MAX_BYTES = 10_000_000
_CONVERSATION_BACKUPS = 5
_SECRET_WORDS = re.compile(r"\b(?:passwords?|passphrases?|passcodes?|api[\s_-]*keys?|access[\s_-]*tokens?|private[\s_-]*keys?|credentials?|secret(?:[\s_-]*key)?|bearer|verification[\s_-]*code|one[\s_-]*time[\s_-]*code|otp|pin[\s_-]*code)\b", re.I)
_SECRET_VALUE = re.compile(r"(?i)(?:\b(?:ghp_|github_pat_|sk-)[A-Za-z0-9_-]{12,}|://[^/\s@]+@|[?&](?:token|key|password|secret|code|signature)=[^&\s]+)")


def sensitive_conversation_text(text: str) -> bool:
    return bool(_SECRET_WORDS.search(text) or _SECRET_VALUE.search(text))


def conversation_logging_enabled(logs_dir: Path) -> bool:
    marker = logs_dir / _CONVERSATION_MARKER
    return not marker.is_symlink() and marker.is_file()


def set_conversation_logging(logs_dir: Path, enabled: bool) -> Path:
    """Persist the user's logging choice across Forge restarts."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    marker = logs_dir / _CONVERSATION_MARKER
    if marker.is_symlink():
        raise ForgeError("The conversation logging marker is a symbolic link.")
    if enabled:
        marker.touch(mode=0o600, exist_ok=True)
    else:
        marker.unlink(missing_ok=True)
    return logs_dir / CONVERSATION_LOG


def _conversation_value(value: Any, private: bool) -> Any:
    if isinstance(value, str):
        return "[redacted for credential privacy]" if private or sensitive_conversation_text(value) else value
    if isinstance(value, dict):
        return {str(key): _conversation_value(item, private) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_conversation_value(item, private) for item in value]
    return value if value is None or isinstance(value, (bool, int, float)) else _conversation_value(str(value), private)


def record_conversation(logs_dir: Path, event: str, turn: str | None = None, *, private: bool = False, **fields: Any) -> None:
    """Append one timestamped JSON line, only while conversation capture is enabled."""
    if not conversation_logging_enabled(logs_dir):
        return
    path = logs_dir / CONVERSATION_LOG
    lock = path.with_suffix(".lock")
    try:
        if path.is_symlink() or lock.is_symlink():
            raise ForgeError("Linked conversation log paths are not writable.")
        row = {"timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds"),
               "pid": os.getpid(), "turn": turn, "event": event,
               **{key: _conversation_value(value, private) for key, value in fields.items()}}
        encoded = (json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        with FileLock(lock, timeout=.5):
            if not conversation_logging_enabled(logs_dir):
                return
            if path.exists() and path.stat().st_size + len(encoded) > _CONVERSATION_MAX_BYTES:
                backups = [path.with_name(f"{path.name}.{index}") for index in range(1, _CONVERSATION_BACKUPS + 1)]
                if any(backup.is_symlink() for backup in backups):
                    raise ForgeError("Linked conversation log archives cannot be rotated.")
                for index in range(len(backups) - 1, 0, -1):
                    if backups[index - 1].exists():
                        os.replace(backups[index - 1], backups[index])
                os.replace(path, backups[0])
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
            with os.fdopen(os.open(path, flags, 0o600), "ab") as stream:
                stream.write(encoded)
    except (OSError, ForgeError, ValueError):
        # Debugging should never interrupt the user's assistant session.
        logging.getLogger(__name__).warning("conversation.log.write_failed event=%s", event)


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        message = re.sub(r"(?i)://[^/\s@]+@", "://[redacted]@", message)
        message = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~-]+", "Bearer [redacted]", message)
        message = re.sub(r"""(?i)(password|authorization|api[_ -]?key|token|secret|credential)(["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^,;\s]+)""",
                         r"\1\2[redacted]", message)
        message = re.sub(r"(?i)\b(?:ghp_|github_pat_|sk-)[A-Za-z0-9_-]{12,}\b", "[redacted]", message)
        return message


def start_diagnostics(logs_dir: Path) -> RotatingFileHandler:
    """Attach a bounded log.txt handler to Forge's own runtime events."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(logs_dir / "log.txt", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(_RedactingFormatter(
        "%(asctime)s %(levelname)s pid=%(process)d uptime_ms=%(relativeCreated).0f %(name)s %(message)s"))
    logger = logging.getLogger("forge")
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    return handler


def stop_diagnostics(handler: RotatingFileHandler) -> None:
    logging.getLogger("forge").removeHandler(handler)
    handler.close()


def note_launcher(root: Path, message: str) -> None:
    """Record supervisor events even when a duplicate instance exits immediately."""
    try:
        from forge.config import load_config
        handler = start_diagnostics(load_config(base_dir=root).logs_dir)
        try:
            logging.getLogger("forge.launcher").info("%s", message)
        finally:
            stop_diagnostics(handler)
    except Exception:
        # The launcher must still work if diagnostics cannot be written.
        pass
