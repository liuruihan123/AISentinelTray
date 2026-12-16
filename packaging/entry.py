"""PyInstaller 打包入口。

三个 exe 共用此入口；``AISentinelTray.exe`` 无参数双击时默认进入 ``tray`` 子命令，
其余情况原样转发给 CLI（如 ``AISentinelTray.exe settings``）。
"""

import sys
from pathlib import Path

from aisentinel.cli import main

if __name__ == "__main__":
    args = sys.argv[1:]
    if (
        not args
        and getattr(sys, "frozen", False)
        and "tray" in Path(sys.executable).stem.lower()
    ):
        args = ["tray"]
    raise SystemExit(main(args))
