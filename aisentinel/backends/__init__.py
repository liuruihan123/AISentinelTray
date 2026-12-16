"""平台适配层。

这里只放与操作系统能力相关、且可整体替换的实现，不放业务逻辑：

* ``filelock`` — 跨进程文件互斥（POSIX ``flock`` / Windows ``msvcrt``）
* ``notify``   — 系统通知（Windows AISentinel 自绘卡片 / macOS ``osascript`` /
  Linux ``notify-send``；Windows 无 tkinter 时回退 PowerShell 气泡）
* ``hotkey``   — 全局热键监听（pynput）
* ``autostart``— 开机自启（Windows Run 键 / macOS LaunchAgent / Linux systemd）
* ``process``  — L1 强制挂起（Windows ``NtSuspendProcess`` / POSIX ``SIGSTOP``）

后续 L1 强制挂起（SIGSTOP / ``NtSuspendProcess``）、截屏取证等平台能力
也放在本包内，领域层不直接 import 平台 API。
"""
