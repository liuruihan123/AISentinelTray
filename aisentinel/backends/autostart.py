"""开机自启：为当前平台注册/取消"登录后自动后台启动监听"。

* Windows：``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run`` 写入命令；
* macOS：``~/Library/LaunchAgents/com.aisentinel.listener.plist`` + launchctl；
* Linux：``~/.config/systemd/user/aisentinel.service`` + systemctl --user。

自启命令使用无窗口解释器（pythonw / 打包后的 *w.exe），登录后不弹黑框。
"""

from __future__ import annotations

import contextlib
import plistlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from ..paths import listener_log_file
from ..service import autostart_argv

APP_NAME = "AISentinel"
WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LAUNCH_AGENT_LABEL = "com.aisentinel.listener"
SYSTEMD_UNIT = "aisentinel.service"


# Windows 冻结版自启托盘（右下角图标 + 自动拉监听），其它平台沿用监听版
_command_argv = autostart_argv


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------
def _install_windows() -> str:
    import winreg

    command = subprocess.list2cmdline(_command_argv())
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY) as key:
        winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)
    return f"已写入当前用户启动项（HKCU\\{WINDOWS_RUN_KEY}\\{APP_NAME}）"


def _uninstall_windows() -> str:
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, APP_NAME)
    except FileNotFoundError:
        return "当前用户启动项中没有 AISentinel，无需移除"
    return "已移除当前用户启动项"


def _status_windows() -> tuple[bool, str]:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WINDOWS_RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, APP_NAME)
            return True, f"已启用：{value}"
    except FileNotFoundError:
        return False, "未启用"


# ---------------------------------------------------------------------------
# macOS
# ---------------------------------------------------------------------------
def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


def _install_macos() -> str:
    p = _plist_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        listener_log_file().parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": _command_argv(),
        "RunAtLoad": True,
        # 只在 Aqua 登录会话里启动：热键监听（事件 tap）与通知都需要图形会话
        "LimitLoadToSessionType": "Aqua",
        # 注意不设 KeepAlive：否则 `aisentinel stop` 会被 launchd 立刻拉起，
        # 缺少辅助功能权限时也会变成每 10 秒重启一次的错误循环。
        "StandardOutPath": str(listener_log_file()),
        "StandardErrorPath": str(listener_log_file()),
    }
    p.write_bytes(plistlib.dumps(payload))
    if shutil.which("launchctl"):
        subprocess.run(
            ["launchctl", "unload", "-w", str(p)], check=False, capture_output=True
        )
        r = subprocess.run(
            ["launchctl", "load", "-w", str(p)], check=False, capture_output=True
        )
        if r.returncode != 0:
            return f"已写入 {p}，但 launchctl load 失败（可能是权限/会话限制）"
    return f"已写入 LaunchAgent：{p}"


def _uninstall_macos() -> str:
    p = _plist_path()
    if not p.exists():
        return "未发现 LaunchAgent，无需移除"
    if shutil.which("launchctl"):
        subprocess.run(
            ["launchctl", "unload", "-w", str(p)], check=False, capture_output=True
        )
    with contextlib.suppress(OSError):
        p.unlink()
    return f"已移除 LaunchAgent：{p}"


def _status_macos() -> tuple[bool, str]:
    p = _plist_path()
    return (True, f"已启用：{p}") if p.exists() else (False, "未启用")


# ---------------------------------------------------------------------------
# Linux (systemd --user)
# ---------------------------------------------------------------------------
def _systemd_unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / SYSTEMD_UNIT


def _install_linux() -> str:
    p = _systemd_unit_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    exec_start = shlex.join(_command_argv())
    content = (
        "[Unit]\n"
        "Description=AISentinel AI desktop agent kill-switch\n\n"
        "[Service]\n"
        f"ExecStart={exec_start}\n"
        "Restart=on-failure\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
    p.write_text(content, encoding="utf-8")
    if shutil.which("systemctl"):
        subprocess.run(
            ["systemctl", "--user", "daemon-reload"], check=False, capture_output=True
        )
        r = subprocess.run(
            ["systemctl", "--user", "enable", "--now", SYSTEMD_UNIT],
            check=False,
            capture_output=True,
        )
        if r.returncode != 0:
            return f"已写入 {p}，但 systemctl --user enable 失败"
    return f"已写入 systemd 用户服务：{p}"


def _uninstall_linux() -> str:
    p = _systemd_unit_path()
    if not p.exists():
        return "未发现 systemd 用户服务，无需移除"
    if shutil.which("systemctl"):
        subprocess.run(
            ["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT],
            check=False,
            capture_output=True,
        )
    with contextlib.suppress(OSError):
        p.unlink()
    if shutil.which("systemctl"):
        subprocess.run(
            ["systemctl", "--user", "daemon-reload"], check=False, capture_output=True
        )
    return f"已移除 systemd 用户服务：{p}"


def _status_linux() -> tuple[bool, str]:
    p = _systemd_unit_path()
    return (True, f"已启用：{p}") if p.exists() else (False, "未启用")


# ---------------------------------------------------------------------------
# 对外
# ---------------------------------------------------------------------------
def install() -> str:
    """注册当前用户的开机自启。"""
    if sys.platform == "win32":
        return _install_windows()
    if sys.platform == "darwin":
        return _install_macos()
    return _install_linux()


def uninstall() -> str:
    """取消当前用户的开机自启。"""
    if sys.platform == "win32":
        return _uninstall_windows()
    if sys.platform == "darwin":
        return _uninstall_macos()
    return _uninstall_linux()


def status() -> tuple[bool, str]:
    """查询开机自启状态。"""
    if sys.platform == "win32":
        return _status_windows()
    if sys.platform == "darwin":
        return _status_macos()
    return _status_linux()
