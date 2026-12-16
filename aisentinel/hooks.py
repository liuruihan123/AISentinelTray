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
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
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
        return subprocess.list2cmdline(args)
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
        "hooks": [{"type": "command", "command": command, "timeout": 10}],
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
