# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller macOS 打包配置：控制台版 ``AISentinel`` + 托盘 ``AISentinel.app``。

由 GitHub Actions 的 macOS runner 构建（PyInstaller 不能跨平台构建）::

    python -m PyInstaller --noconfirm --clean packaging/aisentinel_macos.spec
    python -m PyInstaller --noconfirm --clean packaging/aisentinel_hook.spec

产物在 ``dist/``：``AISentinel``（CLI，可执行）、``AISentinel.app``（托盘，
``LSUIElement=1`` 无 Dock 图标），以及另一个 spec 产出的 ``AISentinelHook``。
"""

import os
import re

from PyInstaller.building.osx import BUNDLE
from PyInstaller.utils.hooks import collect_submodules

PROJECT_ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821

with open(
    os.path.join(PROJECT_ROOT, "aisentinel", "__init__.py"), encoding="utf-8"
) as fh:
    VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', fh.read()).group(1)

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

exe_cli = EXE(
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

app = BUNDLE(
    exe_tray,
    name="AISentinel.app",
    icon=None,
    bundle_identifier="com.aisentinel.tray",
    info_plist={
        "CFBundleDisplayName": "AISentinel",
        "CFBundleName": "AISentinel",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSMinimumSystemVersion": "11.0",
        "LSUIElement": "1",
        "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "MIT License",
    },
)
