"""AI 代理侧的集成点：每个原子动作前调用一次 check()。

用法一（装饰器）：
    @guard("mouse.click", detail=lambda x, y: f"点击 ({x}, {y})")
    def click(x, y): ...

用法二（上下文管理器，适合一段代码）：
    with guarded("file.write", detail="写入 ~/notes.md"):
        ...

用法三（长循环里插入检查点）：
    for step in plan:
        check("agent.step", detail=step.describe())
        do(step)

每次调用会做三件事：
1. 用规则引擎判断是否命中高风险规则（block / pause / lock / warn）；
2. 状态为 paused / locked 时抛异常拦截；
3. 把动作写进活动日志（``logs/activity-*.jsonl``），供用户一眼看清 AI 干了什么。
"""

from __future__ import annotations

import functools
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Callable

from .activity import record as record_activity
from .config import load_config
from .events import log_event
from .rules import evaluate as evaluate_rules
from .state import Snapshot, State, read_state

DetailSpec = str | Callable[..., Any]


class SentinelBlocked(RuntimeError):
    """AI 动作被 Sentinel 拦下。"""


class PausedError(SentinelBlocked):
    """用户暂停了 AI 操作。"""


class LockedError(SentinelBlocked):
    """AI 操作被锁定，需 CLI 显式解锁。"""


class PolicyBlocked(SentinelBlocked):
    """动作命中高风险规则被拦截。"""


def _describe(action: str, detail: str) -> str:
    """拼出异常信息里的动作描述。"""
    return f"action={action}，{detail}" if detail else f"action={action}"


def check(
    action: str = "unnamed", *, detail: str = "", audit: bool = False
) -> Snapshot:
    """若处于暂停/锁定状态或命中规则则抛异常，否则返回当前快照。

    Args:
        action: 动作标识，如 ``mouse.click`` / ``shell.exec``。
        detail: 人类可读详情，如 ``点击 (120, 340)`` / ``rm -rf /``，
            同时用于规则匹配和活动日志展示。
        audit: 为 True 时把放行事件也写入系统事件日志（默认只写活动日志）。

    Returns:
        当前 Snapshot。

    Raises:
        PausedError: 状态为 paused。
        LockedError: 状态为 locked。
        PolicyBlocked: 命中规则且效果为 block / pause / lock。
    """
    decision = evaluate_rules(action, detail)
    reason_text = (
        f"命中规则「{decision.rule}」：{decision.message}"
        if decision.message
        else f"命中规则「{decision.rule}」"
    )

    if decision.effect in ("pause", "lock"):
        # 规则触发状态迁移：复用 Controller，保证通知/日志/强制挂起一致
        from .controller import Controller, LockedStateError

        try:
            if decision.effect == "pause":
                Controller().pause("rule", reason_text)
            else:
                Controller().lock("rule", reason_text)
        except LockedStateError:
            pass

    if not decision.allowed:
        record_activity(
            action,
            detail=detail,
            status="denied",
            reason=reason_text,
            rule=decision.rule,
        )
        log_event(
            "action_blocked",
            action=action,
            detail=detail,
            source="rule",
            rule=decision.rule,
            reason=reason_text,
        )
        raise PolicyBlocked(
            f"AI 动作被规则拦截（{_describe(action, detail)}）：{reason_text}"
        )

    snap = read_state()
    if snap.state == State.RUNNING:
        if decision.effect == "warn":
            record_activity(
                action,
                detail=detail,
                status="warned",
                reason=reason_text,
                rule=decision.rule,
            )
        elif load_config().get("record_actions", True):
            record_activity(action, detail=detail, status="allowed")
        if audit:
            log_event("action_allowed", action=action, detail=detail)
        return snap

    status = "blocked" if snap.state == State.PAUSED else "locked"
    record_activity(
        action,
        detail=detail,
        status=status,
        reason=snap.reason,
    )
    log_event(
        "action_blocked",
        action=action,
        detail=detail,
        state=snap.state,
        reason=snap.reason,
    )
    if snap.state == State.PAUSED:
        raise PausedError(
            f"AI 操作已被用户暂停（{_describe(action, detail)}）。"
            "按热键或执行 aisentinel resume 恢复。"
        )
    raise LockedError(
        f"AI 操作已被锁定（{_describe(action, detail)}）。执行 aisentinel unlock 解锁。"
    )


def guard(
    action: str, *, detail: DetailSpec = "", audit: bool = False
) -> Callable[[Callable], Callable]:
    """把 check() 包成函数装饰器。

    Args:
        action: 动作标识。
        detail: 固定详情字符串，或接收被装饰函数参数的 callable。
        audit: 是否记录放行事件到系统事件日志。

    Returns:
        装饰器。
    """

    def decorator(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            text = detail(*args, **kwargs) if callable(detail) else detail
            check(action, detail=str(text or ""), audit=audit)
            return fn(*args, **kwargs)

        return wrapper

    return decorator


@contextmanager
def guarded(action: str, *, detail: str = "", audit: bool = False) -> Iterator[None]:
    """把 check() 包成上下文管理器。

    Args:
        action: 动作标识。
        detail: 人类可读详情。
        audit: 是否记录放行事件到系统事件日志。

    Yields:
        None；进入上下文时已完成检查。
    """
    check(action, detail=detail, audit=audit)
    yield
