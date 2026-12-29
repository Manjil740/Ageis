from __future__ import annotations

import multiprocessing
from multiprocessing.connection import Connection
from pathlib import Path

import pytest

from forge.errors import CorruptDataError, LockTimeoutError, MigrationError, StorageError
from forge.storage import (
    FileLock,
    JsonObject,
    JsonValue,
    ensure_json,
    migrate_json,
    read_json,
    update_json,
    write_json,
)


def _increment(value: JsonValue) -> JsonValue:
    assert type(value) is int
    return value + 1


def _increment_worker(path: Path, count: int) -> None:
    for _ in range(count):
        update_json(path, _increment)


def _hold_lock(path: Path, ready: Connection) -> None:
    try:
        with FileLock(path):
            ready.send(True)
            ready.recv()
    finally:
        ready.close()


def test_json_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "test.json"
    payload = {"message": "नमस्ते", "numbers": [1, 2.5], "nested": {"ok": True}}
    write_json(path, payload)
    assert read_json(path) == payload
    assert "नमस्ते" in path.read_text(encoding="utf-8")
    assert path.read_text(encoding="utf-8").endswith("\n")


def test_ensure_json_only_creates_missing_store(tmp_path: Path) -> None:
    path = tmp_path / "test.json"
    assert ensure_json(path, {"count": 0}) == {"count": 0}
    write_json(path, {"count": 1})
    assert ensure_json(path, {"count": 9}) == {"count": 1}


def test_failed_replace_keeps_old_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "test.json"
    write_json(path, {"count": 1})

    def fail_replace(source: Path, destination: Path) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr("forge.storage.os.replace", fail_replace)
    with pytest.raises(StorageError, match="simulated replace failure"):
        write_json(path, {"count": 2})
    assert read_json(path) == {"count": 1}
    assert not list(tmp_path.glob("*.tmp"))


def test_invalid_serialization_keeps_old_data(tmp_path: Path) -> None:
    path = tmp_path / "test.json"
    write_json(path, 1)
    with pytest.raises(StorageError):
        write_json(path, float("nan"))
    assert read_json(path) == 1


@pytest.mark.parametrize("text", ["{invalid", "NaN", "Infinity"])
def test_corrupt_json(tmp_path: Path, text: str) -> None:
    path = tmp_path / "test.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(CorruptDataError, match="Invalid JSON"):
        read_json(path)
    with pytest.raises(CorruptDataError):
        ensure_json(path, {})
    assert path.read_text(encoding="utf-8") == text


def test_update_exception_keeps_old_data(tmp_path: Path) -> None:
    path = tmp_path / "test.json"
    write_json(path, 1)

    def fail(value: JsonValue) -> JsonValue:
        raise RuntimeError("transform failed")

    with pytest.raises(RuntimeError):
        update_json(path, fail)
    assert read_json(path) == 1


def test_concurrent_process_updates_do_not_lose_data(tmp_path: Path) -> None:
    path = tmp_path / "counter.json"
    write_json(path, 0)
    context = multiprocessing.get_context("spawn")
    processes = [
        context.Process(target=_increment_worker, args=(path, 15)) for _ in range(3)
    ]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=15)
            assert process.exitcode == 0
        assert read_json(path) == 45
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)


def test_lock_timeout_and_release_after_process_death(tmp_path: Path) -> None:
    path = tmp_path / "test.json.lock"
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_hold_lock, args=(path, child))
    process.start()
    child.close()
    try:
        assert parent.poll(5)
        assert parent.recv() is True
        with pytest.raises(LockTimeoutError):
            with FileLock(path, timeout=0.1):
                pytest.fail("A second process acquired an exclusive lock")

        process.terminate()
        process.join(timeout=5)
        assert not process.is_alive()
        with FileLock(path, timeout=1):
            assert path.exists()
    finally:
        parent.close()
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)


def test_migrate_consecutive_versions(tmp_path: Path) -> None:
    path = tmp_path / "test.json"
    write_json(path, {"version": 1, "old": 5})

    def from_one(value: JsonObject) -> JsonObject:
        value["count"] = value.pop("old")
        return value

    def from_two(value: JsonObject) -> JsonObject:
        value["verified"] = True
        return value

    result = migrate_json(path, 3, {1: from_one, 2: from_two})
    assert result == {"version": 3, "count": 5, "verified": True}
    assert read_json(path) == result
    assert migrate_json(path, 3, {}) == result


def test_failed_migration_is_atomic(tmp_path: Path) -> None:
    path = tmp_path / "test.json"
    original = {"version": 1, "count": 2}
    write_json(path, original)

    def from_one(value: JsonObject) -> JsonObject:
        value["count"] = 3
        return value

    with pytest.raises(MigrationError, match="No migration"):
        migrate_json(path, 3, {1: from_one})
    assert read_json(path) == original


def test_reject_future_schema(tmp_path: Path) -> None:
    path = tmp_path / "test.json"
    write_json(path, {"version": 4})
    with pytest.raises(MigrationError, match="supports 2"):
        migrate_json(path, 2, {})
