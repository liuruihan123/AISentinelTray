"""所有落盘位置集中在这里，方便测试与后续迁移。"""

from __future__ import annotations

import os
from pathlib import Path


def home() -> Path:
    """返回数据目录。

    默认 ``~/.aisentinel``，可用环境变量 ``AISENTINEL_HOME`` 覆盖
    （测试隔离 / 多实例场景）。

    Returns:
        展开后的 Path。
    """
    raw = os.environ.get("AISENTINEL_HOME") or (Path.home() / ".aisentinel")
    return Path(raw).expanduser()


def state_file() -> Path:
    """状态文件路径。"""
    return home() / "state.json"


def lock_file() -> Path:
    """写操作互斥锁文件路径。"""
    return home() / ".state.lock"


def log_dir() -> Path:
    """事件日志目录（events-*.jsonl 与 activity-*.jsonl 都在这里）。"""
    return home() / "logs"


def config_file() -> Path:
    """用户配置文件路径。"""
    return home() / "config.json"


def rules_file() -> Path:
    """规则规则文件路径。"""
    return home() / "rules.json"


def rules_lock_file() -> Path:
    """规则文件（rules.json）写操作互斥锁路径。"""
    return home() / ".rules.lock"


def policy_file() -> Path:
    """权限与敏感信息保护策略文件（policy.json）路径。"""
    return home() / "policy.json"


def policy_lock_file() -> Path:
    """策略文件（policy.json）写操作互斥锁路径。"""
    return home() / ".policy.lock"


def pid_file() -> Path:
    """后台监听进程的 PID 文件路径。"""
    return home() / "listener.pid"


def listener_lock_file() -> Path:
    """监听进程单实例锁文件路径。"""
    return home() / ".listener.lock"


def listener_log_file() -> Path:
    """后台监听的 stdout/stderr 日志路径。"""
    return log_dir() / "listener.log"


def suspended_file() -> Path:
    """被 L1 强制挂起的进程记录（用于恢复时精确找回）。"""
    return home() / "suspended.json"


def tray_lock_file() -> Path:
    """托盘 UI 单实例锁文件路径。"""
    return home() / ".tray.lock"


def settings_lock_file() -> Path:
    """设置窗口单实例锁文件路径。"""
    return home() / ".settings.lock"


def config_lock_file() -> Path:
    """配置文件写操作互斥锁路径。"""
    return home() / ".config.lock"


def toast_dir() -> Path:
    """自绘通知的请求队列目录（通知宿主进程轮询消费）。"""
    return home() / "runtime" / "toast"


def toast_lock_file() -> Path:
    """通知宿主进程单实例锁路径。"""
    return home() / ".toast.lock"


def approval_dir() -> Path:
    """「询问用户」确认结果目录（用户点击后的响应文件）。"""
    return home() / "runtime" / "approvals"


def approval_response_file(approval_id: str) -> Path:
    """某个确认请求的响应文件路径（id 只保留安全字符）。"""
    safe = "".join(ch for ch in approval_id if ch.isalnum() or ch in "-_")
    return approval_dir() / f"{safe or 'unknown'}.json"
