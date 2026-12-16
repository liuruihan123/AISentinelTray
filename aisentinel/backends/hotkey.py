"""全局热键监听（基于 pynput，macOS 需要"辅助功能"权限）。

单击：RUNNING <-> PAUSED
双击：进入 LOCKED（必须用 ``aisentinel unlock`` 显式解除，防止误触恢复）

pynput 延迟导入：这样 guard / CLI 在没装 pynput 的环境里也能正常工作。
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Callable


class HotkeyPermissionError(RuntimeError):
    """系统拒绝了全局热键监听权限（macOS 未授予“辅助功能”）。"""


def macos_accessibility_trusted() -> bool | None:
    """检测当前进程是否拥有 macOS 辅助功能权限。

    Returns:
        macOS 上返回 True / False；非 macOS 或调用失败返回 None。
        ``pynput`` 的监听器在无权限时不会抛异常（只会写一条 warning 并静默退出），
        所以必须在启动前自己检查，否则用户会以为热键生效了。
    """
    if sys.platform != "darwin":
        return None
    try:
        import ctypes

        app_services = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        func = app_services.AXIsProcessTrusted
        func.restype = ctypes.c_bool
        func.argtypes = []
        return bool(func())
    except Exception:  # noqa: BLE001 - 换用 PyObjC 再试，取不到就当未知
        pass
    try:
        from pynput._util.darwin import HIServices  # type: ignore[import-not-found]

        return bool(HIServices.AXIsProcessTrusted())
    except Exception:  # noqa: BLE001 - 不阻塞启动
        return None


def ensure_hotkey_permission() -> None:
    """macOS 上确认拥有辅助功能权限，否则抛出带操作指引的异常。

    Raises:
        HotkeyPermissionError: 当前进程明确没有辅助功能权限。
    """
    if macos_accessibility_trusted() is False:
        raise HotkeyPermissionError(
            "macOS 未授予“辅助功能”权限。请打开 系统设置 > 隐私与安全性 > 辅助功能，"
            "勾选运行 AISentinel 的终端（如“终端”/iTerm）；"
            "若由“开机自启（LaunchAgent）”拉起，还需要勾选该 Python 可执行文件"
            "（如 Python.app），授权后重启监听。"
        )


class HotkeyListener:
    """带单击/双击判定的全局热键监听器。"""

    def __init__(
        self,
        combo: str,
        on_single: Callable[[], None],
        on_double: Callable[[], None] | None = None,
        double_window: float = 0.35,
    ) -> None:
        """初始化监听器。

        Args:
            combo: pynput 语法的热键串，如 ``<ctrl>+<shift>+p``。
            on_single: 单击回调。
            on_double: 双击回调；None 表示关闭双击锁定。
            double_window: 判定双击的时间窗（秒）。

        Raises:
            ImportError: 未安装 pynput。
        """
        from pynput import keyboard  # 延迟导入

        self._kb = keyboard
        self._parsed = keyboard.HotKey.parse(combo)
        self._hotkey = keyboard.HotKey(self._parsed, self._fire)
        self.on_single = on_single
        self.on_double = on_double
        self._window = double_window
        self._last_tap = 0.0
        self._pending: threading.Timer | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    # ---- 内部：区分单击 / 双击 ------------------------------------
    def _schedule_single(self) -> None:
        """安排一次单击回调（调用方须持有 self._lock）。"""
        if self._pending is not None:
            self._pending.cancel()
        timer = threading.Timer(self._window, self._single_shot)
        timer.daemon = True
        self._pending = timer
        timer.start()

    def _fire(self) -> None:
        """热键触发：用时间窗区分单击与双击。"""
        now = time.monotonic()
        callback: Callable[[], None] | None = None
        with self._lock:
            if now - self._last_tap < self._window:
                # 第二次敲击：取消尚未触发的单击定时器
                if self._pending is not None:
                    self._pending.cancel()
                    self._pending = None
                self._last_tap = 0.0
                callback = self.on_double
                if callback is None:
                    # 未启用双击锁定时不能吞掉这次操作：按一次新的单击重新计时。
                    self._last_tap = now
                    self._schedule_single()
                    return
            else:
                self._last_tap = now
                self._schedule_single()
                return
        self._dispatch(callback)

    def _single_shot(self) -> None:
        """定时器到点，确认是单击。"""
        with self._lock:
            self._pending = None
            callback = self.on_single
        self._dispatch(callback)

    def _dispatch(self, callback: Callable[[], None] | None) -> None:
        """在独立线程里执行回调，避免阻塞 pynput 的按键线程。"""
        if callback is None:
            return
        threading.Thread(target=self._safe_call, args=(callback,), daemon=True).start()

    def _safe_call(self, callback: Callable[[], None]) -> None:
        """回调异常只记录，绝不让监听线程死掉。"""
        try:
            callback()
        except Exception as exc:  # noqa: BLE001 - 安全边界，必须兜住
            from ..events import log_event

            log_event("error", where="hotkey_callback", error=repr(exc))

    # ---- 对外 -----------------------------------------------------
    def run(self) -> None:
        """阻塞运行；Ctrl+C / SIGTERM 退出。

        注意：必须用 ``listener.canonical(key)`` 归一化事件再交给 HotKey。
        否则 Windows 上按住 Ctrl 时字符键会被报告为控制字符（如 ``p`` 变成
        ``\\x10``），左/右修饰键（ctrl_l / ctrl_r）也与解析出的通用 Key 不相等，
        导致热键永远匹配不上。
        """
        listener_ref: list[object] = []

        def on_press(key: object) -> None:
            if listener_ref:
                canonical = listener_ref[0].canonical(key)  # type: ignore[attr-defined]
                self._hotkey.press(canonical)

        def on_release(key: object) -> None:
            if listener_ref:
                canonical = listener_ref[0].canonical(key)  # type: ignore[attr-defined]
                self._hotkey.release(canonical)

        with self._kb.Listener(
            on_press=on_press,
            on_release=on_release,
        ) as listener:
            listener_ref.append(listener)
            self._stop.wait()  # 主线程等待，可被信号中断
            listener.stop()

    def stop(self) -> None:
        """请求停止监听。"""
        self._stop.set()
