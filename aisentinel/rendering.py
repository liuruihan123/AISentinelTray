"""把事件/活动记录渲染成人类可读文本（CLI 的 ``log`` 与图形日志窗口共用）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .activity import label_for as action_label
from .activity import status_label
from .activity import tail as activity_tail
from .events import tail

# 事件名 -> 中文标签
EVENT_LABELS: dict[str, str] = {
    "started": "监听启动",
    "stopped": "监听停止",
    "paused": "AI 已暂停",
    "resumed": "AI 已恢复",
    "locked": "AI 已锁定",
    "unlocked": "AI 已解锁",
    "action_blocked": "动作被拦截",
    "action_allowed": "动作放行",
    "processes_suspended": "进程已挂起",
    "processes_resumed": "进程已恢复",
    "error": "错误",
    "selfcheck_probe": "自检探针",
}

# 来源代码 -> 中文
SOURCE_LABELS: dict[str, str] = {
    "cli": "命令行",
    "hotkey": "热键",
    "hotkey_double": "热键双击",
    "rule": "规则引擎",
    "cli_unlock": "命令行解锁",
    "tray": "托盘",
    "ui": "设置界面",
}


def short_ts(ts: str) -> str:
    """把 ISO 时间压成 ``MM-DD HH:MM:SS`` 方便一行展示。"""
    try:
        return datetime.fromisoformat(ts).strftime("%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return str(ts)[:19]


def format_activity(rec: dict[str, Any]) -> str:
    """单条活动记录 -> 一行人类可读文本。"""
    status = str(rec.get("status") or "")
    label = str(rec.get("label") or action_label(str(rec.get("action") or "")))
    detail = str(rec.get("detail") or "")
    line = f"  {short_ts(str(rec.get('ts', '')))}  [{status_label(status)}]  {label}"
    if detail:
        line += f"  {detail}"
    reason = str(rec.get("reason") or "")
    rule = str(rec.get("rule") or "")
    if status in ("blocked", "locked") and reason:
        line += f"  （因：{SOURCE_LABELS.get(reason, reason)}）"
    elif status in ("warned", "denied") and reason:
        line += f"  （{reason}）"
    if rule and status in ("warned", "denied") and rule not in reason:
        line += f"  «规则:{rule}»"
    return line


def format_event(rec: dict[str, Any]) -> str:
    """单条系统事件 -> 一行人类可读文本。"""
    event = str(rec.get("event") or "")
    label = EVENT_LABELS.get(event, event)
    parts: list[str] = []
    if rec.get("source"):
        src = str(rec["source"])
        parts.append(f"来源={SOURCE_LABELS.get(src, src)}")
    if rec.get("action"):
        parts.append(f"动作={rec['action']}")
    if rec.get("detail"):
        parts.append(f"详情={rec['detail']}")
    if rec.get("reason") and rec.get("reason") != rec.get("source"):
        reason = str(rec["reason"])
        parts.append(f"原因={SOURCE_LABELS.get(reason, reason)}")
    if rec.get("names"):
        names = rec["names"]
        if isinstance(names, list):
            parts.append(f"进程={','.join(str(n) for n in names)}")
    if rec.get("error"):
        parts.append(f"错误={rec['error']}")
    suffix = f"  {'  '.join(parts)}" if parts else ""
    return f"  {short_ts(str(rec.get('ts', '')))}  {label} ({event}){suffix}"


def render_log_text(limit: int = 20, only: str = "all") -> str:
    """渲染最近日志（活动记录 + 系统事件）为多行文本。"""
    show_activity = only in ("all", "activity")
    show_events = only in ("all", "events")
    lines: list[str] = []

    if show_activity:
        acts = activity_tail(limit)
        lines.append(f"AI 活动记录（最近 {len(acts)} 条）")
        if acts:
            lines.extend(format_activity(rec) for rec in acts)
        else:
            lines.append("  暂无活动记录（AI 代理尚未调用 check()，或活动记录已关闭）")

    if show_events:
        # action_blocked 已在活动记录里以更清晰的形式展示，系统事件区只保留状态变化与异常
        events = [r for r in tail(500) if r.get("event") != "action_blocked"][-limit:]
        if lines:
            lines.append("")
        lines.append(f"系统事件（最近 {len(events)} 条）")
        if events:
            lines.extend(format_event(rec) for rec in events)
        else:
            lines.append("  暂无系统事件")

    return "\n".join(lines)
