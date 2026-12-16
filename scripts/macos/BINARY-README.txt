AISentinel macOS 二进制包（开箱即用，无需安装 Python）
====================================================

目录里有什么
------------
  AISentinel.app        托盘程序（双击启动：菜单栏图标 + 急停热键 + 设置/日志窗口）
  bin/AISentinel        命令行：status / pause / resume / lock / unlock / log / policy / agents / doctor …
  bin/AISentinelHook    轻量 Hook：WorkBuddy / Claude Code / CodeBuddy 每次工具调用前经过它判定
  安装并启动.command    首次使用双击它：注册 Hook → 自检 → 启动托盘

首次使用（重要：请先把整个文件夹拖到「应用程序」或其它固定位置，再执行下面步骤）
------------------------------------------------------------------------------
1. 在访达里右键「安装并启动.command」→ 选择「打开」。
   （未签名的开源程序第一次需要右键打开；如果仍被系统拦下，打开“终端”执行：）

     cd ~/Downloads/AISentinel-0.7.0-macos-arm64    # 改成你解压后的实际路径
     xattr -dr com.apple.quarantine .
     bash "安装并启动.command"

2. 脚本会：
   - 自动把 Hook 写进本机已有的 WorkBuddy / Claude Code / CodeBuddy 用户设置
     （~/.workbuddy/settings.json、~/.claude/settings.json；修改前在旁侧生成备份
     *.aisentinel-时间.bak，保留其它设置和已有 Hook）；
   - 跑一次环境自检并打印结果；
   - 打开 AISentinel.app，菜单栏出现图标。
   之后重启/新开一个 AI 对话任务，Hook 才生效于新的工具调用。

3. 授权辅助功能（全局热键必需）：
   系统设置 → 隐私与安全性 → 辅助功能 → 勾选 AISentinel。
   如果列表里没有：启动 AISentinel.app 后按一次 Ctrl+Shift+P 触发权限提示，再授权；
   授权后右键菜单栏图标 →「退出托盘」，重新双击 AISentinel.app。

日常使用
--------
  · 热键 Ctrl+Shift+P：单击 暂停 / 恢复 AI；快速连按两次 锁定 AI（需 unlock 解锁）
  · 菜单栏图标右键：暂停/恢复、锁定、解锁、开机自启、设置…、查看 AI 活动记录、打开数据目录
  · 设置窗口：四个页签（基础 / 权限与拦截 / 文件保护 / 后台与高级），改完点“保存并应用”
  · 命令行（在本目录下）：
      ./bin/AISentinel status
      ./bin/AISentinel pause          # 立即暂停 AI
      ./bin/AISentinel resume
      ./bin/AISentinel policy show    # 查看 12 类 AI 权限 + 7 个敏感保护项
      ./bin/AISentinel agents         # 查看识别到的 AI 代理进程
      ./bin/AISentinel hook install   # 重新注册客户端 Hook（移动文件夹后需要重跑）
      ./bin/AISentinel doctor         # 环境自检
      ./bin/AISentinel config set watch_agents true   # 暂停/锁定时连带冻结 AI 代理进程（可选）
  · 自测 Hook：
      echo '{"hook_event_name":"PreToolUse","tool_name":"Read","tool_input":{"file_path":"/Users/me/.ssh/id_rsa"}}' | ./bin/AISentinelHook; echo "exit=$?"
      预期输出「AISentinel 已拦截…」且 exit=2。

说明与边界
----------
  · 数据目录：~/.aisentinel（config.json / policy.json / rules.json / logs/）
  · 只有 AI 客户端/代理调用 Hook、SDK check() 或在暂停/锁定时被冻结进程，才会被拦截；
    你本人直接操作电脑（键鼠、终端手敲命令）不经过这些入口，不会被拦截。
  · 本包未做 Apple Developer ID 签名/公证（开源项目未购买证书），所以首次下载后需要
    右键打开一次或执行 xattr 清除隔离属性；这不影响功能。
  · 如果移动了本文件夹，Hook 里记录的旧路径会失效：重新运行一次「安装并启动.command」
    或 ./bin/AISentinel hook install 即可更新。
  · 架构：文件名带 macos-arm64（Apple Silicon）或 macos-x86_64（Intel）；
    下载错了会出现“无法执行/不支持此架构”，换另一个包即可。
