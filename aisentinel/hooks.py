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

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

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
            source=source,
            rule=decision.rule,
            reason=reason_text,
        )
        return HookResult(
            exit_code=2,
            stderr=f"AISentinel 已拦截：{reason_text}（action={action}）",
            action=action,
            detail=detail,
            effect=decision.effect,
            reason=reason_text,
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
    if snap.state == State.PAUSED:
        message = "AISentinel：AI 操作已被用户暂停，请等用户恢复后再继续。"
    else:
        message = "AISentinel：AI 操作已被锁定，需用户执行 aisentinel unlock 解锁。"
    return HookResult(
        exit_code=2,
        stderr=message,
        action=action,
        detail=detail,
        effect=snap.state,
        reason=snap.reason,
    )
