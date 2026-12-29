"""Synchronous, thread-safe, in-process event publication."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import logging
from threading import RLock
from time import time
from types import MappingProxyType
from typing import Any


_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Event:
    name: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time)

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))


EventHandler = Callable[[Event], None]


class EventBus:
    """Subscribers can listen to a named event or to "*" for all events."""

    def __init__(self) -> None:
        self._handlers: dict[str, dict[int, EventHandler]] = defaultdict(dict)
        self._lock = RLock()
        self._next_id = 0

    def subscribe(self, name: str, handler: EventHandler) -> Callable[[], None]:
        if not name:
            raise ValueError("Event name cannot be empty")
        with self._lock:
            self._next_id += 1
            subscription = self._next_id
            self._handlers[name][subscription] = handler

        def unsubscribe() -> None:
            with self._lock:
                handlers = self._handlers.get(name)
                if handlers is not None:
                    handlers.pop(subscription, None)
                    if not handlers:
                        self._handlers.pop(name, None)

        return unsubscribe

    def publish(self, event: Event) -> None:
        with self._lock:
            handlers = list(self._handlers.get(event.name, {}).values())
            if event.name != "*":
                handlers.extend(self._handlers.get("*", {}).values())

        for handler in handlers:
            try:
                handler(event)
            except Exception:
                _logger.exception("Event subscriber failed for %s", event.name)
