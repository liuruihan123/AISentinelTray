"""macOS 兼容逻辑测试（不需要真机）：权限检测、LaunchAgent、滚轮、托盘主循环。"""

from __future__ import annotations

import plistlib
import sys
import threading
import types
from pathlib import Path

import pytest

from aisentinel import service, tray, ui
from aisentinel.backends import autostart, hotkey


# ---------------------------------------------------------------------------
# 辅助功能权限（macOS 全局热键的前提）
# ---------------------------------------------------------------------------
def test_accessibility_helpers_are_noop_off_macos(monkeypatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert hotkey.macos_accessibility_trusted() is None
    hotkey.ensure_hotkey_permission()  # 非 macOS 不应抛异常


def test_ensure_hotkey_permission_checks_trust(monkeypatch) -> None:
    monkeypatch.setattr(hotkey, "macos_accessibility_trusted", lambda: False)
    with pytest.raises(hotkey.HotkeyPermissionError, match="辅助功能"):
        hotkey.ensure_hotkey_permission()

    monkeypatch.setattr(hotkey, "macos_accessibility_trusted", lambda: True)
    hotkey.ensure_hotkey_permission()  # 已授权不抛

    monkeypatch.setattr(hotkey, "macos_accessibility_trusted", lambda: None)
    hotkey.ensure_hotkey_permission()  # 检测失败时不阻塞


def test_listener_refuses_to_start_without_macos_permission(
    isolated_home: Path, monkeypatch, capsys
) -> None:
    from aisentinel import cli

    def _deny() -> None:
        raise hotkey.HotkeyPermissionError("需要辅助功能权限")

    monkeypatch.setattr(cli, "ensure_hotkey_permission", _deny)
    args = types.SimpleNamespace(hotkey=None, no_double_lock=False)
    assert cli._run_listener(args) == 1
    captured = capsys.readouterr()
    assert "无法启动全局热键监听" in captured.err
    assert "辅助功能" in captured.err
    assert not service.listener_alive()


# ---------------------------------------------------------------------------
# LaunchAgent
# ---------------------------------------------------------------------------
def test_macos_launch_agent_plist(
    isolated_home: Path, tmp_path: Path, monkeypatch
) -> None:
    plist = tmp_path / "com.aisentinel.listener.plist"
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(autostart, "_plist_path", lambda: plist)
    monkeypatch.setattr(autostart.shutil, "which", lambda _name: None)

    message = autostart.install()
    assert str(plist) in message
    data = plistlib.loads(plist.read_bytes())
    assert data["Label"] == autostart.LAUNCH_AGENT_LABEL
    assert data["ProgramArguments"] == service.listener_argv()
    assert data["RunAtLoad"] is True
    assert data["LimitLoadToSessionType"] == "Aqua"
    # 不设 KeepAlive：否则 stop 会被 launchd 立刻重新拉起
    assert "KeepAlive" not in data
    assert data["StandardOutPath"].endswith("listener.log")
    assert data["StandardErrorPath"].endswith("listener.log")
    assert autostart.status() == (True, f"已启用：{plist}")

    message = autostart.uninstall()
    assert "已移除" in message
    assert not plist.exists()
    assert autostart.status() == (False, "未启用")


# ---------------------------------------------------------------------------
# 设置窗口滚轮（macOS delta 量纲与 Windows 不同）
# ---------------------------------------------------------------------------
def test_mousewheel_uses_platform_delta_and_ignores_other_windows(
    monkeypatch,
) -> None:
    class _Canvas:
        def __init__(self) -> None:
            self.calls: list[tuple[int, str]] = []

        def yview_scroll(self, steps: int, units: str) -> None:
            self.calls.append((steps, units))

    win = ui.SettingsWindow.__new__(ui.SettingsWindow)
    win.root = object()
    win.canvas = _Canvas()

    def event(delta: int, toplevel: object) -> types.SimpleNamespace:
        widget = types.SimpleNamespace(winfo_toplevel=lambda: toplevel)
        return types.SimpleNamespace(delta=delta, widget=widget)

    monkeypatch.setattr(ui.sys, "platform", "darwin")
    win._on_mousewheel(event(2, win.root))
    win._on_mousewheel(event(-1, win.root))
    assert win.canvas.calls == [(-2, "units"), (1, "units")]

    monkeypatch.setattr(ui.sys, "platform", "win32")
    win._on_mousewheel(event(240, win.root))  # 2 格
    win._on_mousewheel(event(-120, win.root))  # -1 格
    win._on_mousewheel(event(0, win.root))  # 无 delta 忽略
    win._on_mousewheel(event(120, object()))  # 其它窗口（如日志窗）不滚设置窗
    assert win.canvas.calls[2:] == [(-2, "units"), (1, "units")]


# ---------------------------------------------------------------------------
# 原生菜单托盘：macOS 在主线程 icon.run()，不调用 run_detached()
# ---------------------------------------------------------------------------
def test_native_tray_on_macos_runs_on_main_thread(
    isolated_home: Path, monkeypatch
) -> None:
    calls: list[str] = []
    stop = threading.Event()

    class FakeIcon:
        def __init__(self, name, image, title, menu=None):
            calls.append("init")
            self.title = title
            self.icon = image

        def run(self):
            calls.append("run")
            stop.set()

        def run_detached(self):  # pragma: no cover - 不应被调用
            calls.append("run_detached")
            raise NotImplementedError

        def stop(self):
            calls.append("stop")

        def update_menu(self):
            calls.append("update_menu")

    class FakeMenu:
        SEPARATOR = object()

        def __init__(self, *items):
            self.items = items

    class FakeMenuItem:
        def __init__(self, text, action, **kwargs):
            self.text = text
            self.action = action

    fake = types.SimpleNamespace(Icon=FakeIcon, Menu=FakeMenu, MenuItem=FakeMenuItem)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(tray, "listener_alive", lambda: True)
    monkeypatch.setattr(tray, "build_menu", lambda *_a, **_k: FakeMenu())

    code = tray._run_native_tray(fake, stop, lambda _state: None)
    assert code == 0
    assert "run_detached" not in calls
    assert calls[:2] == ["init", "run"]
    assert "stop" in calls
