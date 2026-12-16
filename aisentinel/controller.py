"""状态迁移编排 —— 修改运行状态的唯一入口。

CLI、热键监听以及规则引擎都调用 ``Controller``，而不是各自
"写状态 + 记日志 + 发通知"。这样保证：

* 每次迁移只写一次状态文件、记一条事件、发一条通知；
* ``locked`` 只能被 ``unlock`` 解除，``pause`` / ``resume`` 在锁定下被拒绝；
* 重复操作幂等：已在目标状态时 ``changed=False``，不递增 seq、不重复通知；
* 暂停/锁定时按配置触发 L1 强制挂起，恢复/解锁时恢复被挂起的进程。
"""

from __future__ import annotations

from dataclasses import dataclass

from .backends.notify import notify as send_notification
from .events import log_event
from .state import (
    Snapshot,
    State,
    read_state,
    write_state,
)
from .state import lock as lock_state
from .state import pause as pause_state
from .state import resume as resume_state


@dataclass(frozen=True)
class Transition:
    """一次状态迁移的结果。"""

    snapshot: Snapshot
    changed: bool


class LockedStateError(RuntimeError):
    """锁定状态下不允许 pause / resume。"""


class Controller:
    """面向用户操作的状态机服务。

    Args:
        sound: macOS 通知声音名；其他平台忽略。
    """

    def __init__(self, *, sound: str | None = None) -> None:
        self._sound = sound

    def pause(
        self, source: str = "cli", reason: str = "", *, notify: bool = True
    ) -> Transition:
        """RUNNING -> PAUSED；已暂停时幂等，锁定状态下拒绝。

        Args:
            source: 触发来源（cli / hotkey / rule 等），写入事件日志。
            reason: 状态原因，缺省同 source。
            notify: 是否弹系统通知。

        Returns:
            迁移结果；``changed`` 表示状态是否真的改变。

        Raises:
            LockedStateError: 当前处于 locked。
        """
        snap = read_state()
        if snap.state == State.LOCKED:
            raise LockedStateError("当前为锁定状态，请先执行 aisentinel unlock")
        if snap.state == State.PAUSED:
            return Transition(snap, False)
        new = pause_state(reason or source)
        log_event("paused", source=source, reason=reason or source)
        self._suspend_targets()
        if notify:
            self._notify(
                "AISentinel：AI 已暂停",
                "按全局热键、点右下角托盘「恢复 AI」，或执行 aisentinel resume 恢复",
            )
        return Transition(new, True)

    def resume(self, source: str = "cli", *, notify: bool = True) -> Transition:
        """PAUSED -> RUNNING；已运行时幂等，锁定状态下拒绝。

        Args:
            source: 触发来源。
            notify: 是否弹系统通知。

        Returns:
            迁移结果。

        Raises:
            LockedStateError: 当前处于 locked。
        """
        snap = read_state()
        if snap.state == State.LOCKED:
            raise LockedStateError("当前为锁定状态，请先执行 aisentinel unlock")
        if snap.state == State.RUNNING:
            return Transition(snap, False)
        new = resume_state(source)
        log_event("resumed", source=source)
        self._resume_targets()
        if notify:
            self._notify("AISentinel：AI 已恢复", "继续执行")
        return Transition(new, True)

    def lock(
        self, source: str = "cli", reason: str = "", *, notify: bool = True
    ) -> Transition:
        """任意非锁定状态 -> LOCKED；已锁定时幂等。

        Args:
            source: 触发来源。
            reason: 锁定原因，缺省同 source。
            notify: 是否弹系统通知。

        Returns:
            迁移结果。
        """
        snap = read_state()
        if snap.state == State.LOCKED:
            return Transition(snap, False)
        new = lock_state(reason or source)
        log_event("locked", source=source, reason=reason or source)
        self._suspend_targets()
        if notify:
            self._notify(
                "AISentinel：AI 已锁定",
                "需右键托盘选「解锁 AI」或执行 aisentinel unlock 解锁",
            )
        return Transition(new, True)

    def unlock(self, source: str = "cli", *, notify: bool = True) -> Transition:
        """LOCKED -> RUNNING；未锁定时幂等（不做任何修改）。

        Args:
            source: 触发来源。
            notify: 是否弹系统通知。

        Returns:
            迁移结果。
        """
        snap = read_state()
        if snap.state != State.LOCKED:
            return Transition(snap, False)
        new = write_state(State.RUNNING, f"{source}_unlock")
        log_event("unlocked", source=source)
        self._resume_targets()
        if notify:
            self._notify("AISentinel：已解锁", "AI 恢复运行")
        return Transition(new, True)

    def toggle(self, source: str = "hotkey", *, notify: bool = True) -> Transition:
        """热键单击语义：RUNNING <-> PAUSED；LOCKED 下不改变状态，只提示。

        Args:
            source: 触发来源。
            notify: 是否弹系统通知。

        Returns:
            迁移结果；锁定状态下 ``changed=False``。
        """
        snap = read_state()
        if snap.state == State.RUNNING:
            return self.pause(source, notify=notify)
        if snap.state == State.PAUSED:
            return self.resume(source, notify=notify)
        if notify:
            self._notify("AISentinel：处于锁定状态", "在终端执行 aisentinel unlock")
        return Transition(snap, False)

    def enforce_current(self) -> None:
        """按当前状态重新应用 L1 强制挂起（监听启动时调用）。"""
        if read_state().state == State.RUNNING:
            self._resume_targets()
        else:
            self._suspend_targets()

    def _suspend_targets(self) -> None:
        """L1 强制挂起；任何失败只记事件，不影响状态迁移。"""
        try:
            from .backends.process import enforce_pause

            suspended = enforce_pause()
            if suspended:
                log_event(
                    "processes_suspended",
                    pids=[pid for pid, _ in suspended],
                    names=[name for _, name in suspended],
                )
        except Exception as exc:  # noqa: BLE001 - 强制层失败不能拖垮暂停
            log_event("error", where="enforce_pause", error=repr(exc))

    def _resume_targets(self) -> None:
        """恢复被挂起的进程；任何失败只记事件。"""
        try:
            from .backends.process import enforce_resume

            resumed = enforce_resume()
            if resumed:
                log_event(
                    "processes_resumed",
                    pids=[pid for pid, _ in resumed],
                    names=[name for _, name in resumed],
                )
        except Exception as exc:  # noqa: BLE001
            log_event("error", where="enforce_resume", error=repr(exc))

    def _notify(self, title: str, message: str) -> None:
        """使用构造时配置的声音发送系统通知。"""
        send_notification(title, message, self._sound)
