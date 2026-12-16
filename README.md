# AISentinel

> 给 AI 桌面代理装一个"急停按钮"，并且清楚记录它到底在电脑上干了什么。

轻量、零后端的本地安全监控：按全局热键即可暂停/锁定 AI 代理的自动操作，弹出**带品牌与状态色图标的 AISentinel 通知卡片**；**自绘托盘面板**一眼看清当前状态并一键开关；**活动日志**用彩色中文时间线展示 AI 做了什么；**图形设置窗口**采用跟随系统深浅色的现代界面（固定状态卡 + 四个页签 + 圆角卡片、拨动开关、细滚动条），让普通用户自己管理**AI 权限**（AI 能不能读文件、跑命令、控制键鼠、看屏幕……）、**具体拦截什么电脑信息**（密钥凭据、浏览器密码、聊天邮件、钱包、个人文档、摄像头麦克风、危险系统命令）、受保护文件路径、后台与开机自启、强制挂起；**规则引擎 + 权限与拦截策略**按“AI 能做什么 / 碰哪些敏感信息”拦截高风险动作；**L1 强制挂起**可冻结不配合的进程；**WorkBuddy / Claude Code / CodeBuddy Hook 桥接**让它们的每一次读写文件、执行命令都先经过 AISentinel 判定；**AI 代理进程自动识别与冻结**覆盖 WorkBuddy、OpenAI ChatGPT·Skydive、Claude、Cursor 等，不配合的桌面代理也能立刻停住。

macOS 与 Windows 为一级支持（同一套代码），Linux 已实现通知/热键/自启但未实测。

## 功能总览

| 能力 | 说明 |
|---|---|
| 全局热键急停 | `Ctrl+Shift+P` 单击暂停/恢复，连按两次锁定（锁定后热键失效，需托盘菜单或 CLI 解锁） |
| 系统托盘 | `AISentinelTray.exe`（或 `aisentinel tray`）：绿=运行中、黄=已暂停、红=已锁定；左右键都弹出**自绘面板**（状态徽标 + 暂停/恢复主按钮 + 锁定/解锁 + 开机自启开关 + 设置/活动记录/数据目录/退出） |
| 图形设置窗口 | `aisentinel settings`：现代自绘界面（跟随系统深浅色）：顶部固定状态卡（任何页签可一键暂停/锁定/解锁）+ 四个页签（基础 / 权限与拦截 / 文件保护 / 后台与高级）；拨动开关、细滚动条、固定底部操作栏；编辑热键、双击锁定、记录开关、规则总开关、**AI 权限与保护项**、**受保护文件列表**、开机自启、L1 目标进程、**自动冻结 AI 代理进程**；保存后自动重启监听生效 |
| AI 权限与拦截策略 | 设置窗口「权限与拦截」页两张卡片，逐项点击彩色按钮切换 **允许 / 仅警告 / 询问用户 / 拦截 / 暂停 AI / 锁定 AI**（「询问用户」= 拦截并弹确认卡片，用户点「允许继续」则 AI 继续执行本次操作）：**AI 权限控制**（12 类能力：读取/写入/删除文件、执行终端命令、控制鼠标、控制键盘、查看屏幕/截屏、读写剪贴板、浏览器操作、网络访问/上传、启动/切换应用、修改系统设置；默认全部允许）；**敏感信息与危险操作**（7 个内置保护项：密钥与登录凭据、浏览器保存的密码与 Cookie、聊天与邮件记录、加密钱包与助记词、个人文档与相册、摄像头/麦克风/录音、磁盘/关机/系统修改；默认按风险启用）；存 `~/.aisentinel/policy.json`，也可 `aisentinel policy show/set/reset` |
| WorkBuddy / Claude Code Hook 桥接 | **PreToolUse Hook**：WorkBuddy、Claude Code、CodeBuddy 每次工具调用前把工具名与入参交给 AISentinel 判定（`Bash`→`shell.exec`、`Read`→`file.read`、`Write/Edit`→`file.write`、`Glob/Grep`→`file.search`、`WebFetch`→`network.fetch`、`mcp__browser__*`/`mcp__playwright__*`→`browser.*`（受「浏览器操作」权限控制）、其它 `mcp__*`→`mcp.*`）；命中拦截返回退出码 2 直接阻止执行，暂停/锁定状态下所有工具调用一并阻止；活动日志记录每个工具动作。命令：`aisentinel hook pre-tool`，或轻量 `AISentinelHook.exe` |
| AI 代理进程自动识别 | `aisentinel agents` 列出运行中的 WorkBuddy、OpenAI ChatGPT·Skydive、Claude / Claude Code、Codex、Cursor、Windsurf、Trae、OpenHands、browser-use、Aider、Gemini CLI；打开 `watch_agents` 后暂停/锁定会连带冻结这些进程，暂停期间新启动的代理也会被补冻（`doctor` 同步显示） |
| 后台常驻 + 开机自启 | `start` 后台运行（不占终端），重复启动有单实例保护；`autostart install` 注册登录自启（Windows Run 键 / macOS LaunchAgent / Linux systemd user），也可直接在设置窗口或托盘里勾选。**Windows 冻结版自启的是托盘程序**：登录后右下角直接出现图标，并自动拉起后台监听，单击图标即可暂停/恢复，不会再出现"自启后没图标、暂停后找不到恢复入口"的情况 |
| 系统通知 | Windows：AISentinel 自绘通知卡片（深/浅色自适应、状态色图标、右下角堆叠、淡入淡出，不抢焦点）；macOS `osascript`、Linux `notify-send`；缺 tkinter 时 Windows 回退 PowerShell 气泡，再失败降级终端输出 |
| 界面主题 | 窗口/面板/通知统一调色板（`theme.py`）：自动读取系统深色模式（可用 `AISENTINEL_THEME=light\|dark` 强制），圆角卡片、按钮、开关、徽标、细滚动条全部自绘，摆脱 ttk 的 Win7 灰色默认外观 |
| 清晰活动日志 | 一条动作一行中文时间线：时间 / 状态 / 动作类型 / 详情 / 原因；`aisentinel log` 或设置窗口“查看活动记录”可读 |
| 文件保护 + 规则引擎 | 设置窗口「文件保护」卡片可视化维护受保护路径（按平台内置系统目录、用户目录删除、`~/.ssh`）：每条可选操作范围（全部/删除/写入/读取）与处理方式（暂停 AI / 拦截 / 锁定 AI / 仅警告）；另有 3 条内置默认规则（删根目录、改系统关键目录、删用户目录）、7 个安全保护项（见上）与自定义 JSON 正则规则 |
| L1 强制挂起 + AI 代理自动冻结 | 配置 `target_processes`，或在设置窗口 / `aisentinel config set watch_agents true` 打开自动冻结：暂停/锁定冻结检测到的 AI 代理进程（Windows `NtSuspendProcess` / macOS·Linux `SIGSTOP`），恢复时解冻；暂停期间每 2 秒补冻新启动的代理；永不冻结本工具自身与承载它的祖先进程（终端 / IDE / WorkBuddy） |
| 可分发程序 | Windows：PyInstaller 产出控制台版 `AISentinel.exe`、无窗口版 `AISentinelw.exe`、托盘版 `AISentinelTray.exe`，以及轻量 Hook 版 `AISentinelHook.exe`（约 9MB，无 tkinter/托盘依赖）。macOS：GitHub Actions 在 macOS runner 上构建 `AISentinel-<版本>-macos-arm64.zip` / `macos-x86_64.zip`（含 `AISentinel.app`、`bin/AISentinel`、`bin/AISentinelHook`、`安装并启动.command`）并挂到 Release |
| 自检 | `doctor` 环境检查 + `selfcheck` 五链路自动验证（拦截/活动/日志/通知/热键） |

## 快速开始

### 方式一：用打包好的 Windows exe（普通用户）

`dist/` 下是四个单文件程序；完整版三件套**请放在同一个目录**（托盘版/控制台版需要能找到同目录的 `AISentinelw.exe`），`AISentinelHook.exe` 放任意位置即可（Hook 配置里写绝对路径）：

- `AISentinelTray.exe` —— **托盘版**，双击即启动托盘并自动确保后台监听运行（推荐普通用户）
- `AISentinel.exe` —— 控制台版，敲命令用（状态、日志、配置、自检、开机自启）
- `AISentinelw.exe` —— 无窗口版，托盘/监听进程在后台自动选用（Windows 开机自启优先用托盘版，以便右下角有图标）
- `AISentinelHook.exe` —— **Hook 桥接器**（约 9MB，无 tkinter/托盘依赖），供 WorkBuddy / Claude Code / CodeBuddy 的 PreToolUse Hook 调用；放任意目录并在 Hook 配置中写绝对路径

```powershell
# 推荐：直接双击 AISentinelTray.exe；或在终端：
.\AISentinelTray.exe                       # 托盘 + 自动拉起后台监听
.\AISentinelTray.exe settings              # 打开图形设置窗口

.\AISentinel.exe selfcheck                 # 五链路自检
.\AISentinel.exe config show               # 查看当前配置
.\AISentinel.exe log                       # 看 AI 干了什么
.\AISentinel.exe agents                    # 看当前运行着哪些 AI 代理进程（WorkBuddy / Skydive / Claude…）
.\AISentinel.exe autostart install         # 开机自动后台启动（也可在托盘/设置里勾选）
.\AISentinel.exe autostart uninstall
.\AISentinel.exe stop                      # 停止后台监听（不改变 AI 状态）
.\AISentinel.exe quit                      # 彻底退出：恢复 AI 状态 + 停止后台监听
```

托盘面板（左键或右键图标都会弹出；点击面板外 / Esc 收起）：
- 顶部：状态图标 + 品牌 + 状态徽标（运行中 / 已暂停 / 已锁定）+ 后台监听 PID
- `暂停 AI / 恢复 AI` 主按钮，`锁定 AI`、`解锁 AI`
- `开机自启` 行内拨动开关
- `设置…`、`查看 AI 活动记录`、`打开数据目录`
- `彻底退出`（关闭界面 + 停止后台，恢复 AI 到运行状态）—— 想完全关闭程序选这个
- `退出托盘`（仅关界面，后台保护继续运行）—— 托盘只是界面壳，退出不会停掉监听

> 托盘、设置窗与通知卡片都是自绘圆角窗口，并自动跟随 Windows 深色模式（深色标题栏 + 深色卡片）。

> **关于托盘图标的显示方式**：源码运行时（有 tkinter）用自绘圆角面板，更美观；**打包后的 `AISentinelTray.exe` 默认用系统原生托盘菜单**——因为 PyInstaller 冻结环境里自绘托盘的后台线程缺少 COM 初始化，图标可能不显示（点了没反应、看不到图标）。原生菜单同样带「恢复 AI / 锁定 / 解锁 / 开机自启 / 设置」全部操作，图标稳定显示在右下角。如需在打包版强制自绘，设环境变量 `AISENTINEL_TRAY_POPUP=1` 再启动（仅在图标能正常显示时建议开启）。

> exe 尚未进行代码签名，首次运行 Windows SmartScreen 可能提示“未知发布者”，点“更多信息 → 仍要运行”即可；签名方案见 [docs/SIGNING.md](docs/SIGNING.md)。

### 方式二：Python 安装（开发者 / 集成代理）

```bash
pip install -e .                # 依赖：pynput、pystray、Pillow；图形设置另需 tkinter
aisentinel doctor               # 环境检查（会报告托盘依赖与 tkinter 是否可用）
aisentinel selfcheck            # 五链路自检（5/5 通过）
aisentinel tray                 # 托盘（自动拉起后台监听）
aisentinel settings             # 图形设置窗口（当前 Python 需带 tkinter）
aisentinel start                # 后台监听（或用 run 前台）
python examples/demo_agent.py   # 模拟 AI 代理
aisentinel log                  # 查看清晰活动日志
```

> 也可以不安装，直接在项目目录用 `python -m aisentinel ...`。
> 精简版 Python 可能不带 tkinter（`aisentinel doctor` 会提示）；此时用 `aisentinel config show/set` 管理配置，或改用带 tkinter 的官方 Python。

### 方式三：macOS（二进制包或源码运行）

**直接下载二进制包（推荐，无需 Python）**：到 [Releases](https://github.com/liuruihan123/AISentinelTray/releases) 下载 `AISentinel-0.7.3-macos-arm64.zip`（Apple Silicon）或 `AISentinel-0.7.3-macos-x86_64.zip`（Intel）；解压后**右键 → 打开** `安装并启动.command`（若被 Gatekeeper 拦下：`xattr -dr com.apple.quarantine <解压目录>` 后再运行）。脚本会注册 WorkBuddy / Claude Code Hook、跑自检并打开 `AISentinel.app`；首次需要在 系统设置 → 隐私与安全性 → 辅助功能 勾选 **AISentinel**。详细说明与排查看 [docs/MACOS.md](docs/MACOS.md)。

也可以继续用源码 + 虚拟环境运行：

```bash
bash scripts/macos/install.sh              # 检查 python3 + tkinter，创建 .venv 并安装依赖
.venv/bin/python -m aisentinel doctor      # 环境自检（会检查辅助功能权限）
.venv/bin/python -m aisentinel selfcheck   # 五链路自检
.venv/bin/python -m aisentinel tray        # 启动托盘（或双击访达里的 AISentinel.command）
.venv/bin/python -m aisentinel settings    # 图形设置窗口
```

> 首次使用前到 **系统设置 → 隐私与安全性 → 辅助功能** 勾选终端并重开终端；由 LaunchAgent（开机自启）拉起的监听需要单独为所用的 Python 授权。未授权时监听会直接报错并写明原因，不会假装在运行。

## 核心设计

```
┌─────────────────────┐   全局热键 Ctrl+Shift+P
│  AISentinel 监听进程 │ ─────────────────────┐
│  (pynput + 单实例锁) │                        ▼
└─────────┬───────────┘               ┌──────────────────────────┐
          │ 原子写                     │ ~/.aisentinel/           │
          └──────────────────────────►│  state.json  状态文件     │
                                      │  config.json  配置        │
                                      │  rules.json   文件保护+规则│
                                      │  policy.json  权限+保护项  │
                                      │  logs/events-*.jsonl     │
                                      │  logs/activity-*.jsonl   │
                                      └──────────┬───────────────┘
          ┌──────────────────────────────────────┘
          │ 每个原子动作前 check(action, detail=...)
┌─────────▼───────────┐   1. 策略评估：文件保护 → 规则 → 保护项 → 权限
│  AI 代理            │      （block/pause/lock/warn）
│  (Cursor/Claude/自研)│   2. 读状态：paused/locked → 抛异常拦截
└─────────────────────┘

  托盘/设置窗（独立 UI 进程）──读状态文件、调 Controller──► 不承载监听逻辑
```

三种状态：

| 状态 | 含义 | 恢复方式 |
|---|---|---|
| `running` | AI 可正常操作 | — |
| `paused` | 已暂停 | 再按一次热键，或 `aisentinel resume`，或托盘/设置窗点“恢复” |
| `locked` | 已锁定，热键失效 | **必须** `aisentinel unlock`，或在托盘面板/设置窗点“解锁” |

单击热键在 `running` / `paused` 间切换；双击进入 `locked`。锁定后热键与单击操作无效，只有解锁菜单/CLI 才能解除。

> **被拦了想让 AI 继续？先看右下角通知的标题：**
> - **「AI 已暂停 / 已锁定」**：这是全局急停，所有操作都被挡下，**故意不弹「允许继续」按钮**。要继续就先恢复：按热键 `Ctrl+Shift+P`（锁定无效）、点右下角托盘图标选「恢复 AI / 解锁 AI」，或执行 `aisentinel resume` / `aisentinel unlock`。找不到图标时先双击 `AISentinelTray.exe` 把托盘打开。
> - **「需要你确认」**（`ask` 询问用户）：这一步弹的是确认卡片，点 **「允许继续」** 就放行本次、AI 接着干，点「拦截」或超时则阻止。
> - **「已拦截 AI 操作」**（`block`）：硬拦截，不改状态，没有继续按钮；确实想放行就在设置里把该项改成「询问用户」。
>
> 暂停 / 锁定时 AISentinel 会弹一条**带恢复方法的桌面通知**（8 秒内合并，不刷屏），并在阻止原因里写明怎么恢复，不会让你"被拦了却不知道往哪点"。

**什么时候会暂停 / 制止 AI？**

| 触发 | 结果 |
|---|---|
| 单击全局热键、托盘面板“暂停 AI”、设置窗口“暂停 AI”、`aisentinel pause` | 暂停（后续 `check()` 动作被拦截） |
| 连按两次热键、托盘面板/设置窗口“锁定 AI”、`aisentinel lock` | 锁定（需显式解锁） |
| AI 上报的动作命中**文件保护**、高级规则或保护项中 `effect=pause` 的项 | 自动暂停并拦截本次动作（状态原因显示“规则引擎”） |
| 命中 `effect=lock` 的项（如格式化磁盘、访问加密钱包） | 自动锁定并拦截本次动作 |
| 命中 `effect=block` 的项（如 `rm -rf /`、读取 `~/.ssh`） | 只拦截本次动作，不改变暂停状态 |
| 命中 `effect=warn` 的项（如读写个人文档） | 放行，但活动日志标记“已执行·警告” |
| AI 上报的动作类别命中了「AI 权限控制」里设为暂停/锁定/拦截/警告的权限 | 按设置执行（如把“执行终端命令”设为暂停 AI，则任何 `shell.*` 动作都会暂停并拦截） |

判定顺序（命中第一条即返回）：**文件保护路径 → 高级正则规则 → 敏感信息/危险操作保护项 → AI 权限类别**，所以精确路径/自定义规则优先于保护项，保护项又优先于动作大类的权限兜底。

默认受保护路径（首次安装、`rules.json` 不存在时生效；设置窗口可改）：
Windows 为 `C:\Windows`、`C:\Program Files`、`C:\Users`（仅删除）、`~/.ssh`；macOS 为 `/System`、`/Library`、`/Users`（仅删除）、`~/.ssh`；Linux 为 `/etc`、`/usr`、`/boot`、`/home`（仅删除）、`~/.ssh`。
默认保护项（`policy.json` 不存在时生效；设置窗口「权限与拦截」可改）：密钥与登录凭据=拦截、加密钱包与助记词=锁定、浏览器密码与 Cookie=询问用户、聊天与邮件=询问用户、摄像头/麦克风/录音=询问用户、磁盘/关机/系统修改=询问用户、个人文档与相册=仅警告；AI 权限默认全部允许。
文件保护/权限/保护项只对代理通过 `check()/guarded()/@guard` 上报的动作名与 `detail` 文本生效（`file.read/write/delete`、`shell.exec`、`camera.*` 等），**不是操作系统级的文件驱动/权限弹窗拦截/实时监控**；不调用 `check()` 的代理请配合 L1 强制挂起。

## 托盘与图形设置

- **托盘是 UI 壳，不是监听进程**：托盘进程只读状态文件、调用 `Controller`，关掉托盘/设置窗不影响后台监听与保护；启动托盘时若监听没在跑会自动拉起（`start_background(quiet=True)`）。
- **自绘托盘面板**：Windows 上拦截托盘图标的左右键（子类化 pystray 的 `_on_notify`），弹出 Tk 自绘面板而不是系统默认菜单；Tk 不可用或非 Windows 时自动回退原生托盘菜单。面板窗口置顶、不抢焦点以外的前台窗口，失焦/按 Esc 即收起。
- **自绘通知卡片**：`aisentinel.toast` 把通知请求写入 `~/.aisentinel/runtime/toast/`，由独立无窗口宿主进程（隐藏子命令 `notify-host`，单实例锁 `.toast.lock`）在右下角堆叠显示；宿主空闲 12 秒后自动退出。CLI 短命令退出后通知仍然可见，后台监听与托盘发出的通知共用这一条通道。卡片按标题自动选状态色（暂停=黄、锁定=红、恢复/解锁=绿），不会抢走 AI 应用的焦点。
- **单实例**：托盘持有 `~/.aisentinel/.tray.lock`，重复启动会直接退出；设置窗口持有 `.settings.lock`，避免打开多份。
- **设置窗口**：跟随系统深浅色的自绘界面：顶部固定状态卡（任何页签都能一键暂停/锁定/解锁，并显示“何时暂停 AI”说明）+ 四个页签（**基础** / **权限与拦截** / **文件保护** / **后台与高级**）+ 固定底部操作栏；“保存并应用”会校验并原子写入 `config.json`、`rules.json` 的 `protected_paths`、`policy.json` 的 `capabilities/presets` → 若开机自启勾选状态变化则调用 `autostart.install/uninstall` → 若后台监听正在运行则重启监听以应用新热键/设置（权限/保护项策略按文件 mtime 实时读取，保存即对后续动作生效）。
- **权限与拦截卡片**：「AI 权限控制」12 项 + 「敏感信息与危险操作」7 项，双列排布；每行点击右侧按钮循环切换 允许 → 仅警告 → 询问用户 → 拦截 → 暂停 AI → 锁定 AI，并用中性/浅靛蓝/实心靛蓝/浅红/琥珀/实心红语义配色区分严重程度；每张卡片可“恢复默认”。详见下文“权限与拦截（AI 权限与敏感信息保护）”。
- **文件保护卡片**：列出受保护路径，每行可改路径、循环切换“范围：全部操作/删除/写入/读取”和“处理：询问用户/暂停 AI/拦截/锁定 AI/仅警告”；支持“+ 添加保护路径”“移除”“恢复默认列表”；点“保存并应用”落盘到 `~/.aisentinel/rules.json` 的 `protected_paths`（保留已有的 `rules` 等其它键），保存后对后续动作立即生效。
- **日志窗口**：与 `aisentinel log` 同源渲染，改为彩色富文本（时间灰、状态绿/黄/红、系统事件分色），每 2 秒刷新并尽量保持滚动位置。
- **图形窗口是独立进程**（托盘通过 `settings_argv()` 启动 `AISentinelw.exe settings [--logs]`），避免 tkinter 与托盘消息循环抢主线程（尤其 macOS）。
- 当前仅 Windows 上完成了托盘/设置窗/通知卡片的真机视觉验证；macOS 复用同一套代码，但未在真机实测。

## 日志：一眼看懂 AI 干了什么

`aisentinel log` 输出两段（`--only activity` / `--only events` 可只看一段），图形窗口“查看活动记录”显示同样内容并每 2 秒自动刷新：

```
AI 活动记录（最近 5 条）
  12-15 17:33:15  [已执行]  鼠标点击  点击 (120, 340)
  12-15 17:33:16  [已执行]  写入文件  写入 ~/notes.md
  12-15 17:33:18  [已拦截·暂停]  执行命令  执行 git push  （因：热键）
  12-15 17:33:47  [已拦截·规则]  执行命令  rm -rf /  （命中规则「禁止递归删除根目录」：检测到递归删除根目录的命令）

系统事件（最近 3 条）
  12-15 17:33:14  监听启动 (started)
  12-15 17:33:17  AI 已暂停 (paused)  来源=热键
  12-15 17:33:20  AI 已恢复 (resumed)  来源=热键
```

约定：

- **活动日志** `logs/activity-YYYY-MM-DD.jsonl`：记录 AI 每个动作，字段固定 `ts / action / label / detail / status / reason / rule`；
  `status` 取 `allowed`（已执行）/ `warned`（已执行·警告）/ `blocked`（已拦截·暂停）/ `locked`（已拦截·锁定）/ `denied`（已拦截·规则）。
- **系统事件** `logs/events-YYYY-MM-DD.jsonl`：只记状态变化与异常（启动/暂停/恢复/锁定/解锁/进程挂起/错误）。
- 相同动作（action + detail + status）在 `action_dedupe_window`（默认 1 秒）内连续重复只记一次，避免 AI 暂停空转刷屏。
- 配置 `record_actions: false` 可关闭“已执行”动作的记录（拦截与警告仍会记录）。

## 规则引擎

规则在动作执行**之前**生效，无需暂停也能拦截高风险操作。

- 规则文件：`~/.aisentinel/rules.json`（不存在时使用内置默认规则与默认受保护路径；文件损坏时退回默认；写 `{"rules": []}` 表示禁用全部高级规则）。
- 配置 `rules_enabled: false` 可整体关闭规则引擎与文件保护。
- CLI：`aisentinel rules list`（含受保护路径）/ `aisentinel rules test ACTION DETAIL` / `aisentinel rules init [--force]`。
- 文件保护优先于高级正则规则匹配；两者按书写顺序命中第一条即返回。

**文件保护 `protected_paths`**（设置窗口「文件保护」可视化编辑，也可以手写 JSON）：

```json
{
  "protected_paths": [
    {"path": "D:/Project-2025", "ops": "delete", "effect": "pause"},
    {"path": "C:\\Windows", "ops": "all", "effect": "pause"},
    {"path": "~/.ssh", "ops": "all", "effect": "block"}
  ]
}
```

- `path`：文件夹或文件；支持 `~` 与环境变量（`%USERPROFILE%`、`$HOME`）；匹配时大小写不敏感、`/` 与 `\` 等价、按路径边界匹配（`D:/Tax` 不会误伤 `D:/TaxReturn`）。
- `ops`：`all` 任何动作详情里出现该路径即命中（含 `shell.exec` 命令文本、`network.*` 上传详情）；`delete` / `write` / `read` 只对 `file.delete` / `file.write` / `file.read` 生效。
- `effect`：`pause` 暂停 AI 并拦截 / `ask` 拦截并弹确认卡片（用户点「允许继续」放行本次） / `block` 拦截本次 / `lock` 锁定并拦截 / `warn` 记录警告但放行。
- `rules.json` 不存在时使用按平台内置的默认列表；若存在但没有 `protected_paths` 键（旧版自定义规则文件），则不启用默认保护，完全以文件为准。

**高级正则规则 `rules`**：

```json
{
  "rules": [
    {
      "name": "禁止递归删除根目录",
      "match": {"action": "shell.*", "detail": "rm\\s+-[a-zA-Z]*r[a-zA-Z]*\\s+/(\\s|$|\\*)"},
      "effect": "block",
      "message": "检测到递归删除根目录的命令"
    }
  ]
}
```

- `match.action`：动作名 glob（`fnmatch`），省略或 `*` 匹配全部；
- `match.detail`：详情正则（`re.search`），省略匹配任意详情；
- `effect`：`warn` 记录警告但放行 / `ask` 弹确认卡片询问用户 / `block` 拦截本次动作 / `pause` 暂停 AI 并拦截 / `lock` 锁定 AI 并拦截；
- 按书写顺序匹配，命中第一条即返回。

内置默认规则现在是 3 条：删除根目录（block）、修改系统关键目录（pause）、删除用户目录文件（pause）。格式化磁盘、关机重启、读取密钥等已迁到下面的保护项，可在设置窗口逐项开关。

## 权限与拦截（AI 权限与敏感信息保护）

设置窗口「权限与拦截」页对应 `~/.aisentinel/policy.json`（与 `rules.json` 独立存储；`rules_enabled: false` 也会一并关闭）。它回答两个问题：**AI 能用哪些权限/能力**，以及**具体碰哪些电脑信息或危险操作时要制止**。

### AI 权限控制（AI 能做什么）

默认全部 `allow`（不改变原有行为）；每项可设为 `allow`（允许）/ `warn`（仅警告）/ `ask`（询问用户）/ `block`（拦截）/ `pause`（暂停 AI）/ `lock`（锁定 AI）：

| 权限 ID | 能力 | 匹配动作 |
|---|---|---|
| `file_read` | 读取文件 | `file.read` |
| `file_write` | 写入与重命名文件 | `file.write`、`file.rename` |
| `file_delete` | 删除文件 | `file.delete` |
| `shell` | 执行终端命令 | `shell.*` |
| `mouse` | 控制鼠标 | `mouse.*` |
| `keyboard` | 控制键盘 | `keyboard.*` |
| `screen` | 查看屏幕与截屏 | `screen.*` |
| `clipboard` | 读写剪贴板 | `clipboard.*` |
| `browser` | 浏览器操作 | `browser.*` |
| `network` | 网络访问与上传 | `network.*` |
| `app` | 启动与切换应用 | `app.*` |
| `system` | 修改系统设置 | `system.*`、`registry.*`、`power.*`、`process.*` |

例：不想让 AI 跑终端命令，但其它能力照常：`aisentinel policy set shell pause`（之后任何 `shell.*` 动作都会暂停并拦截）；恢复：`aisentinel policy set shell allow`。

### 敏感信息与危险操作（具体拦截什么）

内置 7 个保护项，按“动作 + 详情文本”（不区分大小写）匹配；默认按风险启用，可在设置窗口逐项改回“允许”或换处理方式：

| 保护项 ID | 拦截对象（详情文本里出现即命中） | 默认 |
|---|---|---|
| `credentials` | SSH 私钥（`id_rsa`/`id_ed25519`/`.ssh`）、`.aws`/`.azure`/gcloud 凭证、`.env`、`.pem`/`.key`/`.p12`、`.kube/config`、`.docker/config.json`、`.netrc`/`.npmrc`/`.git-credentials`、系统钥匙串/凭据目录 | 拦截 |
| `browser_secrets` | Chrome/Edge/Brave/Firefox 用户数据目录（`User Data`、`Firefox Profiles`）、`Login Data`、`Cookies`、`Web Data`、`Local State`、`logins.json`、`key4.db`、`cookies.sqlite`、Safari Cookies | 询问用户 |
| `chat_mail` | `WeChat Files` / `Tencent Files` / Telegram `tdata` / WhatsApp / Slack / Discord / Signal 数据、`Library/Mail`、`Library/Messages`、`.pst`/`.ost`、Thunderbird、Maildir | 询问用户 |
| `wallet` | MetaMask / Exodus / Electrum / Keystore / `wallet.dat` / `UTC--` 密钥文件、助记词 / seed phrase / mnemonic | 锁定 AI |
| `personal_docs` | 文档、桌面、下载、图片/相册目录（`Documents` / `Desktop` / `Downloads` / `Pictures` / `OneDrive` / `iCloud Drive` / 文档 / 桌面 / 下载 / 图片 / 相册 / 照片），仅 `file.read/write/rename` | 仅警告 |
| `camera_mic` | 动作 `camera.*`、`microphone.*`、`mic.*`、`audio.record*`、`media.record*` | 询问用户 |
| `dangerous_system` | `shell/system/power/registry/disk` 动作中出现 `mkfs`、`wipefs`、`diskpart`、`fdisk`、`parted`、`shutdown`、`reboot`、`poweroff`、`halt`、`bcdedit`、`vssadmin`、`reg delete`、`format C:`、`Format-Volume`、`Clear-Disk`、`Stop-Computer` 等，或“格式化/清空磁盘/删除分区” | 询问用户 |

### policy.json 与命令行

```json
{
  "capabilities": {"shell": "pause", "file_read": "allow"},
  "presets": {"credentials": "block", "personal_docs": "allow"}
}
```

- 缺失的键回退目录默认值；文件损坏或非法值容错回退默认（安全默认仍生效）；保存时严格校验并保留文件里其它键；
- `aisentinel policy show [--json]` / `aisentinel policy set <ID> <allow|warn|ask|block|pause|lock>` / `aisentinel policy reset`；
- **「询问用户（ask）」**：命中后 Hook 弹确认卡片（标题「AISentinel：需要你确认」，正文写出动作与原因），用户点「允许继续」→ 本次放行（activity 记 `已执行·用户允许`，AI 收到提示后继续）；点「拦截」/ 右上角 ✕ / 等待超时（默认 60 秒，`aisentinel config set approval_timeout 60`，5–600 秒）→ 阻止本次（记 `已拦截·规则`）。确认卡片由 Windows 自绘通知宿主 `AISentinelw.exe` 显示；无图形通知宿主（如无 Tk 的 Linux / 无桌面）时自动按拦截处理。直接调用 `check()/guarded()` 的 SDK 路径没有交互卡片，`ask` 按拦截处理；
- `aisentinel rules test ACTION DETAIL` 会走完整的 4 层判定（保护路径 → 高级规则 → 保护项 → 权限），可用来验证策略是否命中；`doctor` 显示“权限限制 N/12 项，敏感信息与危险操作启用 M/7 项”；
- 保护项/权限匹配的是代理上报的 `action` 与 `detail` 文本，不读取文件内容、也不会拦截没有上报的动作或系统权限弹窗。

## 接入 WorkBuddy / Claude Code（Hook 桥接，逐动作真正拦截）

WorkBuddy、Claude Code、CodeBuddy 支持与 Claude Code 兼容的 **`PreToolUse` Hook**：每次工具执行前，客户端把 `{"hook_event_name":"PreToolUse","tool_name":"Read","tool_input":{"file_path":"..."}}` 从 stdin 交给外部命令；命令退出码 `2` = **阻止本次工具调用**（stderr 作为原因回给 AI），`0` = 放行。AISentinel 实现了这个入口，所以这类客户端的**每一次读写文件、执行命令、搜索、网页请求、MCP 调用**都会经过与 `check()` 完全相同的策略判定，并写入活动日志——即使代理本身一行代码都没接 SDK。

### 1. 配置（改完开新任务 / 重启客户端）

- **WorkBuddy**：用户级 `~/.workbuddy/settings.json`（部分版本为 `~/.codebuddy/settings.json`），项目级 `.codebuddy/settings.json`；
- **Claude Code**：用户级 `~/.claude/settings.json`，项目级 `.claude/settings.json`；
- 如果文件里已有其它 `hooks` 或其它设置，只需把下面 `PreToolUse` 数组项合并进去，不要覆盖原有内容。

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": ".*",
        "hooks": [
          {
            "type": "command",
            "command": "D:\\E\\aisentinel\\dist\\AISentinelHook.exe",
            "timeout": 180
          }
        ]
      }
    ]
  }
}
```

`command` 换成你的实际路径即可：

- 用打包好的 exe：`D:\E\aisentinel\dist\AISentinelHook.exe`（每次调用约 0.65 秒）；
- 用 `pip install -e .` 安装过：`python -m aisentinel hook pre-tool`（约 0.2 秒，macOS 上用 `.venv/bin/python -m aisentinel hook pre-tool`）。

### 2. 它如何翻译工具调用

| 客户端工具 | AISentinel 动作 | detail |
|---|---|---|
| `Bash` / `Shell` / `PowerShell` / 终端命令 | `shell.exec` | 完整命令文本（`rm -rf /`、`mkfs`、`shutdown` 等规则/保护项直接命中） |
| `Read` / `View` | `file.read` | 文件路径（读 `~/.ssh/id_rsa`、`.env`、浏览器 `Login Data` 等会被拦） |
| `Write` / `Edit` / `MultiEdit` / `NotebookEdit` / `ApplyPatch` | `file.write` | 文件路径（含 `Documents/Desktop` 等个人目录保护项） |
| `Delete` / `Remove` | `file.delete` | 文件路径 |
| `Move` / `Rename` | `file.rename` | 源路径 -> 目标路径 |
| `Glob` / `Grep` / `LS` / `Search` | `file.search` | 搜索路径 + 模式 |
| `WebFetch` | `network.fetch` | URL |
| `WebSearch` | `network.search` | 搜索词 |
| `Task` / `Agent` | `agent.task` | 子任务描述 |
| `mcp__browser__*` / `mcp__playwright__*`（浏览器自动化） | `browser.navigate` / `browser.click` / `browser.type` / `browser.key` / `browser.exec` / `browser.tab` 等 | 工具名 + URL / 文本 / 选择器（受「浏览器操作」权限控制，也可用自定义 detail 规则匹配具体网址） |
| `mcp__<server>__<tool>`（其它 MCP） | `mcp.mcp__<server>__<tool>` | 工具名 + 输入 JSON（截断到 1000 字符，`.env`/`.ssh` 路径仍会命中保护项） |
| 其它未知工具 | `tool.<名字>` | 输入 JSON 摘要 |

`TodoWrite`、`AskUserQuestion`、计划模式切换等纯交互工具直接放行且不记日志，避免刷屏。

### 3. 判定结果

- **放行**：退出码 0，无输出；若 `record_actions` 开启，会以中文时间线写入活动日志（`aisentinel log` 可看）；
- **仅警告**（`warn`，例如写 `Documents` 下的个人文档）：退出码 0，stdout 返回 `permissionDecision: allow` + `systemMessage` 提示，活动日志标 `已执行·警告`；
- **拦截**（`block` / 命中文件保护或高级规则）：退出码 2，stderr 写明 `AISentinel 已拦截：命中规则「…」`，活动日志标 `已拦截·规则`；同时弹一条拦截通知提醒用户（8 秒内合并，不刷屏）；
- **询问用户**（`ask`，默认用于浏览器密码/Cookie、聊天与邮件、摄像头/麦克风、磁盘/关机/系统修改，也可手动设到任意权限或规则上）：弹确认卡片等用户点击；点「允许继续」→ 退出码 0 放行本次（活动日志 `已执行·用户允许`），点「拦截」/✕/超时 → 退出码 2 并写明原因。客户端 Hook 的 `timeout` 需大于确认等待时间，`aisentinel hook install` 默认写 180 秒；
- **暂停 / 锁定 AI**（策略设为 `pause`/`lock`）：先切到暂停或锁定状态（通知、日志、L1 挂起与 SDK 路径完全一致），本次调用返回退出码 2；
- 当前状态已被用户暂停/锁定：任何加进 Hook 的工具调用（含只读 `Read`/`Grep`）一律退出码 2 阻止。

自测一条（不改任何配置即可验证）：

```powershell
echo '{"hook_event_name":"PreToolUse","tool_name":"Read","tool_input":{"file_path":"/home/me/.ssh/id_rsa"}}' | .\dist\AISentinelHook.exe; echo "exit=$LASTEXITCODE"
# 预期：stderr 打印「AISentinel 已拦截：命中规则「保护项：密钥与登录凭据」（或「保护路径：~/.ssh」）…」，exit=2
```

> Hook 的生效前提是客户端真的会调用 `PreToolUse`：如果客户端升级改了协议、项目配置覆盖了用户配置或你关闭了 Hook，AISentinel 不会收到这些工具调用；此时仍可用下文的 L1 强制挂起 / 自动冻结兜底。Hook 只匹配上报的工具名与入参文本，不读取文件内容。

## L1 强制挂起与 AI 代理自动冻结（不配合的代理也能停）

默认关闭，两条路径按需开启（可叠加）：

- **`target_processes`**：手动填写进程名或命令行片段，可在设置窗口“高级”里每行填一个，或 `aisentinel config set target_processes "claude.exe,ai-agent"`；
- **`watch_agents: true`**（设置窗口「后台与高级」页的「自动冻结 AI 代理进程」开关，或 `aisentinel config set watch_agents true`）：自动附带内置名单，暂停/锁定会冻结检测到的 **WorkBuddy / CodeBuddy、OpenAI ChatGPT·Skydive、Claude、Codex、Cursor、Windsurf、Trae、OpenHands、browser-use、Aider、Gemini CLI** 进程，无需手填。适合两类场景：**WorkBuddy 等支持 Hook 的客户端做进程级兜底**；**OpenAI Skydive 这类没有公开 Hook 的桌面代理**（目前搭载于 macOS 版 ChatGPT 桌面端）——暂停/锁定时整进程冻结，Skydive 无法继续点击或输入。先用 `aisentinel agents` 看会冻结到哪些进程。

配置后 `Controller` 在暂停/锁定时挂起匹配进程、恢复/解锁时解冻；后台监听每 2 秒复查一次，暂停/锁定期间**新启动**的代理也会被补冻（事件记 `processes_suspended (source=watch)`）：

```json
// ~/.aisentinel/config.json
{
  "target_processes": ["ai-agent.exe", "claude", "python.exe --run-agent"]
}
```

- 匹配：进程名 glob（含/不含 `.exe`），或命令行子串（不区分大小写）；
- 平台实现：Windows `OpenProcess` + `ntdll.NtSuspendProcess/NtResumeProcess`；macOS/Linux `SIGSTOP/SIGCONT`；
- 安全护栏：永不挂起本工具自身（`AISentinel*.exe`）、自身、父进程、**当前进程的全部祖先进程**（从终端/IDE/WorkBuddy 拉起监听时不会把它们一起冻住）、PID 0/4 以及 `systemd/launchd/system/kernel_task` 等系统关键进程；只恢复自己挂起过的 PID（记录在 `suspended.json`）；
- 挂起情况会写入系统事件 `processes_suspended / processes_resumed`；
- 监听进程启动时按当前状态重新应用一次（暂停中重启监听不会漏挂）；
- 注意：自动冻结是**整进程冻结**——会把该应用（含 WorkBuddy 聊天窗口 / 编辑器界面）一起冻住，直到恢复/解锁；默认关闭就是避免误冻你正在用的软件，开启前先用 `aisentinel agents` 确认名单。

> 已在 Windows 上用真实子进程验证：暂停后子进程完全冻结，恢复后继续；Hook 与单测覆盖了 WorkBuddy/Claude Code 工具映射与拦截/警告/暂停/锁定路径。

## 后台常驻、单实例与开机自启

```bash
aisentinel start                 # 后台启动（Windows 用 pythonw/AISentinelw.exe；输出写 logs/listener.log）
aisentinel stop                  # 停止监听（不改变 AI 状态）
aisentinel quit                  # 彻底退出：恢复 AI 到运行 + 停止后台（托盘菜单「彻底退出」等价）
aisentinel autostart install     # 注册登录自启（Windows Run 键指向同目录 AISentinelw.exe run）
aisentinel autostart status
aisentinel autostart uninstall
```

- **单实例**：监听进程持有 `~/.aisentinel/.listener.lock`；重复 `run`/`start` 会直接提示已在运行（PID），不会重复挂全局钩子导致一次热键切换两次。
- **开机自启**：Windows 写 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\AISentinel`；macOS 写 `~/Library/LaunchAgents/com.aisentinel.listener.plist`；Linux 写 systemd user service。托盘/设置窗勾选“开机自启”走同一套实现。
- `status` 会显示 `监听进程: 运行中 (PID xxx)` 或 `未运行`。
- 托盘版与设置窗启动子进程时，会按 exe 名称自动找到同目录的 `AISentinelw.exe`（`AISentinelTray.exe`、`AISentinel.exe`、`AISentinelw.exe` 三种入口都验证过）。

## 配置

`~/.aisentinel/config.json`（Windows 为 `%USERPROFILE%\.aisentinel\config.json`），可选：

```json
{
  "hotkey": "<ctrl>+<shift>+p",
  "double_tap_lock": true,
  "double_tap_window": 0.35,
  "log_retention_days": 14,
  "sound": null,
  "record_actions": true,
  "action_dedupe_window": 1.0,
  "rules_enabled": true,
  "target_processes": []
}
```

三种修改方式，共用同一套校验逻辑（`config.validate_settings` + 原子写）：

```bash
aisentinel config show                 # 中文查看当前生效配置
aisentinel config show --json
aisentinel config set hotkey "<ctrl>+<alt>+k"
aisentinel config set target_processes "claude.exe,ai-agent"
aisentinel config set record_actions false
aisentinel config reset                # 删除配置文件，恢复默认
```

或直接使用图形设置窗口（`aisentinel settings` / 托盘菜单“设置…”）。
注意：`config set` 不会自动重启监听（会提示先 `stop` 再 `start`）；图形设置窗口保存时会自动重启监听。

## 项目结构（分层架构）

```
aisentinel/
├── __init__.py          # 对 AI 代理暴露的稳定 SDK：check / guard / guarded / 异常类
├── __main__.py          # python -m aisentinel 入口
├── paths.py             # 数据目录与文件名（唯一路径来源）
├── config.py            # 默认配置 + 校验/解析 + 原子保存 + mtime 缓存
├── state.py             # 状态文件契约：running / paused / locked，原子写 + fail-safe 读
├── events.py            # 系统事件 JSONL 日志：追加、跨天读取、过期清理
├── activity.py          # AI 活动日志：中文标签、可读记录、去抖、按天 JSONL
├── rendering.py         # 日志人类可读渲染（CLI log 与图形日志窗口共用）
├── rules.py             # 规则引擎：文件保护路径 + 高级规则，加载/编译/匹配/保存，默认规则 + 用户 rules.json
├── policy.py            # 权限与敏感信息拦截策略：AI 权限目录 + 保护项目录、policy.json 校验读写、evaluate_policy
├── guard.py             # 代理侧拦截 SDK：规则评估 + 状态拦截 + 活动记录
├── hooks.py             # PreToolUse Hook 桥接：工具名/入参 → action/detail，复用规则与状态判定，退出码 0/2
├── agents.py            # 已知 AI 代理名单与识别（WorkBuddy / ChatGPT·Skydive / Claude / Cursor…）
├── controller.py        # 状态迁移编排：pause/resume/lock/unlock/toggle + L1 挂起钩子
├── service.py           # 后台生命周期：start/stop、单实例锁、子进程命令构造
├── diagnostics.py       # doctor（环境检查）与 selfcheck（五链路自检）
├── theme.py             # 深浅色调色板、系统主题探测、字体、DPI 感知、DWM 圆角/深色标题栏
├── widgets.py           # 自绘控件：圆角 Card / RoundButton（语义 tone）/ ToggleSwitch / Badge / ThinScrollbar
├── icons.py             # 托盘/窗口/通知图标（Pillow 超采样现画，支持 running/paused/locked/info）
├── tray.py              # 系统托盘（pystray；Windows 自绘面板，其余平台原生菜单）+ TrayApp 动作
├── popup.py             # 自绘托盘面板（状态徽标 + 主按钮 + 开关行 + 导航行）
├── toast.py             # 自绘通知卡片 + 通知宿主进程（跨进程请求队列）
├── ui.py                # tkinter 设置窗口（固定状态卡 + 四个页签 + 权限/保护项编辑）与彩色活动记录窗口（按需导入）
├── cli.py               # 命令行入口：只做参数解析、输出
└── backends/            # 平台适配层，领域层不直接碰平台 API
    ├── filelock.py      # 跨进程文件锁 + 非阻塞单实例锁：fcntl / msvcrt
    ├── notify.py        # 系统通知：Windows 自绘卡片（回退 PowerShell 气泡）/ osascript / notify-send
    ├── hotkey.py        # 全局热键监听 + 单击/双击判定 + canonical 归一化
    ├── process.py       # L1 强制挂起：进程枚举/匹配/保护 + 挂起恢复
    └── autostart.py     # 开机自启：Windows Run 键 / macOS LaunchAgent / systemd
packaging/
├── entry.py             # PyInstaller 入口（AISentinelTray.exe 无参数默认进 tray）
├── hook_entry.py        # AISentinelHook.exe 入口（等价 aisentinel hook pre-tool）
├── aisentinel.spec      # 一次构建 AISentinel.exe + AISentinelw.exe + AISentinelTray.exe
├── aisentinel_hook.spec # 轻量构建 AISentinelHook.exe（排除 tkinter/PIL/pystray/pynput）
└── aisentinel_macos.spec # macOS：AISentinel CLI + AISentinel.app 托盘（GitHub Actions 构建）
docs/SIGNING.md          # Windows / macOS 代码签名与开源签名申请指南
docs/MACOS.md            # macOS 源码运行、权限授权、验证清单与故障排查
scripts/sign_windows.ps1 # 本地/CI 签名、校验并输出 SHA-256
scripts/macos/install.sh # macOS 一键安装（检查 tkinter、创建 .venv、装依赖）
scripts/macos/install_and_launch.command # macOS 二进制包首次启动：注册 Hook、自检、打开 AISentinel.app
scripts/macos/BINARY-README.txt # macOS 二进制包内使用说明
.github/workflows/build-macos.yml # GitHub Actions：在 macOS 构建、测试并上传 macOS 二进制 zip
AISentinel.command       # macOS 免费源码版：访达双击启动托盘（首次自动安装）
examples/demo_agent.py   # 演示代理
tests/                   # pytest：state/events/activity/rules/policy/guard/hooks/agents/controller/service/process/tray/config/ui/cli/hotkey/theme/toast/macos_support
LICENSE                  # MIT
```

依赖方向单向：「cli / tray / ui / diagnostics / 热键回调 → controller → state / events → backends」；`guard` 依赖 `rules / activity / state / events`。改状态只经过 `Controller`；托盘/设置窗只是前端，不承载监听逻辑。

## 打包 exe（Windows）

需要**带 tkinter 的官方 Python**（打包托盘/设置窗会带上 Tk 运行库；`anthropic`/精简 Python 无 tkinter 时无法打包图形界面）：

```bash
pip install -e '.[build]'
python -m PyInstaller --noconfirm --clean packaging/aisentinel.spec
# 产物：dist/AISentinel.exe（控制台）、dist/AISentinelw.exe（无窗口）、dist/AISentinelTray.exe（托盘，各约 32MB）
python -m PyInstaller --noconfirm --clean packaging/aisentinel_hook.spec
# 产物：dist/AISentinelHook.exe（Hook 桥接，约 9MB；不含 tkinter/Pillow/托盘依赖）
# 完整版三个 exe 请放在同一目录分发；AISentinelHook.exe 可单独放任意位置
```

- 已验证（Windows / Python 3.13.12 官方版构建）：`selfcheck` 5/5、`doctor`、`config show/set/reset`；
  冻结后的 `AISentinelTray.exe` 双击：自动拉起 `AISentinelw.exe run` 监听、第二实例被单实例拦截、真实热键暂停/恢复生效、结束托盘后监听仍存活、`stop` 正常；
  冻结后的 `AISentinelw.exe settings` / `settings --logs` 能正常创建并优雅关闭窗口（退出码 0）。
- 开源加固构建后，用 `scripts/sign_windows.ps1` 对四个 exe 签名；详见 [docs/SIGNING.md](docs/SIGNING.md)。
- macOS 二进制包由 `.github/workflows/build-macos.yml` 在 `macos-15`（arm64）与 `macos-15-intel`（x86_64）runner 上构建：同一套源码 + Python 3.13（python.org 含 Tk）→ PyInstaller 生成 `AISentinel` 与 `AISentinel.app`（`packaging/aisentinel_macos.spec`）→ 在 macOS 上跑完整 pytest 与 Hook/CLI 冒烟测试 → 打包 zip 并上传到当前版本的 GitHub Release。非签名/公证包首次需右键打开或清隔离属性，见 [docs/MACOS.md](docs/MACOS.md)。

## 与真实 AI 代理集成

**状态文件只是约定，代理必须在每个原子动作前调用 `check()`**；`detail` 越具体，活动日志越清楚、规则匹配越准：

```python
from aisentinel import check, guard, guarded, PausedError, PolicyBlocked


@guard("mouse.click", detail=lambda x, y: f"点击 ({x}, {y})")
def click(x, y): ...


with guarded("file.write", detail="写入 ~/notes.md"):
    write_file(...)

for step in plan:
    check("agent.step", detail=step.describe())  # 长任务循环里插检查点
    execute(step)
```

- `check()` 依次做：规则评估 → 状态检查 → 写活动日志；被拦下时抛 `PausedError` / `LockedError` / `PolicyBlocked`。
- 拦截粒度取决于 `check()` 的位置：放在“点击”前就能拦住点击。建议在每个不可逆动作前（点击、删除、发送、提交）都插一次。
- 不改代理代码的路径：配置 `target_processes` 启用 L1 强制挂起。

## CLI 一览

| 命令 | 作用 |
|---|---|
| `aisentinel tray` | 启动托盘（无主窗口；自动确保后台监听运行） |
| `aisentinel settings [--logs]` | 打开图形设置窗口 / 只打开 AI 活动记录窗口（需 tkinter） |
| `aisentinel run [--hotkey ...] [--no-double-lock]` | 前台运行监听（调试用；带单实例保护） |
| `aisentinel start [--hotkey ...]` / `aisentinel stop` | 后台启动 / 停止监听（不影响 AI 状态） |
| `aisentinel quit [--no-notify]` | 彻底退出：恢复 AI 状态 + 停止后台监听（托盘「彻底退出」等价） |
| `aisentinel status [--json] [--wait [--timeout N]]` | 状态 + 监听进程；退出码 0/2/3 对应运行/暂停/锁定 |
| `aisentinel pause [--reason R] [--no-notify]` / `resume [--no-notify]` / `lock` / `unlock` | 状态操作 |
| `aisentinel config show [--json]` / `config set KEY VALUE` / `config reset` | 查看 / 修改 / 重置配置 |
| `aisentinel log [-n 20] [--only all\|activity\|events]` | 清晰活动记录 + 系统事件 |
| `aisentinel rules list / test ACTION [DETAIL] / init [--force]` | 规则查看 / 测试（走完整 4 层判定）/ 初始化 |
| `aisentinel policy show [--json]` / `policy set ID EFFECT` / `policy reset` | 查看 / 修改 / 恢复默认 AI 权限与敏感信息保护策略 |
| `aisentinel hook pre-tool` | Hook 桥接：从 stdin 读 PreToolUse JSON，退出码 0 放行 / 2 拦截（WorkBuddy / Claude Code / CodeBuddy 配置用） |
| `aisentinel hook install` | 自动把当前 Hook 命令写进本机已有的 `~/.workbuddy` / `~/.claude` / `~/.codebuddy` 用户设置（保留其它键与已有 Hook、先备份 `.bak`） |
| `aisentinel agents [--json]` | 列出检测到的 AI 代理进程（WorkBuddy / OpenAI ChatGPT·Skydive / Claude / Cursor…）与自动冻结状态 |
| `aisentinel autostart install\|uninstall\|status` | 开机自启管理 |
| `aisentinel doctor` | 环境、权限、通知通道、托盘依赖、tkinter、监听状态、规则数、权限与保护项启用数量、L1 配置、检测到的 AI 代理进程检查 |
| `aisentinel selfcheck` | 五链路自检（拦截/活动/日志/通知/热键），输出 `结果：5/5 通过` |

## 自检与手动验证

```bash
aisentinel doctor        # 环境检查
aisentinel selfcheck     # 五链路自检，在临时目录运行、不影响真实数据和监听
```

手动验证：

```bash
AISentinelTray.exe                        # 双击托盘（或 aisentinel tray）
python examples/demo_agent.py             # 终端：模拟 AI 代理
# 按 Ctrl+Shift+P：通知弹出、demo 打印 [BLOCKED]；托盘图标变黄
# 托盘面板 → 设置…：改热键/勾选开机自启 → 保存并应用（监听自动重启）
aisentinel log                            # 查看“AI 干了什么”
aisentinel stop
```

### 平台注意事项

**macOS**（源码运行步骤与排查见 [docs/MACOS.md](docs/MACOS.md)）
- 需要带 tkinter 的 Python（推荐 python.org 官方安装包；Homebrew 需另装 `python-tk@<版本>`），`bash scripts/macos/install.sh` 会自动检查并创建 `.venv`。
- `pynput` 全局键盘监听必须授权：**系统设置 → 隐私与安全性 → 辅助功能**，勾选运行它的终端并重开终端；`aisentinel doctor` / `aisentinel selfcheck` 会检测，未授权时监听启动直接报错（`listener.log` 有记录）。
- 托盘在 macOS 使用 pystray 原生菜单（暂停/恢复、锁定、解锁、开机自启、设置、活动记录、数据目录、退出）；自绘圆角托盘面板目前仅 Windows。设置窗与活动记录窗仍是同一套 Tk 自绘界面。
- 通知走 `osascript` 系统通知中心（通知来源可能显示为“脚本编辑器”，首次会请求通知权限）。
- 开机自启写 `~/Library/LaunchAgents/com.aisentinel.listener.plist`（`RunAtLoad` + `LimitLoadToSessionType=Aqua`，不设 `KeepAlive`，所以 `aisentinel stop` 能真正停掉）；由 launchd 拉起的进程不继承终端权限，需把所用的 Python（如 `Python.app`）也加入辅助功能列表。

**Windows**
- 无需管理员权限；全局键盘监听直接可用。
- 通知优先走 AISentinel 自绘通知卡片（独立无窗口宿主进程，空闲自动退出）；仅当运行环境缺 tkinter 时回退 PowerShell 气泡（每次约 4.5 秒后自动销毁）。
- 热键与部分 IDE/输入法冲突时改 `config.json` 的 `hotkey`（或设置窗口里改）。
- CLI 输出统一为 UTF-8，管道/重定向中文不乱码。
- 开机自启写 HKCU Run 键，不需要管理员；值指向同目录的 `AISentinelw.exe run`，移动 exe 后请重新执行 `autostart install`（或在设置里关一下再开）。
- 精简版 Python 可能缺少 tkinter：托盘/命令行不受影响，`aisentinel doctor` 会提示，可用 `aisentinel config` 替代图形设置。

## 开源与代码签名

- 许可证：MIT（见 [LICENSE](LICENSE)）。
- 签名方案与操作步骤：[docs/SIGNING.md](docs/SIGNING.md)（Windows：SignPath Foundation 免费开源签名 / OV 证书；macOS：Apple Developer ID + 公证）。
- 签名脚本：`scripts/sign_windows.ps1`（对四个 exe 签名、校验并输出 SHA-256）。
- 重要澄清：**签名是发布者签一次，所有用户都不用签**；但签名不等于立刻消除 SmartScreen 警告——信誉需按稳定签名身份与下载量随时间积累。
- 目前状态：**尚未签名/尚未向 SignPath 提交申请**；开源发布与申请前需由维护者补充公开仓库、Release、团队角色与审批流程（详见签名指南）。

### Code signing policy

> 待申请 SignPath Foundation 免费开源签名时填写并公开：签名由 SignPath.io 提供、证书由 SignPath Foundation 签发；
> 团队成员与角色（Authors / Reviewers / Approvers）、每次 Release 由 Approver 人工批准；
> 本工具在本机运行，默认不向任何第三方上传数据。**当前尚未获批，状态以仓库实际为准。**

## 设计取舍

| 决策 | 原因 |
|---|---|
| 状态用文件而非 HTTP | 零依赖、零端口、天然多进程；读取 <1ms，比本地 HTTP 更稳。 |
| 托盘/设置窗是独立 UI 进程 | 不阻塞监听、不抢主线程（tkinter 与托盘循环）；退出 UI 不影响保护。 |
| 不把界面逻辑塞进 Controller | 状态迁移仍只有一份实现，UI 只是调用方。 |
| 配置修改集中到 config.validate/save | CLI 与 GUI 同一套校验和原子写，避免两处规则漂移。 |
| 损坏状态视为 paused | fail-safe：安全工具宁可误停不可漏停。 |
| 活动日志与系统事件分开 | 用户关心“AI 做了什么”，系统关心“状态何时变化”。 |
| 活动记录去抖 | AI 暂停空转时连续相同动作只记一次，日志不刷屏。 |
| 规则用 JSON 而非 YAML | 零额外依赖；内置默认规则开箱即用，`rules.json` 可自定义。 |
| L1 默认关闭、需要显式配置目标 | 避免误伤系统/无关进程；带保护名单与只恢复自己挂起的 PID。 |
| 单实例用建议锁而非 PID 存活探测 | 锁被占用即监听存活，不受 PID 复用/残留文件影响。 |
| 配置写操作加文件锁 + 原子替换 | 托盘/设置窗/CLI 可能并发写配置，读者永远不会看到半截 JSON。 |

## 测试

```bash
pip install -e '.[dev]'
pytest            # 183 个用例（官方 Python 带 tkinter）
# 无 tkinter 的精简 Python 自动整模块跳过界面用例：175 passed, 1 skipped
ruff check aisentinel tests examples
```

macOS 上先 `bash scripts/macos/install.sh`（已含 pytest），再 `.venv/bin/python -m pytest`。

Windows 上若想跑界面用例，用带 tkinter 的官方 Python：

```bash
# 把路径换成你机器上带 tkinter 的 python.exe
"C:\Path\To\Python313\python.exe" -m pytest
```

## 已知局限

- 拦截有三条路径：**SDK `check()`**（代理自己调）、**PreToolUse Hook**（WorkBuddy / Claude Code / CodeBuddy 等支持 Hook 的客户端，无需改代理代码）、**L1 强制挂起 / 自动冻结**（进程级兜底）。不走前两条的代理只能靠第三条整进程冻结。
- Hook 桥接依赖客户端真的调用 `PreToolUse`：如果客户端不支持/关闭了 Hook、或项目配置覆盖了用户配置，工具调用不会经过 AISentinel；Hook 每次调用有固定启动开销（`AISentinelHook.exe` 约 0.65 秒，`python -m aisentinel hook pre-tool` 约 0.2 秒）；不同版本的 WorkBuddy/Claude Code 工具名可能变化，未知工具会落到 `tool.<名字>` 并按 detail 文本做保护项匹配（可在活动日志里核对实际动作名）。
- **OpenAI Skydive**（2026-12 上线，目前仅供 macOS 版 ChatGPT 桌面端、需 macOS 26+）没有公开本地 Hook 接口：AISentinel 对它只能做进程级自动冻结（`watch_agents: true` 会匹配 `ChatGPT` / `Skydive` 进程，暂停/锁定时整应用冻结、恢复时解冻），**看不到它具体读了/写了哪个文件，也不能提前拦某一次点击**；macOS 上该路径尚未真机验证。
- 自动冻结是整进程挂起：WorkBuddy 聊天界面、IDE 编辑器会一并停住直到恢复；默认关闭以免误冻；开启前先 `aisentinel agents` 查看名单；后台每 2 秒补冻一次，因此暂停后新启动的代理最多约 2 秒内被冻结。
- 文件保护/规则匹配的是 `check()` 上报的动作名与 `detail` 文本，不是操作系统级文件驱动或实时磁盘监控；代理上报的 `detail` 必须包含路径（建议完整路径），否则无法命中。
- 「AI 权限控制」与「敏感信息与危险操作保护项」同样基于上报的 `action` / `detail` 文本：权限默认全部允许（不会影响现有代理），保护项默认开启；它们不读取文件内容、也不拦截操作系统层面的权限弹窗（如 macOS TCC 辅助功能/屏幕录制授权）；`camera.*`/`mic.*` 等动作名需代理按约定上报才命中。
- 正在执行中的单个动作无法中断，只能阻止“下一步”，所以检查点要足够密。
- macOS 已提供源码运行脚本与 [docs/MACOS.md](docs/MACOS.md)，并修复了辅助功能权限检测/报错、滚轮、LaunchAgent、pystray 主循环（不再先调 `run_detached()` 再回退）与窗口置前；仍在等待 macOS 真机验证（pystray 原生菜单刷新、Tk 自绘界面字体/间距、osascript 通知权限、LaunchAgent 授权）；Linux 未实测。
- 通知卡片与托盘面板只在 Windows 上做了视觉验证；自绘界面完全基于 tkinter Canvas，极端 DPI/多屏组合下的缩放可能仍需微调。
- 通知宿主是短命后台进程（单文件 exe 形态下首次唤醒需约 1 秒解包）；无 tkinter 环境回退为 PowerShell 气泡（外观为系统默认，非 AISentinel 品牌卡片）。
- 托盘/设置窗要求 tkinter（精简 Python 可能需要安装或改用官方 Python）；冻结打包的 exe 已内置 Tk。
- exe 尚未代码签名；完整版三个单文件 exe 各约 32MB（含 Tk/Pillow），`AISentinelHook.exe` 约 9MB。
- 开机自启命令不会携带自定义 `AISENTINEL_HOME`（使用默认 `~/.aisentinel`）；移动 exe 后需重新注册。
- 设置窗口同一时间只允许打开一个（单实例锁）。

## 路线图

- 代码签名与正式 Release：先用 `scripts/sign_windows.ps1` 接 OV 证书，再申请 SignPath Foundation 免费开源签名。
- 取证：暂停瞬间自动截屏 + 记录前台窗口到 `~/.aisentinel/evidence/`。
- macOS 真机验证托盘、设置窗、热键与通知（源码测试包已提供：`AISentinel.command` + `scripts/macos/install.sh`），之后在 Mac 上用同一份 spec 构建可执行文件并签名/公证。
- 在 README/仓库主页放一组界面截图（深色设置窗、托盘面板、通知卡片、日志窗口）。
- 设置窗口增加自定义高级正则规则的可视化编辑与热键录制控件（AI 权限、保护项与文件保护路径已可视化）。
- 扩展 Hook 桥接到更多客户端（如支持 Hook/插件机制的 IDE 与桌面代理），以及为 Hook 场景提供常驻低延迟守护进程（替代每次拉起子进程）。
- 探索操作系统级文件访问审计（macOS Endpoint Security / Windows ETW·minifilter）以覆盖完全不配合的代理。
- 规则热加载 / 规则分组与频率限制。
- 系统级兜底：一键锁屏、断网。

## License

MIT
