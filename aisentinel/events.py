"""JSONL 事件日志：一行一个事件，按天分文件，启动时清理过期文件。

日志是审计的事实来源，读取统一走 ``tail()``；不在内存里维护第二份状态，
避免"磁盘写失败但内存有记录"这类不一致。
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .paths import log_dir


def _today_file() -> Path:
    """返回当天的日志文件路径。"""
    return log_dir() / f"events-{datetime.now():%Y-%m-%d}.jsonl"


def log_event(event: str, **fields: Any) -> dict[str, Any]:
    """追加一条事件。

    日志失败绝不能拖垮热键/拦截逻辑，因此写盘异常被静默吞掉。

    Args:
        event: 事件名，如 paused / action_blocked。
        **fields: 附加字段。

    Returns:
        生成的记录字典（即使写盘失败也返回）。
    """
    rec: dict[str, Any] = {
        "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "event": event,
        **fields,
    }
    line = json.dumps(rec, ensure_ascii=False, separators=(",", ":"))

    f = _today_file()
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass

    return rec


def prune(days: int = 14) -> list[str]:
    """删除超过 days 天的事件日志与活动日志文件。

    Args:
        days: 保留天数。

    Returns:
        被删除的文件名列表。
    """
    removed: list[str] = []
    cutoff = time.time() - days * 86400
    d = log_dir()
    if not d.exists():
        return removed
    for pattern in ("events-*.jsonl", "activity-*.jsonl"):
        for p in d.glob(pattern):
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
                    removed.append(p.name)
            except OSError:
                continue
    return removed


def tail(n: int = 20) -> list[dict[str, Any]]:
    """读取最近 n 条事件（跨天文件，坏行跳过）。

    Args:
        n: 返回条数。

    Returns:
        按时间升序的事件列表。
    """
    d = log_dir()
    if not d.exists():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(d.glob("events-*.jsonl")):
        try:
            lines = p.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out[-n:]
