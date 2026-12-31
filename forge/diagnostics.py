"""Bounded local runtime diagnostics; no raw microphone audio or request bodies."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import re
from pathlib import Path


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
