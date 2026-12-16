#!/usr/bin/env python3
"""演示：AI 代理如何尊重 AISentinel 的暂停状态并写清晰的活动日志。

先在另一个终端启动监听：python -m aisentinel start（后台）或 run（前台）
然后运行本脚本，按 Ctrl+Shift+P 暂停/恢复，观察动作被拦截；
再执行 python -m aisentinel log 查看"AI 干了什么"。
"""

from __future__ import annotations

import contextlib
import sys
import time
from pathlib import Path

# 允许直接 `python examples/demo_agent.py` 运行，无需先 pip install -e .
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aisentinel.guard import LockedError, PausedError, PolicyBlocked, check

ACTIONS = [
    ("mouse.click", "点击 (120, 340)"),
    ("file.write", "写入 ~/notes.md"),
    ("shell.exec", "执行 git push"),
    ("keyboard.type", "输入 'hello world'"),
]

ACTIONS_LABELS = {
    "mouse.click": "鼠标点击",
    "file.write": "写入文件",
    "shell.exec": "执行命令",
    "keyboard.type": "键盘输入",
}


def main() -> None:
    """循环模拟 AI 代理执行原子动作。"""
    print("模拟 AI 代理启动，每 1.5s 执行一个动作；按热键暂停试试\n", flush=True)
    for i in range(1000):
        action, desc = ACTIONS[i % len(ACTIONS)]
        try:
            check(action, detail=desc)  # 关键：每个原子动作前检查一次
        except (PausedError, LockedError, PolicyBlocked) as exc:
            # 用 ASCII 标记，避免 Windows 旧控制台（cp936）编码失败
            print(f"  [BLOCKED] {ACTIONS_LABELS[action]}: {desc} -> {exc}", flush=True)
            time.sleep(1.0)
            continue

        print(f"  [RUN] {ACTIONS_LABELS[action]}: {desc}", flush=True)
        time.sleep(1.5)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        main()
