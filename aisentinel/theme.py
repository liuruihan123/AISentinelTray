"""界面主题：深浅色调色板、系统主题探测、字体与窗口外观（DWM）辅助。

图形界面只依赖这一份视觉规范：

* 配色：``LIGHT`` / ``DARK`` 两套 ``Palette``，字段语义化（surface / border /
  text / muted / accent / ok / warn / danger…），组件不直接写色值；
* 主题选择：优先读环境变量 ``AISENTINEL_THEME=light|dark``（截图/测试用），
  否则按系统设置（Windows 注册表 AppsUseLightTheme、macOS AppleInterfaceStyle、
  Linux GTK_THEME）自动切换；
* Windows 外观：进程 DPI 感知、DWM 圆角与深色标题栏、任务栏以外的工作区。
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Palette:
    """一套完整配色（十六进制字符串，直接传给 tkinter）。"""

    dark: bool
    bg: str
    surface: str
    surface_alt: str
    border: str
    border_strong: str
    text: str
    muted: str
    faint: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str
    on_accent: str
    ok: str
    warn: str
    danger: str
    ok_soft: str
    warn_soft: str
    danger_soft: str
    hover: str
    knob: str


DARK = Palette(
    dark=True,
    bg="#15171C",
    surface="#1D2027",
    surface_alt="#262A33",
    border="#2C313B",
    border_strong="#3D4452",
    text="#F2F4F7",
    muted="#A0A8B6",
    faint="#6E7686",
    accent="#6366F1",
    accent_hover="#7A7DF7",
    accent_pressed="#4F46E5",
    accent_soft="#262A4B",
    on_accent="#FFFFFF",
    ok="#22C55E",
    warn="#F59E0B",
    danger="#EF4444",
    ok_soft="#143322",
    warn_soft="#3A2A0D",
    danger_soft="#3D181B",
    hover="#252A34",
    knob="#FFFFFF",
)

LIGHT = Palette(
    dark=False,
    bg="#F3F4F7",
    surface="#FFFFFF",
    surface_alt="#F1F3F6",
    border="#E4E7EC",
    border_strong="#CBD2DC",
    text="#111827",
    muted="#5F6B7A",
    faint="#98A2B3",
    accent="#4F46E5",
    accent_hover="#4338CA",
    accent_pressed="#3730A3",
    accent_soft="#EEF0FF",
    on_accent="#FFFFFF",
    ok="#16A34A",
    warn="#D97706",
    danger="#DC2626",
    ok_soft="#DCFCE7",
    warn_soft="#FEF3C7",
    danger_soft="#FEE2E2",
    hover="#EEF0F4",
    knob="#FFFFFF",
)


def theme_override() -> str:
    """读取环境变量里的主题覆盖值（``light`` / ``dark``），无则返回空串。"""
    forced = os.environ.get("AISENTINEL_THEME", "").strip().lower()
    return forced if forced in ("light", "dark") else ""


def detect_dark_mode() -> bool:
    """当前系统是否使用深色应用主题（失败时默认浅色）。"""
    forced = theme_override()
    if forced:
        return forced == "dark"
    try:
        if sys.platform == "win32":
            import winreg

            path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return int(winreg.QueryValueEx(key, "AppsUseLightTheme")[0]) == 0
        if sys.platform == "darwin":
            out = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                timeout=1,
                check=False,
            )
            return out.stdout.strip().lower() == "dark"
        if sys.platform.startswith("linux"):
            if "dark" in os.environ.get("GTK_THEME", "").lower():
                return True
            fgbg = os.environ.get("COLORFGBG", "")
            return fgbg.endswith(";0")
    except Exception:  # noqa: BLE001 - 主题探测失败不能影响启动
        pass
    return False


def get_palette(*, dark: bool | None = None) -> Palette:
    """获取调色板；``dark=None`` 时按系统主题自动选择。"""
    is_dark = detect_dark_mode() if dark is None else bool(dark)
    return DARK if is_dark else LIGHT


def state_color(palette: Palette, state: str) -> str:
    """状态色：运行中=绿、已暂停=黄、已锁定=红。"""
    if state == "paused":
        return palette.warn
    if state == "locked":
        return palette.danger
    return palette.ok


def state_soft(palette: Palette, state: str) -> str:
    """状态对应的浅色底（徽标/提示背景）。"""
    if state == "paused":
        return palette.warn_soft
    if state == "locked":
        return palette.danger_soft
    return palette.ok_soft


def ui_family(platform: str | None = None) -> str:
    """界面字体族（中文优先）。"""
    platform = platform or sys.platform
    if platform == "win32":
        return "Microsoft YaHei UI"
    if platform == "darwin":
        return "PingFang SC"
    return "Noto Sans CJK SC"


def mono_family(platform: str | None = None) -> str:
    """等宽字体族（日志、进程列表）。"""
    platform = platform or sys.platform
    if platform == "win32":
        return "Consolas"
    if platform == "darwin":
        return "Menlo"
    return "DejaVu Sans Mono"


def font(size: int | float, *, weight: str = "normal", mono: bool = False) -> tuple:
    """构造 tkinter 字体元组。"""
    family = mono_family() if mono else ui_family()
    return (family, size, weight)


def enable_dpi_awareness() -> None:
    """在创建 Tk 之前声明 DPI 感知，避免高分屏文字发虚（仅 Windows）。"""
    if sys.platform != "win32":
        return
    with contextlib.suppress(Exception):
        import ctypes

        if ctypes.windll.shcore.SetProcessDpiAwareness(1) == 0:
            return
    with contextlib.suppress(Exception):
        import ctypes

        ctypes.windll.user32.SetProcessDPIAware()


def work_area(win: object) -> tuple[int, int, int, int]:
    """返回桌面可用区域 ``(left, top, right, bottom)``（Windows 去掉任务栏）。"""
    if sys.platform == "win32":
        with contextlib.suppress(Exception):
            import ctypes
            from ctypes import wintypes

            rect = wintypes.RECT()
            spi_getworkarea = 0x0030
            if ctypes.windll.user32.SystemParametersInfoW(
                spi_getworkarea, 0, ctypes.byref(rect), 0
            ):
                return (rect.left, rect.top, rect.right, rect.bottom)
    width = int(getattr(win, "winfo_screenwidth", lambda: 1920)())
    height = int(getattr(win, "winfo_screenheight", lambda: 1080)())
    return (0, 0, width, height)


def _window_hwnd(win: object) -> int | None:
    """取 Tk 顶层窗口对应的 Win32 HWND（优先带边框的外层窗口）。"""
    with contextlib.suppress(Exception):
        frame = str(win.wm_frame())  # type: ignore[attr-defined]
        value = int(frame, 16)
        if value:
            return value
    with contextlib.suppress(Exception):
        return int(win.winfo_id())  # type: ignore[attr-defined]
    return None


def apply_dwm(win: object, *, dark: bool | None = None, rounded: bool = True) -> None:
    """为顶层窗口设置深色标题栏 / 圆角（Windows 10/11，失败静默忽略）。"""
    if sys.platform != "win32":
        return
    hwnd = _window_hwnd(win)
    if not hwnd:
        return
    try:
        import ctypes
        from ctypes import wintypes

        dwm = ctypes.windll.dwmapi
        if dark is not None:
            flag = ctypes.c_int(1 if dark else 0)
            # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE（Win10 1809 之后的编号）
            dwm.DwmSetWindowAttribute(
                wintypes.HWND(hwnd),
                20,
                ctypes.byref(flag),
                ctypes.sizeof(flag),
            )
        if rounded:
            pref = ctypes.c_int(2)  # DWMWCP_ROUND
            # 33 = DWMWA_WINDOW_CORNER_PREFERENCE（Win11）
            dwm.DwmSetWindowAttribute(
                wintypes.HWND(hwnd),
                33,
                ctypes.byref(pref),
                ctypes.sizeof(pref),
            )
    except Exception:  # noqa: BLE001 - 旧系统没有这些属性
        pass
