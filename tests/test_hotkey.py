"""热键单击/双击判定测试（用假 pynput 注入，无需真实键盘权限）。"""

from __future__ import annotations

import sys
import threading
import time
import types
from collections.abc import Callable
from typing import ClassVar

import pytest

from aisentinel.backends.hotkey import HotkeyListener


class _FakeHotKey:
    """只保留 HotkeyListener 需要的接口。

    仅当收到经 canonical 归一化后的 ``"CANON"`` 时才激活，用于验证
    run() 确实把事件先交给 listener.canonical() 再喂给 HotKey。
    """

    @staticmethod
    def parse(combo: str) -> str:
        return combo

    def __init__(self, parsed: str, on_activate: Callable[[], None]) -> None:
        self.parsed = parsed
        self.on_activate = on_activate

    def press(self, key: object) -> None:
        if key == "CANON":
            self.on_activate()

    def release(self, key: object) -> None:
        pass


class _FakeListener:
    """假的 Listener，不真正监听键盘。"""

    instance: ClassVar[_FakeListener | None] = None

    def __init__(self, **kwargs: object) -> None:
        self.on_press = kwargs.get("on_press")
        self.on_release = kwargs.get("on_release")
        _FakeListener.instance = self

    def canonical(self, key: object) -> object:
        """模拟 pynput 的归一化：把原始事件映射为规范键。"""
        return "CANON" if key == "RAW" else key

    def __enter__(self) -> _FakeListener:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def stop(self) -> None:
        pass


@pytest.fixture(autouse=True)
def fake_pynput(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 pynput 替换成内存假实现。"""
    _FakeListener.instance = None
    keyboard = types.ModuleType("pynput.keyboard")
    keyboard.HotKey = _FakeHotKey  # type: ignore[attr-defined]
    keyboard.Listener = _FakeListener  # type: ignore[attr-defined]
    pynput = types.ModuleType("pynput")
    pynput.keyboard = keyboard  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pynput", pynput)
    monkeypatch.setitem(sys.modules, "pynput.keyboard", keyboard)


def _wait_for(count: Callable[[], int], expected: int, timeout: float = 2.0) -> None:
    """回调在后台线程执行，轮询等待计数达标。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if count() >= expected:
            return
        time.sleep(0.01)
    raise AssertionError(f"expected {expected} callbacks, got {count()}")


def test_single_tap() -> None:
    hits: list[str] = []
    listener = HotkeyListener(
        "<ctrl>+<shift>+p", lambda: hits.append("single"), None, 0.05
    )
    listener._fire()
    _wait_for(lambda: len(hits), 1)
    assert hits == ["single"]


def test_double_tap_triggers_lock() -> None:
    hits: list[str] = []
    # 时间窗放宽到 0.2s：两次 _fire 紧挨着调用，避免慢 CI 上线程序调度
    # 延迟超过旧窗口（0.05s）导致误判成两次单击。
    listener = HotkeyListener(
        "<ctrl>+<shift>+p",
        lambda: hits.append("single"),
        lambda: hits.append("double"),
        0.2,
    )
    listener._fire()
    listener._fire()
    _wait_for(lambda: len(hits), 1)
    time.sleep(0.3)  # 确保单击定时器已被取消
    assert hits == ["double"]


def test_double_tap_without_lock_callback_falls_back_to_single() -> None:
    """回归测试：关闭双击锁定时，连按两次不能吞掉操作。"""
    hits: list[str] = []
    listener = HotkeyListener(
        "<ctrl>+<shift>+p", lambda: hits.append("single"), None, 0.2
    )
    listener._fire()
    listener._fire()
    _wait_for(lambda: len(hits), 1)
    time.sleep(0.3)
    assert hits == ["single"]


def test_run_canonicalizes_events_before_hotkey() -> None:
    """回归测试：run() 必须经 listener.canonical() 归一化事件。

    Windows 上按住 Ctrl 时 pynput 上报的字符键是控制字符（'p' -> '\\x10'），
    不归一化热键永远匹配不上。
    """
    hits: list[str] = []
    listener = HotkeyListener(
        "<ctrl>+<shift>+p", lambda: hits.append("single"), None, 0.05
    )
    thread = threading.Thread(target=listener.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 1.0
    while _FakeListener.instance is None and time.monotonic() < deadline:
        time.sleep(0.005)
    fake = _FakeListener.instance
    assert fake is not None
    assert callable(fake.on_press)

    fake.on_press("RAW")  # type: ignore[arg-type]
    _wait_for(lambda: len(hits), 1)

    listener.stop()
    thread.join(timeout=1.0)
    assert not thread.is_alive()


def test_stop_sets_event() -> None:
    listener = HotkeyListener("<ctrl>+<shift>+p", lambda: None)
    assert not listener._stop.is_set()
    listener.stop()
    assert listener._stop.is_set()
