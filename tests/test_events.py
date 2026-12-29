import logging

import pytest

from forge.events import Event, EventBus


def test_publish_named_and_wildcard_events() -> None:
    bus = EventBus()
    named: list[Event] = []
    every: list[Event] = []
    unsubscribe = bus.subscribe("plan.started", named.append)
    bus.subscribe("*", every.append)

    started = Event("plan.started", {"plan_id": "p1"})
    finished = Event("plan.finished", {"plan_id": "p1"})
    bus.publish(started)
    unsubscribe()
    unsubscribe()
    bus.publish(finished)

    assert named == [started]
    assert every == [started, finished]


def test_subscriber_failure_does_not_break_other_subscribers(caplog: pytest.LogCaptureFixture) -> None:
    bus = EventBus()
    events: list[Event] = []

    def fail(event: Event) -> None:
        raise ValueError("simulated failure")

    bus.subscribe("step.done", fail)
    bus.subscribe("step.done", events.append)
    event = Event("step.done")
    with caplog.at_level(logging.ERROR):
        bus.publish(event)
    assert events == [event]
    assert "Event subscriber failed" in caplog.text
