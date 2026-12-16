"""状态存储：监控进程与 AI 代理之间唯一的通信媒介。

设计要点
--------
* 写入是"临时文件 + os.replace"的原子替换，读者永远看不到半截 JSON。
* 读到损坏/非法状态时按 PAUSED 处理（fail-safe）：宁可误停，不可漏停。
* 写操作用独占文件锁串行化，允许多个进程（热键进程 + CLI）同时写。
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass

from .backends.filelock import exclusive_lock
from .paths import lock_file, state_file


class State:
    """状态的字符串常量。"""

    RUNNING = "running"
    PAUSED = "paused"
    LOCKED = "locked"


VALID_STATES = {State.RUNNING, State.PAUSED, State.LOCKED}

# 展示用中文标签，CLI 与诊断模块共用
STATE_LABEL = {
    State.RUNNING: "运行中",
    State.PAUSED: "已暂停",
    State.LOCKED: "已锁定",
}


@dataclass
class Snapshot:
    """某一时刻的状态快照。"""

    state: str = State.RUNNING
    reason: str = ""
    since: float = 0.0
    pid: int = 0
    seq: int = 0

    def to_dict(self) -> dict:
        """转为可 JSON 序列化的字典。"""
        return asdict(self)


def read_state() -> Snapshot:
    """读取当前状态。

    文件不存在 -> RUNNING；损坏/非法 -> PAUSED（fail-safe）。

    Returns:
        当前 Snapshot。
    """
    try:
        raw = state_file().read_text(encoding="utf-8")
        data = json.loads(raw)
    except FileNotFoundError:
        return Snapshot(state=State.RUNNING, since=time.time())
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return Snapshot(
            state=State.PAUSED, reason="corrupt_state_file", since=time.time()
        )

    if not isinstance(data, dict):
        return Snapshot(
            state=State.PAUSED, reason="invalid_state_file", since=time.time()
        )

    state = data.get("state")
    if state not in VALID_STATES:
        return Snapshot(
            state=State.PAUSED, reason="invalid_state_file", since=time.time()
        )

    try:
        return Snapshot(
            state=state,
            reason=str(data.get("reason", "") or ""),
            since=float(data.get("since", 0.0) or 0.0),
            pid=int(data.get("pid", 0) or 0),
            seq=int(data.get("seq", 0) or 0),
        )
    except (TypeError, ValueError):
        return Snapshot(
            state=State.PAUSED, reason="invalid_state_file", since=time.time()
        )


def write_state(state: str, reason: str = "") -> Snapshot:
    """原子写入新状态。

    Args:
        state: 必须是 VALID_STATES 之一。
        reason: 供审计的事件原因。

    Returns:
        写入后的 Snapshot。

    Raises:
        ValueError: state 非法。
        OSError: 落盘失败。
    """
    if state not in VALID_STATES:
        raise ValueError(f"unknown state: {state!r}")

    parent = state_file().parent
    parent.mkdir(parents=True, exist_ok=True)

    with exclusive_lock(lock_file()):
        current = read_state()
        snap = Snapshot(
            state=state,
            reason=reason,
            since=time.time(),
            pid=os.getpid(),
            seq=current.seq + 1,
        )
        fd, tmp = tempfile.mkstemp(dir=parent, prefix=".state-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(snap.to_dict(), fh, ensure_ascii=False, indent=2)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, state_file())
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
    return snap


def pause(reason: str = "cli") -> Snapshot:
    """切到暂停状态。"""
    return write_state(State.PAUSED, reason)


def resume(reason: str = "cli") -> Snapshot:
    """切到运行状态。"""
    return write_state(State.RUNNING, reason)


def lock(reason: str = "cli") -> Snapshot:
    """切到锁定状态（热键无法恢复）。"""
    return write_state(State.LOCKED, reason)
