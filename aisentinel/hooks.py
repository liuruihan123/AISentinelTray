"""Hook 桥接：让 WorkBuddy / Claude Code / CodeBuddy 的工具调用也经过 AISentinel。

这些客户端支持与 Claude Code 兼容的 ``PreToolUse`` Hook：在每次工具真正执行前，
把 ``{"hook_event_name": "PreToolUse", "tool_name": ..., "tool_input": ...}``
的 JSON 从 stdin 交给外部命令；命令退出码 ``2`` 表示阻止本次工具调用
（stderr 作为原因回传给 AI），退出码 ``0`` 表示放行。

``aisentinel hook pre-tool`` 把工具的入参翻译成 AISentinel 的动作名与
detail（如 ``Bash`` + ``command`` → ``shell.exec`` + 命令文本，``Read`` +
``file_path`` → ``file.read`` + 路径），再走与 ``guard.check()`` 完全相同的
判定链路：文件保护路径 → 高级正则规则 → 敏感保护项 → AI 权限，并尊重
暂停/锁定状态；命中拦截时返回退出码 2。

本模块不依赖 tkinter / 第三方库，可被轻量 Hook 可执行文件或
``python -m aisentinel hook pre-tool`` 直接调用。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import paths
from .activity import label_for
from .activity import record as record_activity
from .config import load_config
from .events import log_event
from .rules import evaluate
from .state import State, read_state

# ---------------------------------------------------------------------------
# 工具名 → 动作名
# ---------------------------------------------------------------------------
_SHELL_TOOLS = {
    "bash",
    "shell",
    "powershell",
    "pwsh",
    "cmd",
    "terminal",
    "execute",
    "exec",
    "run_command",
    "execute_command",
    "run_terminal_cmd",
    "run_shell_command",
}
_READ_TOOLS = {"read", "read_file", "readfile", "view", "view_file", "open_file"}
_WRITE_TOOLS = {
    "write",
    "write_file",
    "writefile",
    "create_file",
    "createfile",
    "save_file",
    "write_to_file",
}
_EDIT_TOOLS = {
    "edit",
    "edit_file",
    "editfile",
    "multiedit",
    "multi_edit",
    "replace",
    "replace_in_file",
    "str_replace",
    "strreplace",
    "str_replace_editor",
    "apply_patch",
    "patch",
    "notebookedit",
    "notebook_edit",
    "update_file",
    "insert_edit_into_file",
}
_DELETE_TOOLS = {
    "delete",
    "delete_file",
    "deletefile",
    "remove",
    "remove_file",
    "unlink",
}
_MOVE_TOOLS = {
    "move",
    "move_file",
    "movefile",
    "rename",
    "rename_file",
    "renamefile",
}
_SEARCH_TOOLS = {
    "glob",
    "grep",
    "ls",
    "list_dir",
    "list_files",
    "list_directory",
    "search_files",
    "ripgrep",
    "search",
    "find_files",
    "file_search",
}
_FETCH_TOOLS = {"webfetch", "web_fetch", "fetch", "http_get"}
_WEBSEARCH_TOOLS = {"websearch", "web_search", "search_web"}
_TASK_TOOLS = {"task", "agent", "subagent", "dispatch_agent"}
# 纯交互/待办类工具：不拦截也不写活动日志，避免噪音
_SKIP_TOOLS = {
    "todowrite",
    "todo_write",
    "askuserquestion",
    "ask_user_question",
    "enterplanmode",
    "exitplanmode",
}

_MAX_DETAIL = 1000
# 规则拦截通知的合并窗口（秒）：AI 连续重试被拦时只提醒一次，避免刷屏
_BLOCK_NOTIFY_INTERVAL = 8.0


def _send_block_notify(title: str, body: str) -> None:
    """弹系统通知；测试可替换此函数。通知失败不影响拦截。"""
    try:
        from .backends.notify import notify as send_notification

        send_notification(title, body)
    except Exception:  # noqa: BLE001 - 通知失败绝不能影响拦截
        pass


def _notify_blocked(action: str, reason: str) -> None:
    """规则拦截时提醒用户：这一步被拦下了，AI 仍可继续其它操作。

    在合并窗口内只弹一次；写标记失败或无权限时直接跳过，不影响拦截。
    """
    if os.environ.get("AISENTINEL_NO_TOAST") or os.environ.get("AISENTINEL_NO_NOTIFY"):
        return
    try:
        stamp = paths.home() / "runtime" / "block-notify.stamp"
        now = time.time()
        try:
            last = float(stamp.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            last = 0.0
        if now - last < _BLOCK_NOTIFY_INTERVAL:
            return
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(f"{now:.3f}", encoding="utf-8")
    except OSError:
        return
    label = label_for(action)
    body = (
        f"AI 尝试{label}，已阻止这一步（{reason}）。"
        "让 AI 继续就保持现状；按全局热键可暂停/恢复 AI。"
    )
    _send_block_notify("AISentinel：已拦截 AI 操作", body)


def _claim_state_notice() -> bool:
    """暂停/锁定提示的合并窗口：连续拦截只提醒一次，避免刷屏。"""
    if os.environ.get("AISENTINEL_NO_TOAST") or os.environ.get("AISENTINEL_NO_NOTIFY"):
        return False
    try:
        stamp = paths.home() / "runtime" / "state-notice.stamp"
        now = time.time()
        try:
            last = float(stamp.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            last = 0.0
        if now - last < _BLOCK_NOTIFY_INTERVAL:
            return False
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(f"{now:.3f}", encoding="utf-8")
        return True
    except OSError:
        return False


def _notify_state_blocked(state: State, reason: str) -> None:
    """AI 在暂停/锁定状态下被拦时，明确告诉用户如何恢复。

    暂停/锁定是有意的急停，此时不弹「允许继续」卡片（避免绕过急停），但必须
    让用户看到一条带恢复方法的通知，否则会陷入"被拦了却不知道怎么继续"。
    """
    if not _claim_state_notice():
        return
    try:
        combo = str(load_config().get("hotkey") or "<ctrl>+<shift>+p")
    except Exception:  # noqa: BLE001 - 配置损坏也要给出兜底提示
        combo = "<ctrl>+<shift>+p"
    detail = f"（{reason}）" if reason else ""
    if state == State.PAUSED:
        title = "AISentinel：AI 已暂停，操作被拦"
        body = (
            f"AI 想做的操作已阻止{detail}。"
            f"恢复方法：按热键 {combo}，或点右下角托盘图标选「恢复 AI」，"
            "或执行 aisentinel resume。"
        )
    else:
        title = "AISentinel：AI 已锁定，操作被拦"
        body = (
            f"AI 想做的操作已阻止{detail}。"
            "锁定需显式解锁：右键托盘选「解锁 AI」或执行 aisentinel unlock。"
        )
    _send_block_notify(title, body)


def _request_approval(
    action: str, detail: str, reason: str, timeout: float
) -> bool | None:
    """弹出确认卡片并等待用户点击。

    Args:
        action: 被询问的动作标识（browser.navigate / shell.exec 等）。
        detail: 动作详情（显示在卡片上，帮助用户判断）。
        reason: 命中原因（规则名 + 说明）。
        timeout: 等待秒数。

    Returns:
        True=用户点了「允许继续」；False=用户点了「拦截」；
        None=超时或无法弹出确认卡片（调用方按拦截处理）。
    """
    from . import paths, toast

    # 同一操作在短窗口内只问一次：WorkBuddy 对部分工具（如浏览器）会连续触发
    # 两次 Hook，第二次直接复用刚才用户的点击结果，避免重复弹卡片。
    key = hashlib.sha1(
        f"{action}\n{detail}\n{reason}".encode("utf-8", "replace")
    ).hexdigest()
    cache = paths.home() / "runtime" / "approval-cache.json"
    now = time.time()
    try:
        cached = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cached = None
    if (
        isinstance(cached, dict)
        and cached.get("key") == key
        and now - float(cached.get("ts") or 0.0) < 10.0
    ):
        result = cached.get("result")
        if result == "timeout":
            return None
        return bool(cached.get("approved"))

    approval_id = uuid.uuid4().hex
    snippet = detail if len(detail) <= 140 else detail[:140] + "…"
    body = (
        f"AI 想{label_for(action)}：{snippet}\n"
        f"{reason}\n"
        f"{int(timeout)} 秒内未选择将自动拦截。"
    )
    try:
        delivered = toast.request(
            "AISentinel：需要你确认",
            body,
            kind="paused",
            approval={"id": approval_id, "timeout": int(max(5, timeout))},
        )
    except Exception:  # noqa: BLE001 - 弹窗失败按拦截处理
        return None
    if not delivered:
        return None
    response = paths.approval_response_file(approval_id)
    deadline = time.monotonic() + max(1.0, timeout)
    while time.monotonic() < deadline:
        try:
            raw = response.read_text(encoding="utf-8")
        except OSError:
            time.sleep(0.08)
            continue
        with contextlib.suppress(OSError):
            response.unlink()
        try:
            data = json.loads(raw)
        except ValueError:
            return False
        answer = bool(data.get("approved")) if isinstance(data, dict) else False
        _remember_approval(cache, key, answer)
        return answer
    with contextlib.suppress(OSError):
        response.unlink()
    _remember_approval(cache, key, None)
    return None


def _remember_approval(cache: Path, key: str, approved: bool | None) -> None:
    """记录本次结果（允许 / 拒绝 / 超时），供同一操作的重复 Hook 调用复用（10 秒内有效）。"""
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_name(cache.name + ".tmp")
        if approved is None:
            payload = {
                "key": key,
                "result": "timeout",
                "approved": False,
                "ts": time.time(),
            }
        else:
            payload = {
                "key": key,
                "result": "allow" if approved else "deny",
                "approved": bool(approved),
                "ts": time.time(),
            }
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, cache)
    except OSError:
        pass


@dataclass(frozen=True)
class HookResult:
    """一次 PreToolUse 判定的结果（退出码 + 输出 + 决策字段）。"""

    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    action: str = ""
    detail: str = ""
    effect: str = ""
    reason: str = ""


def _first_text(mapping: Mapping[str, Any], *keys: str) -> str:
    """按顺序取第一个非空字符串（列表按空格拼接）。"""
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (list, tuple)):
            parts = [
                str(item)
                for item in value
                if isinstance(item, (str, int, float)) and str(item).strip()
            ]
            if parts:
                return " ".join(parts)
    return ""


def _compact(value: Any, limit: int = 400) -> str:
    """把任意结构压成一行紧凑 JSON（超长截断）。"""
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _clip(text: str) -> str:
    """限制 detail 长度，避免超大命令/文件列表把日志撑爆。"""
    return text if len(text) <= _MAX_DETAIL else text[:_MAX_DETAIL] + "…"


def _tool_slug(tool_name: str) -> str:
    """把未知工具名规范成动作后缀。"""
    slug = re.sub(r"[^a-z0-9_.-]+", "_", tool_name.strip().lower()).strip("_")
    return slug or "unknown"


# 常见浏览器自动化 MCP 前缀：WorkBuddy 内置浏览器 / Playwright / browser-use / DevTools
_BROWSER_PREFIXES = (
    "mcp__browser__",
    "mcp__playwright__",
    "mcp__browser_use__",
    "mcp__browseruse__",
    "mcp__chrome_devtools__",
)

# 动作词 → browser.* 子动作；按此顺序匹配，命中即停
_BROWSER_VERBS: tuple[tuple[str, frozenset[str]], ...] = (
    ("navigate", frozenset({"navigate", "goto", "back", "forward", "reload", "open"})),
    ("click", frozenset({"click", "dblclick"})),
    ("type", frozenset({"type", "fill", "input"})),
    ("key", frozenset({"key", "keypress", "keyboard", "press"})),
    ("scroll", frozenset({"scroll"})),
    ("hover", frozenset({"hover", "move"})),
    ("drag", frozenset({"drag"})),
    ("select", frozenset({"select", "choose"})),
    ("screenshot", frozenset({"screenshot", "snapshot"})),
    ("exec", frozenset({"execute", "evaluate", "eval", "script"})),
    ("tab", frozenset({"tab", "tabs", "window"})),
)


def _classify_browser_tool(
    tool_name: str, data: Mapping[str, Any]
) -> tuple[str, str] | None:
    """把浏览器自动化 MCP 工具映射为 ``browser.*`` 动作。

    例如 ``mcp__browser__tab_goto`` → ``browser.navigate``、``cua_click`` →
    ``browser.click``、``cua_type`` → ``browser.type``。detail 带上 URL / 文本 /
    选择器，让「敏感信息与危险操作」的 detail 正则与自定义规则也能命中具体页面。

    Returns:
        ``(action, detail)``；不是浏览器工具时返回 ``None``。
    """
    low = tool_name.strip().lower()
    name = ""
    for prefix in _BROWSER_PREFIXES:
        if low.startswith(prefix):
            name = low[len(prefix) :]
            break
    if not name:
        return None
    words = set(re.split(r"[^a-z0-9]+", name))
    verb = ""
    for candidate, keys in _BROWSER_VERBS:
        if words & keys:
            verb = candidate
            break
    if not verb:
        verb = _tool_slug(name)
    parts = [name]
    url = _first_text(data, "url", "uri", "href")
    if url:
        parts.append(url)
    target = _first_text(data, "text", "value", "selector", "element", "ref", "query")
    if target:
        parts.append(target)
    if len(parts) == 1 and data:
        parts.append(_compact(data))
    return f"browser.{verb}", _clip(" ".join(parts))


def classify_tool(tool_name: str, tool_input: Any = None) -> tuple[str, str]:
    """把客户端工具调用映射为 ``(action, detail)``。

    Args:
        tool_name: 工具名，如 ``Bash`` / ``Write`` / ``mcp__github__create_issue``。
        tool_input: 工具入参字典（或任意 JSON 值）。

    Returns:
        ``(action, detail)``；detail 为用于规则匹配和活动日志的文本。
    """
    tool = (tool_name or "").strip()
    lower = tool.lower()
    data: Mapping[str, Any] = tool_input if isinstance(tool_input, Mapping) else {}

    if lower in _SHELL_TOOLS:
        command = _first_text(data, "command", "cmd", "script", "commands", "code")
        if not command and not isinstance(tool_input, Mapping):
            command = _compact(tool_input)
        return "shell.exec", _clip(command)

    if lower in _READ_TOOLS:
        path = _first_text(
            data,
            "file_path",
            "filePath",
            "path",
            "notebook_path",
            "target_file",
            "file",
        )
        return "file.read", _clip(path or _compact(tool_input))

    if lower in _WRITE_TOOLS:
        path = _first_text(
            data,
            "file_path",
            "filePath",
            "path",
            "notebook_path",
            "target_file",
            "file",
        )
        return "file.write", _clip(path or _compact(tool_input))

    if lower in _EDIT_TOOLS:
        path = _first_text(
            data,
            "file_path",
            "filePath",
            "path",
            "notebook_path",
            "target_file",
            "file",
        )
        return "file.write", _clip(path or _compact(tool_input))

    if lower in _DELETE_TOOLS:
        path = _first_text(
            data, "file_path", "filePath", "path", "target_file", "file", "target"
        )
        return "file.delete", _clip(path or _compact(tool_input))

    if lower in _MOVE_TOOLS:
        src = _first_text(
            data, "source", "src", "old_path", "old_paths", "from", "from_path"
        )
        dst = _first_text(
            data, "destination", "dst", "new_path", "new_paths", "to", "to_path"
        )
        detail = f"{src} -> {dst}".strip(" ->") or _compact(tool_input)
        return "file.rename", _clip(detail)

    if lower in _SEARCH_TOOLS:
        path = _first_text(data, "path", "file_path", "directory", "dir", "cwd", "root")
        pattern = _first_text(data, "pattern", "query", "glob", "regex")
        detail = " ".join(part for part in (path, pattern) if part) or _compact(
            tool_input
        )
        return "file.search", _clip(detail)

    if lower in _FETCH_TOOLS:
        detail = _first_text(data, "url", "uri", "url_path") or _compact(tool_input)
        return "network.fetch", _clip(detail)

    if lower in _WEBSEARCH_TOOLS:
        detail = _first_text(data, "query", "q", "search_term") or _compact(tool_input)
        return "network.search", _clip(detail)

    if lower in _TASK_TOOLS:
        detail = _first_text(
            data, "description", "prompt", "task", "instruction"
        ) or _compact(tool_input)
        return "agent.task", _clip(detail)

    if not tool:
        return "", ""

    if lower.startswith("mcp__"):
        browser = _classify_browser_tool(tool, data)
        if browser is not None:
            return browser
        return f"mcp.{_tool_slug(tool)}", _clip(
            " ".join(
                part
                for part in (
                    tool,
                    _first_text(data, "path", "file_path"),
                    _compact(tool_input),
                )
                if part
            )
        )

    return f"tool.{_tool_slug(tool)}", _clip(_compact(tool_input))


def _json_system(message: str, reason: str) -> str:
    """构造允许执行但附带系统提示的 Hook 输出。"""
    payload = {
        "continue": True,
        "systemMessage": message,
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": reason,
        },
    }
    return json.dumps(payload, ensure_ascii=False)


def evaluate_pre_tool(
    payload: Mapping[str, Any] | None, *, source: str = "hook"
) -> HookResult:
    """处理一次 PreToolUse Hook 输入。

    判定与 ``guard.check()`` 一致：先规则/策略，再暂停/锁定状态；命中拦截返回
    退出码 2（stderr 为原因），警告返回退出码 0 + 带 systemMessage 的 JSON。

    Args:
        payload: 从 stdin 解析出的 Hook JSON。
        source: 写入事件日志的触发来源。

    Returns:
        HookResult（退出码、stdout/stderr 文本、动作与判定信息）。
    """
    if not isinstance(payload, Mapping):
        return HookResult(0)
    event = str(payload.get("hook_event_name") or "PreToolUse")
    if event and event.strip().lower() != "pretooluse":
        return HookResult(0)
    tool = str(payload.get("tool_name") or "").strip()
    if not tool or tool.lower() in _SKIP_TOOLS:
        return HookResult(0)

    action, detail = classify_tool(tool, payload.get("tool_input"))
    if not action:
        return HookResult(0)

    decision = evaluate(action, detail)
    reason_text = (
        f"命中规则「{decision.rule}」：{decision.message}"
        if decision.message
        else f"命中规则「{decision.rule}」"
    )

    if decision.effect in ("pause", "lock"):
        # 与 guard.check() 相同：复用 Controller，保证通知/日志/强制挂起一致
        from .controller import Controller, LockedStateError

        try:
            if decision.effect == "pause":
                Controller().pause(source, reason_text)
            else:
                Controller().lock(source, reason_text)
        except LockedStateError:
            pass

    snap = read_state()
    if decision.effect == "ask" and snap.state == State.RUNNING:
        timeout = float(load_config().get("approval_timeout", 60) or 60)
        approved = _request_approval(action, detail, reason_text, timeout)
        if approved is True:
            record_activity(
                action,
                detail=detail,
                status="approved",
                reason=reason_text,
                rule=decision.rule,
            )
            log_event(
                "action_approved",
                action=action,
                detail=detail,
                source=source,
                rule=decision.rule,
            )
            return HookResult(
                exit_code=0,
                stdout=_json_system(
                    "AISentinel：用户已点击「允许继续」，本次操作放行，请继续执行。",
                    f"用户已允许（{decision.rule}）",
                ),
                action=action,
                detail=detail,
                effect="ask",
                reason=reason_text,
            )
        why = (
            "用户点击了「拦截」"
            if approved is False
            else "等待用户确认超时或无法弹出确认卡片"
        )
        deny_reason = f"{reason_text}（{why}）"
        record_activity(
            action,
            detail=detail,
            status="denied",
            reason=deny_reason,
            rule=decision.rule,
        )
        log_event(
            "action_blocked",
            action=action,
            detail=detail,
            source=source,
            rule=decision.rule,
            reason=deny_reason,
        )
        return HookResult(
            exit_code=2,
            stderr=(
                f"AISentinel 已拦截：{deny_reason}（action={action}）。"
                "请等用户确认后再继续。"
            ),
            action=action,
            detail=detail,
            effect="ask",
            reason=deny_reason,
        )

    if decision.effect != "ask" and not decision.allowed:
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
            source=source,
            rule=decision.rule,
            reason=reason_text,
        )
        _notify_blocked(action, reason_text)
        return HookResult(
            exit_code=2,
            stderr=f"AISentinel 已拦截：{reason_text}（action={action}）",
            action=action,
            detail=detail,
            effect=decision.effect,
            reason=reason_text,
        )

    if snap.state == State.RUNNING:
        if decision.effect == "warn":
            record_activity(
                action,
                detail=detail,
                status="warned",
                reason=reason_text,
                rule=decision.rule,
            )
            return HookResult(
                exit_code=0,
                stdout=_json_system(f"AISentinel 警告：{reason_text}", reason_text),
                action=action,
                detail=detail,
                effect="warn",
                reason=reason_text,
            )
        if load_config().get("record_actions", True):
            record_activity(action, detail=detail, status="allowed")
        return HookResult(action=action, detail=detail, effect="allow")

    status = "blocked" if snap.state == State.PAUSED else "locked"
    record_activity(action, detail=detail, status=status, reason=snap.reason)
    log_event(
        "action_blocked",
        action=action,
        detail=detail,
        state=snap.state,
        source=source,
        reason=snap.reason,
    )
    _notify_state_blocked(snap.state, str(snap.reason or ""))
    if snap.state == State.PAUSED:
        message = (
            "AISentinel：AI 操作已被用户暂停，请等用户恢复后再继续。"
            "用户可按全局热键、点右下角托盘「恢复 AI」或执行 aisentinel resume。"
        )
    else:
        message = (
            "AISentinel：AI 操作已被锁定，需用户执行 aisentinel unlock 解锁"
            "（或右键托盘选「解锁 AI」）。"
        )
    return HookResult(
        exit_code=2,
        stderr=message,
        action=action,
        detail=detail,
        effect=snap.state,
        reason=snap.reason,
    )


# ---------------------------------------------------------------------------
# 客户端 Hook 自动注册（aisentinel hook install）
# ---------------------------------------------------------------------------
_CLIENT_CONFIGS = (
    ("WorkBuddy", ".workbuddy", "settings.json"),
    ("Claude Code", ".claude", "settings.json"),
    ("CodeBuddy", ".codebuddy", "settings.json"),
)


class HookInstallError(RuntimeError):
    """无法定位可用的 Hook 可执行文件。"""


def hook_command() -> str:
    """返回写入客户端设置文件的 PreToolUse 命令。

    * 冻结版（打包后的 ``AISentinel.exe`` / macOS 包）指向同目录的
      ``AISentinelHook( .exe )``，快且不依赖 Python；
    * 源码运行则使用当前解释器的 ``-m aisentinel hook pre-tool``。

    Raises:
        HookInstallError: 冻结版旁边缺少 Hook 可执行文件。
    """
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        suffix = ".exe" if os.name == "nt" else ""
        candidate = exe.with_name(f"AISentinelHook{suffix}")
        if not candidate.exists():
            raise HookInstallError(
                f"未找到 {candidate}（应与 {exe.name} 位于同一目录）；请使用完整发行包"
            )
        args = [str(candidate)]
    else:
        args = [sys.executable, "-m", "aisentinel", "hook", "pre-tool"]
    if os.name == "nt":
        # 客户端（WorkBuddy）通过 Git Bash 执行 Hook：路径若用反斜杠会被 bash
        # 当转义符吃掉（D:\E\... -> D:E...，exit 127），因此统一输出正斜杠。
        parts = [Path(args[0]).as_posix(), *args[1:]]
        return subprocess.list2cmdline(parts)
    return shlex.join(args)


def _entry_is_aisentinel(item: object) -> bool:
    """判断 PreToolUse 列表项是否已经引用了 AISentinel Hook。"""
    if not isinstance(item, dict):
        return False
    hooks = item.get("hooks")
    if not isinstance(hooks, list):
        return False
    for hook in hooks:
        if not isinstance(hook, dict):
            continue
        command = hook.get("command")
        if not isinstance(command, str):
            continue
        low = command.lower()
        if "aisentinelhook" in low or ("aisentinel" in low and "hook pre-tool" in low):
            return True
    return False


def install_client_hooks() -> tuple[int, list[str]]:
    """把 AISentinel Hook 注册进本机已存在用户设置文件的 AI 客户端。

    只改动 ``hooks.PreToolUse``：保留其它键与用户已有 Hook，旧 AISentinel 项会被
    替换为当前命令，写入前在旁侧生成 ``*.aisentinel-时间.bak`` 备份。

    Returns:
        ``(退出码, 提示行列表)``；没有发现客户端配置文件时提示行可能为空。
    """
    try:
        command = hook_command()
    except HookInstallError as exc:
        return 1, [f"[失败] {exc}"]

    entry = {
        "matcher": ".*",
        # 等待用户在确认卡片上点击最长可达 approval_timeout（默认 60s），
        # 因此给客户端留足 180s，避免「询问用户」在等待中被客户端提前杀掉
        "hooks": [{"type": "command", "command": command, "timeout": 180}],
    }
    lines: list[str] = []
    failed = False
    for label, folder, filename in _CLIENT_CONFIGS:
        settings = Path.home() / folder / filename
        if not settings.is_file():
            continue
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            lines.append(f"[跳过] {label}：{settings} 解析失败（{exc}）")
            failed = True
            continue
        if not isinstance(data, dict):
            lines.append(f"[跳过] {label}：{settings} 不是 JSON 对象")
            failed = True
            continue
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            hooks = {}
            data["hooks"] = hooks
        pre = hooks.get("PreToolUse")
        if not isinstance(pre, list):
            pre = []
            hooks["PreToolUse"] = pre
        kept = [item for item in pre if not _entry_is_aisentinel(item)]
        updated = [*kept, entry]
        if pre == updated:
            lines.append(f"[已配置] {label}：{settings}")
            continue
        hooks["PreToolUse"] = updated

        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = settings.with_name(f"{filename}.aisentinel-{stamp}.bak")
        seq = 1
        while backup.exists():
            backup = settings.with_name(f"{filename}.aisentinel-{stamp}-{seq}.bak")
            seq += 1
        try:
            shutil.copy2(settings, backup)
            tmp = settings.with_name(f"{filename}.tmp-aisentinel")
            tmp.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, settings)
        except OSError as exc:
            lines.append(f"[失败] {label}：写入 {settings} 失败（{exc}）")
            failed = True
            continue
        action = "已更新" if len(kept) != len(pre) else "已添加"
        lines.append(f"[{action}] {label}：{settings}（备份：{backup.name}）")
    return (1 if failed else 0), lines
