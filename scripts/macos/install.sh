#!/bin/bash
# AISentinel macOS 一键安装 / 更新脚本
#
# 在项目根目录创建 .venv 虚拟环境并安装 AISentinel 与测试依赖，不改动系统 Python。
# 用法： bash scripts/macos/install.sh
# 可用环境变量 AISENTINEL_PYTHON 指定解释器，例如 AISENTINEL_PYTHON=/usr/local/bin/python3.12
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

# 自动寻找带 tkinter 的 Python 3.9+（系统自带的 /usr/bin/python3 通常没有 tkinter，
# 这里会跳过它继续找 python.org / Homebrew 的版本；也可用 AISENTINEL_PYTHON 直接指定）
PY="${AISENTINEL_PYTHON:-}"
if [ -z "$PY" ]; then
  for cand in python3 python3.13 python3.12 python3.11 python3.10 \
              /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
              /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    if command -v "$cand" >/dev/null 2>&1 || [ -x "$cand" ]; then
      if "$cand" -c 'import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
        PY="$cand"
        break
      fi
    fi
  done
fi

if [ -z "$PY" ]; then
  echo "[错误] 没有找到可用的 Python 3.9+（要求带 tkinter）。"
  echo "       请安装 python.org 官方安装包（自带 tkinter）："
  echo "         https://www.python.org/downloads/macos/"
  echo "       或 Homebrew：brew install python@3.12 python-tk@3.12"
  echo "       也可手动指定：AISENTINEL_PYTHON=/path/to/python3.12 bash scripts/macos/install.sh"
  exit 1
fi

if ! command -v "$PY" >/dev/null 2>&1; then
  if [ ! -x "$PY" ]; then
    echo "[错误] AISENTINEL_PYTHON 指定的解释器不存在或不可执行：$PY"
    exit 1
  fi
fi

"$PY" - <<'PYEOF'
import sys

print(f"Python  : {sys.version.split()[0]}  ({sys.executable})")
if sys.version_info < (3, 9):
    raise SystemExit("[错误] 需要 Python 3.9 及以上版本")
import tkinter  # noqa: F401

print(f"tkinter : OK (Tk {tkinter.TkVersion})")
PYEOF

if [ ! -x .venv/bin/python ]; then
  echo "-> 创建虚拟环境 .venv ..."
  "$PY" -m venv .venv
fi

echo "-> 安装依赖与 AISentinel（含测试依赖）..."
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -e '.[dev]'

echo
echo "[完成] 安装位置：$ROOT/.venv"
echo
echo "下一步："
echo "  .venv/bin/python -m aisentinel doctor        # 环境自检（含辅助功能权限检查）"
echo "  .venv/bin/python -m aisentinel selfcheck     # 五链路自检"
echo "  .venv/bin/python -m aisentinel tray          # 启动托盘（自动拉起后台监听）"
echo "  .venv/bin/python -m aisentinel settings      # 图形设置窗口"
echo "  .venv/bin/python -m pytest                   # 运行全部测试"
echo
echo "首次使用前请先授权："
echo "  系统设置 > 隐私与安全性 > 辅助功能 -> 勾选你的终端（终端 / iTerm 等），然后重开终端。"
echo "  若在系统设置弹窗中看到 Python 请求权限，也请勾选。"
