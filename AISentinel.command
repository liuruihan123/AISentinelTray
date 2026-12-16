#!/bin/bash
# macOS 双击启动 AISentinel 托盘。
#
# 用法：在访达里双击本文件（首次运行会自动执行 scripts/macos/install.sh）。
# 关闭终端窗口或按 Ctrl+C 只会退出托盘；后台监听进程独立运行，继续保护。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

if [ ! -x .venv/bin/python ]; then
  bash scripts/macos/install.sh
fi

echo "AISentinel 托盘启动中……"
echo "提示：首次使用请在 系统设置 > 隐私与安全性 > 辅助功能 中勾选“终端”，再重启托盘。"
echo "      关闭本终端窗口只会退出托盘，后台监听会继续运行。"
echo
exec .venv/bin/python -m aisentinel tray
