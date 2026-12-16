"""托盘、图标与启动命令构造测试（不依赖真实桌面托盘）。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from aisentinel import icons, tray
from aisentinel.backends import autostart
from aisentinel.service import (
    _windowed_name,
    autostart_argv,
    listener_argv,
    settings_argv,
    tray_argv,
    windowed_program,
)
from aisentinel.state import State, read_state, write_state


# ---------------------------------------------------------------------------
# 图标
# ---------------------------------------------------------------------------
def test_icon_images_distinct_and_png_header() -> None:
    running = icons.make_icon_image(State.RUNNING)
    paused = icons.make_icon_image(State.PAUSED)
    locked = icons.make_icon_image(State.LOCKED)
    assert running.size == (64, 64)
    colors = {img.getpixel((10, 32)) for img in (running, paused, locked)}
    assert len(colors) == 3
    assert icons.icon_png(State.PAUSED).startswith(b"\x89PNG")


# ---------------------------------------------------------------------------
# TrayApp
# ---------------------------------------------------------------------------
def test_tray_toggle_pause_resume_and_lock(isolated_home: Path) -> None:
    notes: list[tuple[str, str]] = []
    app = tray.TrayApp(
        notify_fn=lambda title, msg, sound=None: notes.append((title, msg)) or True
    )
    assert "运行中" in app.status_line()
    assert "后台监听未运行" in app.status_line()

    app.toggle()
    assert read_state().state == State.PAUSED
    app.toggle()
    assert read_state().state == State.RUNNING

    app.lock()
    assert read_state().state == State.LOCKED
    app.toggle()  # 锁定时只提示，不解锁
    assert read_state().state == State.LOCKED
    assert any("锁定" in title for title, _ in notes)

    app.unlock()
    assert read_state().state == State.RUNNING


def test_tray_refresh_key_changes(isolated_home: Path, monkeypatch) -> None:
    monkeypatch.setattr(tray.autostart, "status", lambda: (False, "未启用"))
    app = tray.TrayApp(notify_fn=lambda *a: True)
    first = app.refresh_key()
    assert first[0] == State.RUNNING and first[2] is False
    write_state(State.PAUSED, "test")
    assert app.refresh_key() != first


def test_tray_toggle_autostart(isolated_home: Path, monkeypatch) -> None:
    calls: list[str] = []
    state = {"enabled": False}
    monkeypatch.setattr(tray.autostart, "status", lambda: (state["enabled"], "fake"))
    monkeypatch.setattr(
        tray.autostart,
        "install",
        lambda: calls.append("install") or "已注册自启",
    )
    monkeypatch.setattr(
        tray.autostart,
        "uninstall",
        lambda: calls.append("uninstall") or "已移除自启",
    )
    notes: list[tuple[str, str]] = []
    app = tray.TrayApp(
        notify_fn=lambda title, msg, sound=None: notes.append((title, msg)) or True
    )
    assert app.autostart_enabled() is False
    app.toggle_autostart()
    assert calls == ["install"]
    assert "已注册自启" in notes[-1][1]

    state["enabled"] = True
    app.toggle_autostart()
    assert calls == ["install", "uninstall"]
    assert "已关闭开机自启" in notes[-1][1]


def test_tray_toggle_autostart_failure_notifies(
    isolated_home: Path, monkeypatch
) -> None:
    monkeypatch.setattr(tray.autostart, "status", lambda: (False, "x"))
    monkeypatch.setattr(
        tray.autostart, "install", lambda: (_ for _ in ()).throw(OSError("denied"))
    )
    notes: list[tuple[str, str]] = []
    app = tray.TrayApp(
        notify_fn=lambda title, msg, sound=None: notes.append((title, msg)) or True
    )
    app.toggle_autostart()
    assert "失败" in notes[-1][0]


def test_tray_launch_settings_spawns_detached(isolated_home: Path, monkeypatch) -> None:
    spawned: list[list[str]] = []

    class FakeProc:
        pass

    def fake_popen(argv, **kwargs):
        spawned.append(list(argv))
        return FakeProc()

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        tray,
        "settings_argv",
        lambda *, logs_only=False: (
            ["pythonw", "settings"] + (["--logs"] if logs_only else [])
        ),
    )
    monkeypatch.setattr(tray.subprocess, "Popen", fake_popen)
    app = tray.TrayApp(notify_fn=lambda *a: True)
    assert app.launch_settings() is True
    assert app.launch_settings(logs_only=True) is True
    assert spawned == [["pythonw", "settings"], ["pythonw", "settings", "--logs"]]


def test_tray_launch_settings_warns_when_tkinter_missing(
    isolated_home: Path, monkeypatch
) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(tray.importlib.util, "find_spec", lambda _name: None)
    notes: list[tuple[str, str]] = []
    app = tray.TrayApp(
        notify_fn=lambda title, msg, sound=None: notes.append((title, msg)) or True
    )
    assert app.launch_settings() is False
    assert "tkinter" in notes[-1][1]


# ---------------------------------------------------------------------------
# 菜单结构（用轻量假 pystray，不启动真实托盘）
# ---------------------------------------------------------------------------
class _FakeMenuItem:
    def __init__(self, text, action, **kwargs):
        self.text = text
        self.action = action
        self.kwargs = kwargs
        self.visible = kwargs.get("visible", True)


class _FakeMenu:
    SEPARATOR = object()

    def __init__(self, *items):
        self.items = items


def _fake_pystray() -> SimpleNamespace:
    return SimpleNamespace(Menu=_FakeMenu, MenuItem=_FakeMenuItem)


def test_build_menu_items_and_actions(isolated_home: Path, monkeypatch) -> None:
    import threading

    notes: list[tuple[str, str]] = []
    app = tray.TrayApp(
        notify_fn=lambda title, msg, sound=None: notes.append((title, msg)) or True
    )
    stop = threading.Event()
    fake = _fake_pystray()
    menu = tray.build_menu(fake, app, stop)
    items = [i for i in menu.items if i is not _FakeMenu.SEPARATOR]
    labels = [i.text(None) if callable(i.text) else i.text for i in items]
    assert any("AI 状态" in label for label in labels)
    assert any("开机自启" in label for label in labels)
    assert any("设置" in label for label in labels)
    assert any("退出托盘" in label for label in labels)
    assert any("彻底退出" in label for label in labels)

    toggle_item = items[1]
    assert toggle_item.kwargs["enabled"](None) is True
    toggle_item.action(None, None)
    assert read_state().state == State.PAUSED
    assert toggle_item.text(None) == "恢复 AI"

    lock_item = next(
        i for i in items if isinstance(i.text, str) and "锁定 AI" in i.text
    )
    lock_item.action(None, None)
    assert read_state().state == State.LOCKED
    assert toggle_item.kwargs["enabled"](None) is False
    unlock_item = next(
        i for i in items if isinstance(i.text, str) and "解锁 AI" in i.text
    )
    assert unlock_item.kwargs["enabled"](None) is True
    unlock_item.action(None, None)
    assert read_state().state == State.RUNNING

    # 退出回调应设置 stop 并停止 icon
    quit_item = next(
        i for i in items if isinstance(i.text, str) and "退出托盘" in i.text
    )
    stopped: list[bool] = []
    quit_item.action(SimpleNamespace(stop=lambda: stopped.append(True)), None)
    assert stop.is_set() and stopped == [True]

    # 彻底退出回调：先恢复 AI 状态，再停 icon
    stop2 = threading.Event()
    menu2 = tray.build_menu(fake, app, stop2)
    items2 = [i for i in menu2.items if i is not _FakeMenu.SEPARATOR]
    quit_all_item = next(
        i for i in items2 if isinstance(i.text, str) and "彻底退出" in i.text
    )
    # 停后台监听会向测试进程发 SIGTERM，替换成空操作
    called: list[bool] = []
    monkeypatch.setattr(tray, "quit_all", lambda **kw: called.append(True))
    write_state(State.PAUSED, "test")
    stopped2: list[bool] = []
    quit_all_item.action(SimpleNamespace(stop=lambda: stopped2.append(True)), None)
    assert called == [True]
    assert stop2.is_set() and stopped2 == [True]


# ---------------------------------------------------------------------------
# 启动命令构造（源码 & 冻结两种形态）
# ---------------------------------------------------------------------------
def test_windowed_name_variants() -> None:
    assert _windowed_name(Path("AISentinel.exe")) == "AISentinelw.exe"
    assert _windowed_name(Path("AISentinelw.exe")) == "AISentinelw.exe"
    assert _windowed_name(Path("AISentinelTray.exe")) == "AISentinelw.exe"


def test_frozen_launchers_prefer_sibling_windowed_exe(
    tmp_path: Path, monkeypatch
) -> None:
    console = tmp_path / "AISentinel.exe"
    windowed = tmp_path / "AISentinelw.exe"
    tray_exe = tmp_path / "AISentinelTray.exe"
    for p in (console, windowed, tray_exe):
        p.write_bytes(b"stub")
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    monkeypatch.setattr(sys, "executable", str(console))
    assert Path(windowed_program()) == windowed
    assert listener_argv(["--hotkey", "<ctrl>+p"]) == [
        str(windowed),
        "run",
        "--hotkey",
        "<ctrl>+p",
    ]
    assert settings_argv(logs_only=True) == [str(windowed), "settings", "--logs"]

    # 从托盘 exe 启动时同样指向 AISentinelw.exe（而不是不存在的 Trayw.exe）
    monkeypatch.setattr(sys, "executable", str(tray_exe))
    assert Path(windowed_program()) == windowed
    assert settings_argv() == [str(windowed), "settings"]

    # 只有控制台 exe 时退回它自己
    windowed.unlink()
    monkeypatch.setattr(sys, "executable", str(console))
    assert Path(windowed_program()) == console


def test_source_launchers_use_module(monkeypatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", "C:/fake/python.exe")
    args = listener_argv([])
    assert args[-3:] == ["-m", "aisentinel", "run"] or args[-1] == "run"
    sargs = settings_argv()
    assert "settings" in sargs and "-m" in sargs
    assert settings_argv(logs_only=True)[-1] == "--logs"


def test_autostart_uses_tray_argv_on_windows(monkeypatch, tmp_path: Path) -> None:
    """Windows 冻结版自启应启动托盘（右下角图标 + 自动拉监听），而非无窗口监听。"""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    console = tmp_path / "AISentinel.exe"
    tray_exe = tmp_path / "AISentinelTray.exe"
    for p in (console, tray_exe):
        p.write_bytes(b"x")
    monkeypatch.setattr(sys, "executable", str(console))

    assert autostart_argv() == [str(tray_exe)]
    assert autostart._command_argv() == [str(tray_exe)]
    assert autostart_argv() != listener_argv()


def test_autostart_falls_back_to_listener_off_windows(
    monkeypatch, tmp_path: Path
) -> None:
    """非 Windows 冻结版没有独立托盘 exe，自启沿用无窗口监听。"""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    exe = tmp_path / "AISentinel"
    exe.write_bytes(b"x")
    monkeypatch.setattr(sys, "executable", str(exe))
    assert tray_argv() is None
    assert autostart_argv() == listener_argv()


def test_autostart_source_falls_back_to_listener(monkeypatch) -> None:
    """源码环境可能缺 pystray，自启沿用监听版作为安全回退。"""
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    assert autostart_argv() == listener_argv()
    # tray_argv 在源码环境仍可用于用户主动启动托盘
    assert tray_argv()[-3:] == ["-m", "aisentinel", "tray"]


# ---------------------------------------------------------------------------
# 自绘面板：托盘点击拦截
# ---------------------------------------------------------------------------
def test_popup_icon_intercepts_left_and_right_click() -> None:
    class FakeIcon:
        def __init__(self, name, image, title, menu=None):
            self.calls = []

        def _on_notify(self, wparam, lparam):
            self.calls.append((wparam, lparam))

    opened: list[bool] = []
    cls = tray._popup_icon_class(
        SimpleNamespace(Icon=FakeIcon), lambda: opened.append(True)
    )
    icon = cls("AISentinel", None, "t", None)
    icon._on_notify(0, 0x0202)  # 左键抬起
    icon._on_notify(0, 0x0205)  # 右键抬起
    assert opened == [True, True]
    assert icon.calls == []
    # 其它托盘消息仍交回 pystray 默认处理
    icon._on_notify(0, 0x0200)
    assert icon.calls == [(0, 0x0200)]


def test_cursor_pos_returns_ints() -> None:
    pos = tray.cursor_pos()
    assert len(pos) == 2
    assert isinstance(pos[0], int) and isinstance(pos[1], int)


def test_frozen_tray_defaults_to_native_so_icon_shows(monkeypatch) -> None:
    """冻结版默认原生托盘：run_detached 在无 COM 初始化的线程里图标不显示。

    回归测试：确保打包后右下角能看到图标（原生 menu 的 icon.run() 稳定）。
    """
    monkeypatch.delenv("AISENTINEL_TRAY_POPUP", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert tray._use_popup_tray() is False


def test_source_tray_uses_popup_on_windows(monkeypatch) -> None:
    monkeypatch.delenv("AISENTINEL_TRAY_POPUP", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert tray._use_popup_tray() is True


def test_tray_popup_env_overrides(monkeypatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("AISENTINEL_TRAY_POPUP", "1")
    assert tray._use_popup_tray() is True
    monkeypatch.setenv("AISENTINEL_TRAY_POPUP", "0")
    assert tray._use_popup_tray() is False
    monkeypatch.delenv("AISENTINEL_TRAY_POPUP", raising=False)
