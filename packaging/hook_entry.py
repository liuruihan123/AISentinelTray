"""AISentinelHook.exe 打包入口：等价于 ``aisentinel hook pre-tool``。

供 WorkBuddy / Claude Code / CodeBuddy 的 PreToolUse Hook 直接调用：
从 stdin 读 JSON，退出码 0=放行、2=拦截。轻量打包（不含 tkinter / 托盘依赖），
启动比完整版 exe 快很多。
"""

import sys

from aisentinel.cli import main

if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        raise SystemExit(main(["hook", "pre-tool"]))
    if args[0].startswith("-"):
        raise SystemExit(main(args))
    raise SystemExit(main(args))
