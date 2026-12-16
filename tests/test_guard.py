"""AI 代理侧 guard 的拦截行为测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from aisentinel.guard import LockedError, PausedError, check, guard, guarded
from aisentinel.state import State, write_state


def test_package_exports_agent_sdk() -> None:
    import aisentinel

    assert aisentinel.check is check
    assert aisentinel.guard is guard
    assert aisentinel.guarded is guarded
    assert aisentinel.PausedError is PausedError
    assert aisentinel.LockedError is LockedError


def test_check_passes_when_running() -> None:
    snap = check("mouse.click")
    assert snap.state == State.RUNNING


def test_check_raises_when_paused() -> None:
    write_state(State.PAUSED, "test")
    with pytest.raises(PausedError, match="mouse.click"):
        check("mouse.click")


def test_check_raises_when_locked() -> None:
    write_state(State.LOCKED, "test")
    with pytest.raises(LockedError, match="unlock"):
        check("shell.exec")


def test_decorator_blocks_before_call() -> None:
    calls: list[str] = []

    @guard("file.delete")
    def delete(path: str) -> None:
        calls.append(path)

    delete("a.txt")
    assert calls == ["a.txt"]

    write_state(State.PAUSED)
    with pytest.raises(PausedError):
        delete("b.txt")
    assert calls == ["a.txt"]  # 被拦下的动作没有执行


def test_context_manager_blocks() -> None:
    write_state(State.PAUSED)
    with pytest.raises(PausedError), guarded("file.write"):
        pass  # pragma: no cover


def test_blocked_actions_are_logged(isolated_home: Path) -> None:
    write_state(State.PAUSED)
    with pytest.raises(PausedError):
        check("shell.exec")
    log = (isolated_home / "logs").glob("events-*.jsonl")
    records = [line for p in log for line in p.read_text(encoding="utf-8").splitlines()]
    assert any("action_blocked" in line and "shell.exec" in line for line in records)


def test_audit_logs_allowed_action(isolated_home: Path) -> None:
    check("mouse.click", audit=True)
    log = (isolated_home / "logs").glob("events-*.jsonl")
    records = [line for p in log for line in p.read_text(encoding="utf-8").splitlines()]
    assert any("action_allowed" in line for line in records)
