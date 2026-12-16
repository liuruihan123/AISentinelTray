"""后台监听的生命周期管理：后台启动 / 停止 / 单实例判定 / PID 文件。

设计：
* 监听进程自身在 ``cmd_run`` 里持有 ``InstanceLock(home/.listener.lock)``，
  所以"锁被占用"就等价于"监听正在运行"，不依赖 PID 文件是否陈旧；
* PID 文件只用于展示与停止时定位进程；
* 后台启动会脱离当前终端会话（Windows DETACHED_PROCESS，POSIX 新会话），
  输出重定向到 ``logs/listener.log``；
* 托盘/设置窗都是独立的 UI 进程，通过状态文件与监听协作，不互相依赖。
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from .backends.filelock import InstanceLock
from .paths import listener_lock_file, listener_log_file, pid_file


def read_pid() -> int | None:
    """读取 PID 文件；不存在或内容非法返回 None。"""
    try:
        text = pid_file().read_text(encoding="utf-8").strip()
        return int(text) if text else None
    except (OSError, ValueError):
        return None


def listener_alive() -> bool:
    """监听进程是否存活（通过单实例锁判断）。"""
    lock = InstanceLock(listener_lock_file())
    if lock.acquire():
        lock.release()
        return False
    return True


def running_pid() -> int | None:
    """监听存活时返回其 PID，否则返回 None。"""
    return read_pid() if listener_alive() else None


def _windowed_name(exe: Path) -> str:
    """根据当前可执行文件名推断同目录的无窗口版文件名。

    ``AISentinel.exe`` -> ``AISentinelw.exe``；
    ``AISentinelTray.exe`` -> ``AISentinelw.exe``（托盘版复用监听版）。
    """
    stem = exe.stem
    if stem.endswith("Tray"):
        return f"{stem[:-4]}w{exe.suffix}"
    if stem.endswith("w"):
        return exe.name
    return f"{stem}w{exe.suffix}"


def windowed_program() -> str:
    """返回用于启动无窗口子进程的解释器/可执行文件。

    冻结环境优先选同目录无窗口版 exe；源码环境在 Windows 上选 ``pythonw.exe``。
    """
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        for name in (_windowed_name(exe), f"AISentinelw{exe.suffix}"):
            candidate = exe.with_name(name)
            if candidate.exists():
                return str(candidate)
        return str(exe)

    program = sys.executable
    if sys.platform == "win32":
        pw = Path(program).with_name("pythonw.exe")
        if pw.exists():
            program = str(pw)
    return program


def listener_argv(extra: list[str] | None = None) -> list[str]:
    """构造后台监听命令（自启与 ``start`` 共用）。"""
    tail = list(extra or [])
    program = windowed_program()
    if getattr(sys, "frozen", False):
        return [program, "run", *tail]
    return [program, "-m", "aisentinel", "run", *tail]


def settings_argv(*, logs_only: bool = False) -> list[str]:
    """构造设置窗口/日志窗口进程命令（托盘菜单调用）。"""
    program = windowed_program()
    args = ["--logs"] if logs_only else []
    if getattr(sys, "frozen", False):
        return [program, "settings", *args]
    return [program, "-m", "aisentinel", "settings", *args]


def notify_host_argv() -> list[str]:
    """构造自绘通知宿主进程命令（无窗口、独立进程）。"""
    program = windowed_program()
    if getattr(sys, "frozen", False):
        return [program, "notify-host"]
    return [program, "-m", "aisentinel", "notify-host"]


def _background_argv(extra: list[str]) -> list[str]:
    """兼容旧调用：后台监听命令。"""
    return listener_argv(extra)


def start_background(hotkey: str | None = None, *, quiet: bool = False) -> int:
    """在后台启动监听进程。

    Args:
        hotkey: 可选的热键覆盖。
        quiet: 为 True 时不打印（托盘等无控制台场景）。

    Returns:
        0 表示已运行或启动成功，1 表示启动失败。
    """

    def emit(msg: str) -> None:
        if not quiet:
            print(msg)

    pid = running_pid()
    if pid is not None:
        emit(f"监听已在后台运行（PID {pid}）")
        return 0

    extra: list[str] = []
    if hotkey:
        extra += ["--hotkey", hotkey]
    argv = _background_argv(extra)
    log_path = listener_log_file()
    log_path.parent.mkdir(parents=True, exist_ok=True)

    with open(log_path, "ab") as out:
        kwargs: dict[str, object] = {
            "stdin": subprocess.DEVNULL,
            "stdout": out,
            "stderr": out,
            "close_fds": True,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = (
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(argv, **kwargs)

    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            emit(f"后台启动失败（退出码 {proc.returncode}），详见 {log_path}")
            return 1
        pid = running_pid()
        if pid is not None:
            emit(f"已后台启动监听（PID {pid}），日志：{log_path}")
            return 0
        time.sleep(0.1)

    emit(f"后台启动超时，请检查日志：{log_path}")
    return 1


def stop_listener() -> int:
    """停止后台监听进程。

    Returns:
        0 表示已停止或本来就没运行，1 表示无法停止。

    注意：只停止热键监听进程，不改变 AI 当前状态（暂停/锁定保持原样）。
    """
    if not listener_alive():
        with contextlib.suppress(OSError):
            pid_file().unlink()
        print("监听未在运行")
        return 0

    pid = read_pid()
    if pid is None:
        print("监听在运行但读取不到 PID，请手动结束占用监听锁的进程")
        return 1

    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        print(f"停止失败：{exc}")
        return 1

    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        if not listener_alive():
            with contextlib.suppress(OSError):
                if read_pid() == pid:
                    pid_file().unlink()
            print(f"已停止监听（PID {pid}），AI 状态保持不变")
            return 0
        time.sleep(0.1)

    print(f"已发送停止信号，但进程 {pid} 尚未退出，请检查后手动结束")
    return 1
