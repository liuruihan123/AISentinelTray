"""AI 活动日志：面向用户的可读记录 —— "AI 在电脑上到底干了什么"。

与 ``events-*.jsonl``（系统状态事件：暂停/恢复/锁定）分开存放：

* 一条动作一行 JSONL，字段固定：ts / action / label / detail / status / reason / rule
* status: allowed=已执行 / warned=已执行(规则警告) / blocked=已拦截(暂停) /
  locked=已拦截(锁定) / denied=已拦截(规则)
* 相同 ``(action, detail, status)`` 在去抖窗口内连续出现只记一次，
  避免 AI 暂停时空转循环把日志刷爆。

文件按天分：``logs/activity-YYYY-MM-DD.jsonl``。
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import load_config
from .paths import log_dir

ACTION_LABELS: dict[str, str] = {
    "mouse.click": "鼠标点击",
    "mouse.move": "移动鼠标",
    "mouse.scroll": "滚轮",
    "mouse.drag": "拖拽",
    "keyboard.type": "键盘输入",
    "keyboard.press": "按键",
    "keyboard.hotkey": "组合键",
    "clipboard.read": "读取剪贴板",
    "clipboard.write": "写入剪贴板",
    "file.read": "读取文件",
    "file.write": "写入文件",
    "file.delete": "删除文件",
    "file.rename": "重命名文件",
    "file.search": "搜索文件",
    "shell.exec": "执行命令",
    "shell.command": "执行命令",
    "browser.open": "打开网页",
    "browser.navigate": "打开网页",
    "browser.click": "网页点击",
    "browser.type": "网页输入",
    "browser.key": "网页按键",
    "browser.scroll": "网页滚动",
    "browser.hover": "网页悬停",
    "browser.drag": "网页拖拽",
    "browser.select": "网页选择",
    "browser.screenshot": "网页截图",
    "browser.exec": "网页内执行脚本",
    "browser.tab": "操作浏览器标签页",
    "network.request": "网络请求",
    "network.fetch": "抓取网页",
    "network.search": "网络搜索",
    "agent.task": "派生子任务",
    "screen.capture": "截屏",
    "app.launch": "启动应用",
    "app.switch": "切换应用",
    "camera.open": "打开摄像头",
    "camera.capture": "摄像头拍照",
    "microphone.record": "麦克风录音",
    "mic.record": "麦克风录音",
    "audio.record": "录音",
    "system.settings": "修改系统设置",
    "registry.write": "修改注册表",
    "power.shutdown": "关机/重启",
    "process.kill": "结束进程",
    "disk.format": "格式化磁盘",
    "agent.step": "任务步骤",
}

STATUS_LABELS: dict[str, str] = {
    "allowed": "已执行",
    "warned": "已执行·警告",
    "approved": "已执行·用户允许",
    "blocked": "已拦截·暂停",
    "locked": "已拦截·锁定",
    "denied": "已拦截·规则",
}


def label_for(action: str) -> str:
    """把动作标识翻译成中文名；未知动作回退为原标识。"""
    return ACTION_LABELS.get(action, action)


def status_label(status: str) -> str:
    """把状态代码翻译成中文展示标签。"""
    return STATUS_LABELS.get(status, status)


def _today_file() -> Path:
    """当天的活动日志文件路径。"""
    return log_dir() / f"activity-{datetime.now():%Y-%m-%d}.jsonl"


_dedupe_lock = threading.Lock()
_last_emit: dict[tuple[str, str, str], float] = {}


def record(
    action: str,
    *,
    detail: str = "",
    status: str = "allowed",
    reason: str = "",
    rule: str = "",
    dedupe: bool = True,
) -> dict[str, Any] | None:
    """追加一条 AI 活动记录。

    写盘失败静默吞掉 —— 日志不能拖垮拦截逻辑。

    Args:
        action: 动作标识，如 ``mouse.click``。
        detail: 人类可读详情，如 ``点击 (120, 340)``。
        status: allowed / warned / blocked / locked / denied。
        reason: 被拦截或警告的原因。
        rule: 命中的规则名（规则触发时有）。
        dedupe: 是否按去抖窗口合并连续重复动作。

    Returns:
        写入的记录；被去抖跳过时返回 None。
    """
    if dedupe:
        window = float(load_config().get("action_dedupe_window", 1.0) or 0.0)
        key = (action, detail, status)
        now = time.monotonic()
        with _dedupe_lock:
            last = _last_emit.get(key)
            if last is not None and window > 0 and now - last < window:
                return None
            _last_emit[key] = now

    rec: dict[str, Any] = {
        "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "action": action,
        "label": label_for(action),
        "detail": detail,
        "status": status,
        "reason": reason,
        "rule": rule,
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


def tail(n: int = 20) -> list[dict[str, Any]]:
    """读取最近 n 条活动（跨天文件，坏行跳过）。

    Args:
        n: 返回条数。

    Returns:
        按时间升序的活动记录列表。
    """
    d = log_dir()
    if not d.exists():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(d.glob("activity-*.jsonl")):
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
