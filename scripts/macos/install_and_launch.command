#!/bin/bash
# AISentinel macOS 二进制包：首次使用双击本文件。
#
# 若提示“无法打开 / 来自身份不明的开发者”，先在终端执行：
#   xattr -dr com.apple.quarantine "/path/to/AISentinel-0.7.0-macos-arm64"
#   bash "/path/to/AISentinel-0.7.0-macos-arm64/安装并启动.command"
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

# 清除浏览器下载带来的隔离属性（失败不影响后续步骤）
xattr -dr com.apple.quarantine "$DIR" 2>/dev/null || true
chmod +x bin/AISentinel bin/AISentinelHook 2>/dev/null || true

echo "== 1/3 注册 WorkBuddy / Claude Code / CodeBuddy 拦截 Hook =="
./bin/AISentinel hook install || true

echo
echo "== 2/3 环境自检 =="
./bin/AISentinel doctor || true

echo
echo "== 3/3 启动托盘 =="
open "$DIR/AISentinel.app"
echo
echo "托盘已启动（菜单栏会出现 AISentinel 图标）。"
echo "首次使用请在：系统设置 > 隐私与安全性 > 辅助功能 中勾选 AISentinel，"
echo "授权后右键菜单栏图标选择“退出托盘”，再重新双击 AISentinel.app。"
