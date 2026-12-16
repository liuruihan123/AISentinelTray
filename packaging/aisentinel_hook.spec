# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 轻量打包配置：只产出 ``AISentinelHook.exe``（Hook 桥接专用）。

* 不包含 tkinter / Pillow / pystray / pynput，体积小、启动快；
* 用法：``AISentinelHook.exe < hook.json``（等价于 ``aisentinel hook pre-tool``）；
* 其它三个完整版 exe 由 ``packaging/aisentinel.spec`` 产出。

构建（在项目根目录）::

    python -m PyInstaller --noconfirm --clean packaging/aisentinel_hook.spec
"""

import os

PROJECT_ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821

a = Analysis(
    [os.path.join(SPECPATH, "hook_entry.py")],  # noqa: F821
    pathex=[PROJECT_ROOT],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "_tkinter",
        "PIL",
        "pystray",
        "pynput",
        "pytest",
        "ruff",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AISentinelHook",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
