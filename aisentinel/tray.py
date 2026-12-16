"""系统托盘：无主窗口的常驻 UI 壳。

设计原则：
* 托盘只是"读状态文件 + 调 Controller"的前端，**不承载监听逻辑**；
  "退出托盘"只关界面、后台监听与保护继续（软退出）；
  "彻底退出"会恢复 AI 状态并停掉后台监听（真退出）；
* 启动托盘时如果后台监听没在跑，会顺带把它拉起来；
* 设置窗口与日志窗口都是独立子进程（``aisentinel settings``），
  避免 tkinter 与托盘消息循环抢主线程（尤其 macOS）。
"""

from __future__ import annotations

import base64
import contextlib
import importlib.util
import os
import subprocess
import sys
import threading
from typing import Any

from .backends import autostart
from .backends.filelock import InstanceLock
from .backends.notify import notify
from .config import load_config
from .controller import Controller, LockedStateError
from .paths import home, tray_lock_file
from .service import listener_alive, quit_all, settings_argv, start_background
from .state import STATE_LABEL, State, read_state

POLL_INTERVAL = 0.4


class TrayUnavailable(ImportError):
    """运行环境缺少托盘依赖（pystray / Pillow）。"""


class TrayApp:
    """托盘菜单背后的业务动作（不依赖 pystray，方便单测）。"""

    def __init__(self, *, notify_fn: Any = None) -> None:
        self.controller = Controller(sound=load_config().get("sound"))
        self._notify = notify_fn or notify

    # ---- 状态展示 -----------------------------------------------------
    def status_line(self) -> str:
        """菜单顶部状态文案。"""
        snap = read_state()
        line = f"AI 状态：{STATE_LABEL[snap.state]}"
        if not listener_alive():
            line += "（后台监听未运行）"
        return line

    def refresh_key(self) -> tuple[Any, ...]:
        """用于判断是否需要刷新托盘图标/菜单。"""
        return (read_state().state, listener_alive(), self.autostart_enabled())

    # ---- 状态操作 -----------------------------------------------------
    def toggle(self) -> None:
        """单击语义：运行中 -> 暂停；已暂停 -> 恢复；锁定时不动作只提示。"""
        try:
            snap = read_state()
            if snap.state == State.RUNNING:
                self.controller.pause("tray")
            elif snap.state == State.PAUSED:
                self.controller.resume("tray")
            else:
                self._notify(
                    "AISentinel：处于锁定状态",
                    "右键托盘选择“解锁 AI”，或执行 aisentinel unlock",
                )
        except LockedStateError:
            pass

    def lock(self) -> None:
        with contextlib.suppress(LockedStateError):
            self.controller.lock("tray")

    def unlock(self) -> None:
        with contextlib.suppress(LockedStateError):
            self.controller.unlock("tray")

    # ---- 开机自启 -----------------------------------------------------
    def autostart_enabled(self) -> bool:
        try:
            enabled, _ = autostart.status()
        except OSError:
            return False
        return enabled

    def toggle_autostart(self) -> None:
        try:
            enabled = self.autostart_enabled()
            message = autostart.uninstall() if enabled else autostart.install()
            self._notify(
                "AISentinel 开机自启",
                "已关闭开机自启" if enabled else message,
            )
        except Exception as exc:  # noqa: BLE001 - 设置失败要告诉用户而不是崩托盘
            self._notify("AISentinel 开机自启设置失败", str(exc))

    # ---- 打开其他界面 -------------------------------------------------
    def launch_settings(self, *, logs_only: bool = False) -> bool:
        """以独立进程打开设置窗口 / 活动记录窗口。"""
        if (
            not getattr(sys, "frozen", False)
            and importlib.util.find_spec("tkinter") is None
        ):
            self._notify(
                "AISentinel 无法打开图形界面",
                "当前 Python 未包含 tkinter，请改用带 tkinter 的官方 Python，"
                "或使用命令行 aisentinel config show / set",
            )
            return False
        argv = settings_argv(logs_only=logs_only)
        kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = (
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        else:
            kwargs["start_new_session"] = True
        try:
            subprocess.Popen(argv, **kwargs)
            return True
        except OSError as exc:
            self._notify("AISentinel 无法打开窗口", f"{exc}")
            return False

    def quit_all(self) -> None:
        """彻底退出：恢复 AI 状态并停止后台监听（托盘界面随后自行关闭）。"""
        try:
            quit_all(notify=True)
        except Exception as exc:  # noqa: BLE001 - 退出失败也要让用户知道
            self._notify("AISentinel 彻底退出失败", str(exc))

    def open_data_dir(self) -> bool:
        """用系统文件管理器打开数据目录。"""
        path = home()
        try:
            path.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
            return True
        except (OSError, AttributeError) as exc:
            self._notify("AISentinel 无法打开数据目录", str(exc))
            return False


def _load_tray_deps() -> Any:
    try:
        import pystray
    except ImportError as exc:
        raise TrayUnavailable(
            "缺少托盘依赖，请执行：pip install pystray pillow"
        ) from exc
    return pystray


def build_menu(pystray: Any, app: TrayApp, stop: threading.Event) -> Any:
    """构造托盘菜单（动态文案/可用性/勾选状态）。"""

    def state() -> str:
        return read_state().state

    def on_quit(icon: Any, _item: Any) -> None:
        stop.set()
        with contextlib.suppress(Exception):
            icon.stop()

    def on_quit_all(icon: Any, _item: Any) -> None:
        app.quit_all()
        stop.set()
        with contextlib.suppress(Exception):
            icon.stop()

    MenuItem = pystray.MenuItem
    return pystray.Menu(
        MenuItem(lambda _item: app.status_line(), None, enabled=False),
        pystray.Menu.SEPARATOR,
        MenuItem(
            lambda _item: "恢复 AI" if state() == State.PAUSED else "暂停 AI",
            lambda _icon, _item: app.toggle(),
            enabled=lambda _item: state() != State.LOCKED,
            default=True,
        ),
        MenuItem(
            "锁定 AI（热键失效）",
            lambda _icon, _item: app.lock(),
            enabled=lambda _item: state() != State.LOCKED,
        ),
        MenuItem(
            "解锁 AI",
            lambda _icon, _item: app.unlock(),
            enabled=lambda _item: state() == State.LOCKED,
        ),
        pystray.Menu.SEPARATOR,
        MenuItem(
            "开机自启",
            lambda _icon, _item: app.toggle_autostart(),
            checked=lambda _item: app.autostart_enabled(),
        ),
        MenuItem("设置…", lambda _icon, _item: app.launch_settings()),
        MenuItem(
            "查看 AI 活动记录",
            lambda _icon, _item: app.launch_settings(logs_only=True),
        ),
        MenuItem("打开数据目录", lambda _icon, _item: app.open_data_dir()),
        pystray.Menu.SEPARATOR,
        MenuItem("彻底退出（关闭界面 + 停止后台）", on_quit_all),
        MenuItem("退出托盘（仅关界面，后台继续）", on_quit),
    )


def _sync_icon(
    icon: Any, app: TrayApp, icon_image: Any, last: tuple[Any, ...] | None
) -> tuple[Any, ...]:
    """按当前状态更新图标颜色与标题；返回本次 key。"""
    key = app.refresh_key()
    if key != last:
        state = key[0]
        with contextlib.suppress(Exception):
            icon.icon = icon_image(state)
            icon.title = f"AISentinel — {STATE_LABEL[state]}"
            icon.update_menu()
    return key


def _ensure_listener(notify_fn: Any = None) -> None:
    """托盘启动时顺带确保后台监听在运行。"""
    if not listener_alive() and start_background(quiet=True) != 0:
        (notify_fn or notify)(
            "AISentinel 后台监听启动失败",
            "请打开设置检查热键，或查看 logs/listener.log",
        )


def cursor_pos() -> tuple[int, int]:
    """当前鼠标屏幕坐标（取不到时返回 (0, 0)）。"""
    if sys.platform == "win32":
        with contextlib.suppress(Exception):
            import ctypes
            from ctypes import wintypes

            point = wintypes.POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
                return int(point.x), int(point.y)
    return 0, 0


_WM_LBUTTONUP = 0x0202
_WM_RBUTTONUP = 0x0205


def _popup_icon_class(pystray: Any, on_activate: Any) -> Any:
    """Windows 下拦截托盘图标左右键，改为弹出 Tk 自绘面板。"""

    class _PopupIcon(pystray.Icon):  # type: ignore[misc, valid-type]
        def _on_notify(self, wparam: int, lparam: int) -> None:
            if lparam in (_WM_LBUTTONUP, _WM_RBUTTONUP):
                on_activate()
                return
            super()._on_notify(wparam, lparam)

    return _PopupIcon


def _run_popup_tray(
    pystray: Any, stop: threading.Event, make_icon_image: Any
) -> int | None:
    """Windows 自绘面板模式；环境不支持时返回 None 回退原生菜单。"""
    try:
        import tkinter as tk

        from .icons import icon_png
        from .popup import TrayPopup
        from .theme import enable_dpi_awareness, get_palette
        from .toast import show_toast
    except ImportError:
        return None

    try:
        enable_dpi_awareness()
        root = tk.Tk()
    except Exception:  # noqa: BLE001 - 没有可用显示时回退原生菜单
        return None
    root.withdraw()
    root.title("AISentinel")
    palette = get_palette()
    icon: Any = None
    popup: TrayPopup | None = None
    try:
        with contextlib.suppress(Exception):
            data = base64.b64encode(icon_png(read_state().state)).decode("ascii")
            photo = tk.PhotoImage(data=data)
            root.iconphoto(True, photo)
            root._aisentinel_icon = photo  # type: ignore[attr-defined]

        activation = threading.Event()
        click = {"x": 0, "y": 0}

        def notify_fn(title: str, message: str, sound: str | None = None) -> bool:
            show_toast(root, title=title, body=message, palette=palette)
            return True

        app = TrayApp(notify_fn=notify_fn)
        _ensure_listener(notify_fn)

        def on_activate() -> None:
            click["x"], click["y"] = cursor_pos()
            activation.set()

        icon_cls = _popup_icon_class(pystray, on_activate)
        state = read_state().state
        icon = icon_cls(
            "AISentinel",
            make_icon_image(state),
            f"AISentinel — {STATE_LABEL[state]}",
            pystray.Menu(),
        )

        def on_quit() -> None:
            stop.set()
            with contextlib.suppress(Exception):
                icon.stop()
            with contextlib.suppress(Exception):
                root.quit()

        def on_quit_all() -> None:
            app.quit_all()
            on_quit()

        last: tuple[Any, ...] | None = None

        def tick() -> None:
            nonlocal last, popup
            if stop.is_set():
                with contextlib.suppress(Exception):
                    root.quit()
                return
            if activation.is_set():
                activation.clear()
                try:
                    if popup is None:
                        popup = TrayPopup(
                            root,
                            app,
                            palette,
                            on_quit=on_quit,
                            on_quit_all=on_quit_all,
                        )
                    popup.show(click["x"], click["y"])
                except Exception:  # noqa: BLE001 - 面板异常不能拖垮托盘
                    pass
            last = _sync_icon(icon, app, make_icon_image, last)
            with contextlib.suppress(tk.TclError):
                root.after(50, tick)

        try:
            icon.run_detached()
        except NotImplementedError:
            return None
        root.after(50, tick)
        root.mainloop()
        return 0
    except Exception:  # noqa: BLE001 - 自绘面板失败退回原生菜单
        return None
    finally:
        stop.set()
        if popup is not None:
            popup.close()
        if icon is not None:
            with contextlib.suppress(Exception):
                icon.stop()
        with contextlib.suppress(Exception):
            root.destroy()


def _run_native_tray(pystray: Any, stop: threading.Event, make_icon_image: Any) -> int:
    """原生菜单托盘（macOS / 非 Windows，或 Windows 上 Tk 不可用时的回退）。

    macOS 的 pystray 没有实现 ``run_detached``，而且其 NSApplication 主循环
    必须在主线程运行：所以这里直接在主线程 ``icon.run()``，另起守护线程轮询
    状态并更新图标/菜单。注意不能在 macOS 上先调 ``run_detached()`` 再回退 ——
    它已经启动了一个等待中的 setup 线程，失败后不会回收，会让进程退不出去。
    """
    app = TrayApp()
    _ensure_listener()
    state = read_state().state
    menu = build_menu(pystray, app, stop)
    icon = pystray.Icon(
        "AISentinel",
        make_icon_image(state),
        f"AISentinel — {STATE_LABEL[state]}",
        menu,
    )

    def poll_forever() -> None:
        last: tuple[Any, ...] | None = None
        while not stop.is_set():
            # 等一个周期再首次刷新，给主线程的 icon.run() 留出建好菜单/状态栏的时间
            if stop.wait(POLL_INTERVAL):
                break
            last = _sync_icon(icon, app, make_icon_image, last)

    watcher: threading.Thread | None = None
    try:
        detached = False
        if sys.platform != "darwin":
            try:
                icon.run_detached()
                detached = True
            except NotImplementedError:
                detached = False
        if detached:
            poll_forever()
        else:
            watcher = threading.Thread(target=poll_forever, daemon=True)
            watcher.start()
            icon.run()
    except KeyboardInterrupt:
        pass
    except Exception as exc:  # noqa: BLE001 - 托盘异常给出原因而不是静默消失
        print(f"AISentinel 托盘运行失败：{exc}", file=sys.stderr)
        return 1
    finally:
        stop.set()
        with contextlib.suppress(Exception):
            icon.stop()
    return 0


def _use_popup_tray() -> bool:
    """是否使用自绘面板托盘。

    源码环境默认自绘（更美观）；冻结版默认原生（pystray 的 run_detached
    工作线程未初始化 COM，图标可能不注册）。``AISENTINEL_TRAY_POPUP``
    可显式覆盖：1/true/yes/on 强制自绘，其它值强制原生。
    """
    popup_env = os.environ.get("AISENTINEL_TRAY_POPUP")
    if popup_env is None:
        return sys.platform == "win32" and not getattr(sys, "frozen", False)
    return popup_env.strip().lower() in ("1", "true", "yes", "on")


def run_tray() -> int:
    """启动托盘主循环；返回进程退出码。"""
    try:
        pystray = _load_tray_deps()
        from .icons import make_icon_image
    except TrayUnavailable as exc:
        print(str(exc), file=sys.stderr)
        return 1

    lock = InstanceLock(tray_lock_file())
    if not lock.acquire():
        print("托盘已在运行，未重复启动", file=sys.stderr)
        return 0

    try:
        stop = threading.Event()
        if _use_popup_tray():
            code = _run_popup_tray(pystray, stop, make_icon_image)
            if code is not None:
                return code
            stop.clear()
        return _run_native_tray(pystray, stop, make_icon_image)
    finally:
        lock.release()
