"""状态迁移编排测试：Controller 是所有用户操作修改状态的唯一入口。"""

from __future__ import annotations

import pytest

from aisentinel.controller import Controller, LockedStateError
from aisentinel.events import tail
from aisentinel.state import State, read_state

Notifications = list[tuple[str, str, str | None]]


def test_pause_resume_roundtrip(sent_notifications: Notifications) -> None:
    controller = Controller()
    result = controller.pause("cli", "because")
    assert result.changed
    assert result.snapshot.state == State.PAUSED
    assert read_state().reason == "because"
    assert sent_notifications[-1][0] == "AISentinel：AI 已暂停"

    result = controller.resume("cli")
    assert result.changed
    assert read_state().state == State.RUNNING
    assert sent_notifications[-1][0] == "AISentinel：AI 已恢复"


def test_pause_is_idempotent(sent_notifications: Notifications) -> None:
    controller = Controller()
    assert controller.pause().changed
    seq = read_state().seq
    sent_notifications.clear()

    assert not controller.pause().changed
    assert read_state().seq == seq
    assert sent_notifications == []  # 没有状态变化就不重复通知

    paused_events = [r for r in tail(20) if r["event"] == "paused"]
    assert len(paused_events) == 1  # 也不重复记事件


def test_notify_flag_disables_notification(sent_notifications: Notifications) -> None:
    assert Controller().pause(notify=False).changed
    assert sent_notifications == []


def test_lock_unlock_roundtrip() -> None:
    controller = Controller()
    assert controller.lock("cli").changed
    assert read_state().state == State.LOCKED

    result = controller.unlock("cli")
    assert result.changed
    assert read_state().state == State.RUNNING
    assert read_state().reason == "cli_unlock"


def test_unlock_when_not_locked_is_noop() -> None:
    assert not Controller().unlock().changed
    assert read_state().state == State.RUNNING


@pytest.mark.parametrize("method", ["pause", "resume"])
def test_locked_rejects_pause_and_resume(method: str) -> None:
    controller = Controller()
    controller.lock()
    with pytest.raises(LockedStateError):
        getattr(controller, method)()
    assert read_state().state == State.LOCKED


def test_toggle_cycle() -> None:
    controller = Controller()
    assert controller.toggle("hotkey").snapshot.state == State.PAUSED
    assert controller.toggle("hotkey").snapshot.state == State.RUNNING


def test_toggle_when_locked_only_notifies(sent_notifications: Notifications) -> None:
    controller = Controller()
    controller.lock("hotkey_double")
    sent_notifications.clear()

    result = controller.toggle("hotkey")
    assert not result.changed
    assert read_state().state == State.LOCKED
    assert sent_notifications[-1][0] == "AISentinel：处于锁定状态"


def test_transitions_are_logged_in_order() -> None:
    controller = Controller()
    controller.pause("cli", "reason1")
    controller.resume("hotkey")
    controller.lock("hotkey_double")
    controller.unlock("cli")

    events = [(r["event"], r.get("source")) for r in tail(20)]
    assert events == [
        ("paused", "cli"),
        ("resumed", "hotkey"),
        ("locked", "hotkey_double"),
        ("unlocked", "cli"),
    ]


def test_sound_is_forwarded_to_notification(sent_notifications: Notifications) -> None:
    Controller(sound="Glass").pause()
    assert sent_notifications[-1][2] == "Glass"
