"""系统通知（跨平台）：

* Windows：优先用 AISentinel 自绘通知卡片（``aisentinel.toast``，独立宿主进程，
  卡片上有品牌名与状态色图标）；环境缺 tkinter 时回退 PowerShell 气泡通知；
* macOS：``osascript`` 通知中心（支持 sound）
* Linux：``notify-send``
* 其它 / 失败：降级为终端打印，绝不影响拦截逻辑
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys


def _can_custom_toast() -> bool:
    """当前 Windows 环境是否能用自绘通知卡片。"""
    if sys.platform != "win32":
        return False
    if os.environ.get("AISENTINEL_NO_TOAST"):
        return False
    if getattr(sys, "frozen", False):
        return True
    return importlib.util.find_spec("tkinter") is not None


def backend() -> str:
    """返回当前平台的系统通知通道名；不可用时返回 ``"console"``。"""
    if sys.platform == "darwin":
        return "osascript" if shutil.which("osascript") else "console"
    if sys.platform.startswith("linux"):
        return "notify-send" if shutil.which("notify-send") else "console"
    if sys.platform == "win32":
        if _can_custom_toast():
            return "aisentinel-toast"
        exe = _windows_powershell()
        return "powershell-balloon" if exe else "console"
    return "console"


def _windows_powershell() -> str | None:
    """定位 Windows PowerShell 可执行文件（兼容 PowerShell Core 的 pwsh）。"""
    return shutil.which("powershell") or shutil.which("pwsh")


def _apple_script(title: str, message: str, sound: str | None) -> str:
    """构造 AppleScript 通知语句，用 json.dumps 安全转义引号。"""
    parts = [
        "display notification",
        json.dumps(message, ensure_ascii=False),
        "with title",
        json.dumps(title, ensure_ascii=False),
    ]
    if sound:
        parts += ["sound name", json.dumps(sound)]
    return " ".join(parts)


def _ps_quote(text: str) -> str:
    """把文本转成 PowerShell 单引号字面量（单引号翻倍转义）。"""
    return "'" + text.replace("'", "''") + "'"


def _windows_script(title: str, message: str) -> str:
    """生成 PowerShell 气泡通知脚本（自绘卡片不可用时的兜底）。

    用 NotifyIcon.ShowBalloonTip 而不是 WinRT Toast：后者需要注册 AUMID
    才能弹出，脚本里没有稳定的 AppId；气泡通知无此要求，Windows 10/11
    会以系统通知形式呈现。脚本需存活到气泡显示完，因此内部 sleep 后销毁。
    """
    return (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "Add-Type -AssemblyName System.Drawing;"
        "$n = New-Object System.Windows.Forms.NotifyIcon;"
        "$n.Icon = [System.Drawing.SystemIcons]::Information;"
        "$n.Visible = $true;"
        f"$n.ShowBalloonTip(4000, {_ps_quote(title)}, {_ps_quote(message)}, "
        "[System.Windows.Forms.ToolTipIcon]::Info);"
        "Start-Sleep -Milliseconds 4500;"
        "$n.Dispose()"
    )


def notify(title: str, message: str, sound: str | None = None) -> bool:
    """弹一条系统通知；返回是否走系统通道。

    失败时静默降级为终端打印 —— 通知不可达不应影响拦截正确性。

    Args:
        title: 通知标题。
        message: 通知正文。
        sound: macOS 通知声音名（如 ``"Glass"``），None 为静音；其他平台忽略。

    Returns:
        True 表示使用了系统通知通道，False 表示降级到 stdout。
    """
    try:
        if sys.platform == "darwin":
            subprocess.run(
                ["osascript", "-e", _apple_script(title, message, sound)],
                check=False,
                timeout=3,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True

        if sys.platform.startswith("linux") and shutil.which("notify-send"):
            subprocess.run(
                ["notify-send", "-a", "AISentinel", title, message],
                check=False,
                timeout=3,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True

        if sys.platform == "win32":
            if _can_custom_toast():
                from ..toast import request as request_toast

                if request_toast(title, message):
                    return True
            exe = _windows_powershell()
            if exe:
                # 非阻塞：PowerShell 自己 sleep 4.5s 等气泡显示完，不拖慢热键回调。
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(
                    [
                        exe,
                        "-NoProfile",
                        "-NonInteractive",
                        "-WindowStyle",
                        "Hidden",
                        "-Command",
                        _windows_script(title, message),
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
                return True
    except (OSError, subprocess.SubprocessError):
        pass

    print(f"[AISentinel] {title} — {message}")
    return False
