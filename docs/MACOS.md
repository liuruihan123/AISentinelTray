# 在 macOS 上运行与测试 AISentinel

macOS 与 Windows 共用同一套代码。Windows 提供打包好的 `.exe`，macOS 目前以**源码 + 虚拟环境**方式运行（PyInstaller 不能跨平台构建，`.app`/签名留待后续）。

## 1. 环境要求

- macOS 12 及以上（Intel / Apple Silicon 均可）
- Python 3.9–3.13，**必须带 tkinter**：
  - 推荐 [python.org 官方安装包](https://www.python.org/downloads/macos/)（自带 Tk 8.6，框架版 Python，Tk 在 macOS 上最稳）；
  - Homebrew Python 默认不带 Tk：`brew install python-tk@3.<版本>`（如 `python-tk@3.12`）。
- 首次安装依赖需要联网（`pynput`、`pystray`、`Pillow` 以及 macOS 需要的 `pyobjc-framework-*` 会自动安装）。
- 终端需授予**辅助功能**权限（全局热键依赖它），见第 3 节。

> 如果下载的是源码压缩包（zip），先解压，并把整个 `aisentinel` 目录放在任意位置（不要只拷单个文件）。

## 2. 一键安装

在项目根目录执行：

```bash
bash scripts/macos/install.sh
```

脚本会：自动寻找带 `tkinter` 的 Python 3.9+（系统自带的 `/usr/bin/python3` 通常没有 tkinter，会跳过）→ 创建 `.venv` → 安装 `-e '.[dev]'`（含 pytest / ruff）。也可手动指定解释器：

```bash
AISENTINEL_PYTHON=/Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 bash scripts/macos/install.sh
```

之后所有命令都用 `.venv/bin/python`（或先 `source .venv/bin/activate` 后直接敲 `aisentinel`）。

> 从浏览器下载的 zip 可能带隔离属性。若双击 `AISentinel.command` 时提示“无法打开 / 来自身份不明的开发者”，在访达里右键 → 打开，或执行：
> `xattr -dr com.apple.quarantine /path/to/aisentinel`

## 3. 授权（必须，否则热键不工作）

1. 打开 **系统设置 → 隐私与安全性 → 辅助功能**，勾选你用来启动 AISentinel 的终端（如「终端 / Terminal」或 iTerm），然后**完全退出并重开终端**。
2. 首次弹出通知时，在通知提示或 **系统设置 → 通知** 中允许通知。
3. 验证：

```bash
.venv/bin/python -m aisentinel doctor
```

看到 `辅助功能 : 已授权`、`通知通道 : macOS 通知中心`、`图形设置 : 可用（tkinter）` 即正常。

> 由 LaunchAgent（开机自启）拉起监听时，进程不再继承终端的权限，macOS 会把它当成独立程序：需要把所用的 Python（如 `Python.app`，位于 `/Library/Frameworks/Python.framework/Versions/3.x/Resources/Python.app`）也加入辅助功能列表。若未授权，监听启动时会直接报错并写入 `~/.aisentinel/logs/listener.log`，不会假装在运行。

## 4. 启动与验证

```bash
# 环境与链路自检
.venv/bin/python -m aisentinel doctor
.venv/bin/python -m aisentinel selfcheck     # 五链路：拦截/活动/日志/通知/热键

# 托盘（原生菜单）：启动时自动拉起后台监听
.venv/bin/python -m aisentinel tray
# 或者直接双击项目根目录的 AISentinel.command

# 图形设置窗口 / 活动记录窗口（自绘 Tk 界面，跟随系统深浅色）
.venv/bin/python -m aisentinel settings
.venv/bin/python -m aisentinel settings --logs

# 模拟 AI 代理（另开一个终端）
.venv/bin/python examples/demo_agent.py

# CLI 急停
.venv/bin/python -m aisentinel status
.venv/bin/python -m aisentinel pause
.venv/bin/python -m aisentinel resume
.venv/bin/python -m aisentinel lock
.venv/bin/python -m aisentinel unlock
.venv/bin/python -m aisentinel log

# 权限与敏感信息拦截策略（与设置窗口「权限与拦截」页等价）
.venv/bin/python -m aisentinel policy show

# AI 代理进程识别与自动冻结（WorkBuddy / OpenAI Skydive·ChatGPT / Claude / Cursor…）
.venv/bin/python -m aisentinel agents
.venv/bin/python -m aisentinel config set watch_agents true   # 可选：暂停/锁定时连带冻结它们
```

手动验证建议顺序：

1. `aisentinel tray` 后菜单栏出现彩色圆形图标（绿=运行中）。
2. 按 `Ctrl+Shift+P`（默认热键；也可设为 `<cmd>+<shift>+p`）：图标变黄、收到系统通知、`aisentinel status` 为 paused；再按恢复。连按两次进入 locked，需在托盘菜单或 `unlock` 解锁。
3. 托盘菜单里打开「设置…」「查看 AI 活动记录」：应看到自绘圆角卡片界面，系统为深色模式时自动使用深色配色（可用 `AISENTINEL_THEME=light` 或 `dark` 强制）。
4. 在设置窗口「文件保护」页添加一条保护路径（如 `~/Documents`，处理选「暂停 AI」）→ 保存并应用 → 用 `aisentinel rules test file.write "写入 ~/Documents/a.txt"` 验证命中。
5. 在设置窗口「权限与拦截」页试试：把「执行终端命令」点成「暂停 AI」，把「个人文档与相册」（已命中自己的目录时）切处理方式 → 保存并应用；用 `aisentinel policy show` 与 `aisentinel rules test shell.exec "git status"` 确认 `[pause] 权限：执行终端命令`；测完点「恢复默认」再保存。
6. `aisentinel start` / `stop`，`aisentinel autostart install` / `status` / `uninstall`；`autostart install` 会写 `~/Library/LaunchAgents/com.aisentinel.listener.plist`（`RunAtLoad` + `LimitLoadToSessionType=Aqua`，不设 `KeepAlive`，所以 `stop` 可以真正停掉）。
7. **Hook 桥接（WorkBuddy / Claude Code）**：在 `~/.workbuddy/settings.json` 或 `~/.claude/settings.json` 的 `hooks.PreToolUse` 里加入 `{"type":"command","command":"/你的路径/.venv/bin/python -m aisentinel hook pre-tool","timeout":10}`（`matcher` 用 `.*`，保留原文件其它键；详见 README 对应章节）。改完开新任务/重启客户端，再让 AI 读 `~/.ssh/id_rsa` 应看到「AISentinel 已拦截」；也可直接自测：
   `echo '{"hook_event_name":"PreToolUse","tool_name":"Read","tool_input":{"file_path":"/Users/me/.ssh/id_rsa"}}' | .venv/bin/python -m aisentinel hook pre-tool; echo $?`（预期输出拦截原因，退出码 2）。
8. **OpenAI Skydive / ChatGPT 桌面端**：这类桌面代理没有公开 Hook 接口，只能进程级：`aisentinel config set watch_agents true` 后暂停/锁定会冻结 ChatGPT（含 Skydive）进程、恢复/解锁解冻；先用 `aisentinel agents` 确认识别到 `ChatGPT` / `Skydive` 进程。整应用冻结期间界面无响应属于预期，恢复后继续；该流程在 macOS 尚未真机验证。

## 5. macOS 上的界面差异

| 功能 | Windows | macOS（当前） |
|---|---|---|
| 托盘 | 自绘圆角面板（左右键） | **原生菜单**（暂停/恢复、锁定、解锁、开机自启、设置、活动记录、数据目录、退出托盘） |
| 通知 | AISentinel 自绘通知卡片 | 系统通知中心（`osascript display notification`，通知来源可能显示为“脚本编辑器”） |
| 设置窗 / 活动记录窗 | 同一套 Tk 自绘界面 | 同一套 Tk 自绘界面（深浅色自动跟随，`defaults read -g AppleInterfaceStyle`） |
| 单实例 / 自启 / 强制挂起 | Run 键 / `NtSuspendProcess` | `flock` 锁 / LaunchAgent / `SIGSTOP`·`SIGCONT` |

## 6. 运行测试

```bash
.venv/bin/python -m pytest            # 预期全部通过（界面用例需要 tkinter）
.venv/bin/python -m ruff check .
```

## 7. 故障排查

| 现象 | 处理 |
|---|---|
| `aisentinel doctor` 显示「辅助功能 : 未授权」或监听启动报“无法启动全局热键监听” | 在 系统设置 → 隐私与安全性 → 辅助功能 中勾选终端（或对应的 Python），重开终端/重启托盘。LaunchAgent 后台运行时需单独勾选 Python。 |
| 热键无反应但 `status` 显示监听运行中 | 看 `~/.aisentinel/logs/listener.log`；确认热键未被系统或其他 App 占用（系统设置 → 键盘 → 键盘快捷键）；换一个组合键：`aisentinel config set hotkey '<cmd>+<shift>+p'`，然后 `stop` 再 `start` 或重启托盘。 |
| 看不到托盘图标 | 确认 `aisentinel tray` 的终端没有报错（`AISentinel 托盘运行失败：...`）；缺少 pyobjc 时执行 `.venv/bin/python -m pip install pystray pillow` 重新拉依赖。 |
| 设置窗口提示缺 tkinter | 使用了不带 Tk 的 Python（常见于 Homebrew）：装 `python-tk@<版本>` 或改用 python.org 官方 Python，删除 `.venv` 后重跑 `install.sh`。 |
| 收不到通知 | 系统设置 → 通知 中允许对应应用；或先用 `aisentinel selfcheck` 看通知链路是否通过。 |
| `AISentinel.command` 双击没反应/提示无法打开 | 右键 → 打开；或执行 `xattr -dr com.apple.quarantine <解压目录>`；也可直接在终端 `bash scripts/macos/install.sh` 再启动。 |
| 开机自启后热键不生效 | 见第 3 节：LaunchAgent 拉起的进程需要单独授权 Python；排查完可先 `aisentinel autostart uninstall`，用终端运行托盘确认功能正常后再启用自启。 |

## 8. 尚未在 macOS 真机验证的部分

本仓库的 Windows 环境已通过全部自动测试与冻结版端到端验证；macOS 路径已完成代码审查与针对性修复（辅助功能权限检测与报错、滚轮、LaunchAgent、pystray 主循环、窗口置前），但仍需在真机跑一遍上面第 4 节流程确认：

- pystray「原生菜单」的显示与动态更新（状态变化后菜单项文案/可用性刷新）；
- Tk 自绘界面在 macOS 上的字体（PingFang SC）、间距与深色模式观感；
- `osascript` 通知的显示名称与权限；
- LaunchAgent 开机自启的权限行为与 `stop` 停止效果；
- 以后在 Mac 上用 PyInstaller 构建 `.app`/可执行文件并签名、公证（需 Apple Developer ID）；
- Hook 桥接在 macOS 客户端的实际生效情况（WorkBuddy / Claude Code 新版是否读取用户级 `settings.json` 的 `hooks`），以及 `watch_agents` 冻结 ChatGPT / Skydive 进程的实际表现。
