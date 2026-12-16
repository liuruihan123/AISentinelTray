# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：一次产出三个单文件可执行程序。

* ``AISentinel.exe``      —— 控制台版，命令行操作（status/pause/log/config/...）
* ``AISentinelw.exe``     —— 无窗口版，后台常驻与开机自启（不弹黑框）
* ``AISentinelTray.exe``  —— 托盘版，无主窗口的常驻界面（右键菜单 + 设置窗口）

构建（在项目根目录，使用带 tkinter 的官方 Python）::

    python -m PyInstaller --noconfirm --clean packaging/aisentinel.spec

产物在 ``dist/``。
"""

import os

from PyInstaller.utils.hooks import collect_submodules

PROJECT_ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821

hiddenimports = (
    collect_submodules("pynput")
    + collect_submodules("pystray")
    + ["tkinter", "tkinter.ttk", "tkinter.font", "tkinter.messagebox"]
)

a = Analysis(
    [os.path.join(SPECPATH, "entry.py")],  # noqa: F821
    pathex=[PROJECT_ROOT],
    binaries=[],
    datas=[],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "ruff"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe_console = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AISentinel",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

exe_windowed = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AISentinelw",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

exe_tray = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AISentinelTray",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

