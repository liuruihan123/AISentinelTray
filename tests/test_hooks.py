"""Hook 桥接测试（hooks.py）：工具映射、拦截/警告/暂停/锁定与 CLI 入口。"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

from aisentinel import activity, cli, hooks
from aisentinel.config import save_config
from aisentinel.policy import save_policy
from aisentinel.state import State, read_state, write_state


@pytest.mark.parametrize(
    ("tool", "tool_input", "action", "needle"),
    [
        ("Bash", {"command": "git status"}, "shell.exec", "git status"),
        ("PowerShell", {"command": ["ls", "-la"]}, "shell.exec", "ls -la"),
        ("Read", {"file_path": "C:/proj/README.md"}, "file.read", "README.md"),
        (
            "Write",
            {"file_path": "/home/u/notes.txt", "content": "hi"},
            "file.write",
            "notes.txt",
        ),
        (
            "Edit",
            {"filePath": "src/app.py", "old_string": "a", "new_string": "b"},
            "file.write",
            "app.py",
        ),
        ("MultiEdit", {"path": "src/a.py"}, "file.write", "a.py"),
        ("NotebookEdit", {"notebook_path": "nb.ipynb"}, "file.write", "nb.ipynb"),
        ("Delete", {"path": "D:/tmp/a.log"}, "file.delete", "a.log"),
        (
            "Move",
            {"source": "a.txt", "destination": "b.txt"},
            "file.rename",
            "a.txt -> b.txt",
        ),
        ("Grep", {"pattern": "token", "path": "C:/proj"}, "file.search", "C:/proj"),
        ("Glob", {"pattern": "**/*.py"}, "file.search", "**/*.py"),
        ("WebFetch", {"url": "https://example.com/a"}, "network.fetch", "example.com"),
        ("WebSearch", {"query": "aisentinel"}, "network.search", "aisentinel"),
        ("Task", {"description": "整理桌面文件"}, "agent.task", "整理桌面文件"),
    ],
)
def test_classify_common_tools(
    tool: str, tool_input: dict, action: str, needle: str
) -> None:
    got_action, detail = hooks.classify_tool(tool, tool_input)
    assert got_action == action
    assert needle in detail


def test_classify_mcp_and_unknown_tools() -> None:
    action, detail = hooks.classify_tool(
        "mcp__filesystem__read_file", {"path": "/home/u/.env", "extra": 1}
    )
    assert action.startswith("mcp.mcp__filesystem")
    assert "/home/u/.env" in detail

    action, detail = hooks.classify_tool("SomeWeirdTool", {"foo": "bar"})
    assert action == "tool.someweirdtool"
    assert "bar" in detail

    assert hooks.classify_tool("", {}) == ("", "")


@pytest.mark.parametrize(
    ("tool", "tool_input", "action", "needle"),
    [
        (
            "mcp__browser__tab_goto",
            {"url": "https://example.com/account"},
            "browser.navigate",
            "example.com/account",
        ),
        (
            "mcp__browser__cua_click",
            {"selector": "#submit"},
            "browser.click",
            "#submit",
        ),
        ("mcp__browser__dom_cua_type", {"text": "hello"}, "browser.type", "hello"),
        (
            "mcp__browser__cua_keypress",
            {"keys": ["Enter"]},
            "browser.key",
            "keypress",
        ),
        ("mcp__browser__cua_scroll", {"direction": "down"}, "browser.scroll", "scroll"),
        ("mcp__browser__tab_screenshot", {}, "browser.screenshot", "screenshot"),
        (
            "mcp__browser__cua_execute",
            {"code": "document.title"},
            "browser.exec",
            "execute",
        ),
        ("mcp__browser__tabs_new", {"url": "https://a.test"}, "browser.tab", "a.test"),
        (
            "mcp__playwright__browser_click",
            {"element": "提交", "ref": "e3"},
            "browser.click",
            "提交",
        ),
    ],
)
def test_classify_browser_tools(
    tool: str, tool_input: dict, action: str, needle: str
) -> None:
    got_action, detail = hooks.classify_tool(tool, tool_input)
    assert got_action == action
    assert needle in detail


def test_browser_capability_blocks_browser_tools(isolated_home: Path) -> None:
    save_policy(capabilities={"browser": "block"})
    blocked = _pre("mcp__browser__tab_goto", {"url": "https://bank.example"})
    assert blocked.exit_code == 2
    assert blocked.action == "browser.navigate"
    assert "权限：浏览器操作" in blocked.reason
    assert "已拦截" in blocked.stderr
    # 只限制浏览器，其他类别照常放行
    allowed = _pre("Read", {"file_path": "C:/proj/README.md"})
    assert allowed.exit_code == 0


def _pre(tool: str, tool_input: dict) -> hooks.HookResult:
    return hooks.evaluate_pre_tool(
        {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
    )


def _activities() -> list[dict]:
    return activity.tail(100)


def test_hook_allows_safe_action_and_logs() -> None:
    result = _pre("Bash", {"command": "git status"})
    assert result.exit_code == 0
    assert result.effect == "allow"
    assert result.stderr == ""
    rows = _activities()
    assert rows and rows[-1]["action"] == "shell.exec"
    assert rows[-1]["status"] == "allowed"


def test_hook_skips_ui_tools_and_other_events() -> None:
    before = len(_activities())
    assert _pre("TodoWrite", {"todos": []}).exit_code == 0
    assert _pre("AskUserQuestion", {"question": "?"}).exit_code == 0
    other = hooks.evaluate_pre_tool(
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        }
    )
    assert other.exit_code == 0
    assert len(_activities()) == before


def test_hook_blocks_credentials_read() -> None:
    result = _pre("Read", {"file_path": "/home/u/.ssh/id_rsa"})
    assert result.exit_code == 2
    assert result.effect == "block"
    assert "密钥与登录凭据" in result.reason
    assert "已拦截" in result.stderr
    rows = _activities()
    assert rows[-1]["status"] == "denied"
    assert rows[-1]["action"] == "file.read"


def test_hook_blocks_dangerous_command_rule() -> None:
    result = _pre("Bash", {"command": "rm -rf /"})
    assert result.exit_code == 2
    assert result.effect == "block"
    assert "rm" in result.reason or "根目录" in result.reason


def test_hook_warns_personal_docs_but_allows() -> None:
    result = _pre("Write", {"file_path": "/home/u/Documents/日记.md"})
    assert result.exit_code == 0
    assert result.effect == "warn"
    payload = json.loads(result.stdout)
    assert payload["continue"] is True
    assert payload["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert "AISentinel" in payload["systemMessage"]
    rows = _activities()
    assert rows[-1]["status"] == "warned"


def test_hook_lock_effect_changes_state_and_blocks() -> None:
    # 危险系统操作默认为「询问用户」，这里显式改为「锁定 AI」验证锁定链路
    save_policy(presets={"dangerous_system": "lock"})
    result = _pre("Bash", {"command": "mkfs.ext4 /dev/sdb1"})
    assert result.exit_code == 2
    assert result.effect == "lock"
    assert read_state().state == State.LOCKED
    assert rows_last()["status"] == "denied"


def rows_last() -> dict:
    return _activities()[-1]


def test_hook_policy_pause_effect_pauses_and_blocks() -> None:
    save_policy(capabilities={"shell": "pause"})
    result = _pre("Bash", {"command": "git status"})
    assert result.exit_code == 2
    assert result.effect == "pause"
    assert read_state().state == State.PAUSED
    assert "执行终端命令" in result.reason


def test_hook_respects_paused_and_locked_state() -> None:
    write_state(State.PAUSED, "user")
    result = _pre("Read", {"file_path": "C:/proj/README.md"})
    assert result.exit_code == 2
    assert result.effect == "paused"
    assert "暂停" in result.stderr
    assert _activities()[-1]["status"] == "blocked"

    write_state(State.LOCKED, "user")
    result = _pre("Bash", {"command": "git status"})
    assert result.exit_code == 2
    assert result.effect == "locked"
    assert "锁定" in result.stderr
    assert _activities()[-1]["status"] == "locked"


def test_hook_mcp_input_scans_sensitive_path() -> None:
    result = _pre(
        "mcp__filesystem__read_file", {"path": "C:/Users/me/.aws/credentials"}
    )
    assert result.exit_code == 2
    assert "密钥与登录凭据" in result.reason


def test_hook_disabled_rules_engine_allows_everything() -> None:
    save_config({"rules_enabled": False})
    result = _pre("Read", {"file_path": "/home/u/.ssh/id_rsa"})
    assert result.exit_code == 0
    assert result.effect == "allow"


def test_cmd_hook_reads_stdin_and_returns_exit_code(
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "git status"},
        }
    )
    old_stdin = cli.sys.stdin
    cli.sys.stdin = io.StringIO(payload)  # 无 .buffer 的文本流也兼容
    try:
        rc = cli.main(["hook", "pre-tool"])
    finally:
        cli.sys.stdin = old_stdin
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.err == ""

    blocked = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Read",
            "tool_input": {"file_path": "/home/u/.ssh/id_rsa"},
        }
    )
    old_stdin = cli.sys.stdin
    cli.sys.stdin = io.StringIO(blocked)
    try:
        rc = cli.main(["hook", "pre-tool"])
    finally:
        cli.sys.stdin = old_stdin
    assert rc == 2
    assert "已拦截" in capsys.readouterr().err


def test_cmd_hook_tolerates_bad_json(capsys: pytest.CaptureFixture[str]) -> None:
    old_stdin = cli.sys.stdin
    cli.sys.stdin = io.StringIO("{not json")
    try:
        rc = cli.main(["hook", "pre-tool"])
    finally:
        cli.sys.stdin = old_stdin
    assert rc == 0
    assert capsys.readouterr().out == ""


def test_hook_install_registers_and_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    wb = tmp_path / ".workbuddy"
    wb.mkdir()
    settings = wb / "settings.json"
    original = {
        "theme": "dark",
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Write",
                    "hooks": [{"type": "command", "command": "echo hi"}],
                }
            ]
        },
    }
    settings.write_text(
        json.dumps(original, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    rc = cli.main(["hook", "install"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "WorkBuddy" in out and "已添加" in out

    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["theme"] == "dark"
    pre = data["hooks"]["PreToolUse"]
    assert len(pre) == 2
    assert pre[0]["hooks"][0]["command"] == "echo hi"
    command = pre[1]["hooks"][0]["command"]
    assert "hook pre-tool" in command
    backups = list(wb.glob("settings.json.aisentinel-*.bak"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text(encoding="utf-8")) == original

    # 再次安装：不重复添加、不再产生新备份
    rc = cli.main(["hook", "install"])
    assert rc == 0
    assert "已配置" in capsys.readouterr().out
    data2 = json.loads(settings.read_text(encoding="utf-8"))
    assert len(data2["hooks"]["PreToolUse"]) == 2
    assert len(list(wb.glob("settings.json.aisentinel-*.bak"))) == 1


def test_hook_install_updates_old_command_and_skips_bad_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    wb = tmp_path / ".workbuddy"
    wb.mkdir()
    wb.joinpath("settings.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": ".*",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "/old/venv/bin/python -m aisentinel hook pre-tool",
                                }
                            ],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    cc = tmp_path / ".claude"
    cc.mkdir()
    cc.joinpath("settings.json").write_text("{broken", encoding="utf-8")

    rc = cli.main(["hook", "install"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "已更新" in out and "Claude Code" in out and "解析失败" in out
    data = json.loads(wb.joinpath("settings.json").read_text(encoding="utf-8"))
    pre = data["hooks"]["PreToolUse"]
    assert len(pre) == 1
    assert "/old/venv" not in pre[0]["hooks"][0]["command"]
    assert cc.joinpath("settings.json").read_text(encoding="utf-8") == "{broken"


def test_hook_install_requires_sibling_hook_when_frozen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    wb = tmp_path / ".workbuddy"
    wb.mkdir()
    settings = wb / "settings.json"
    settings.write_text('{"hooks": {}}', encoding="utf-8")
    exe = tmp_path / "bin" / "AISentinel"
    exe.parent.mkdir()
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))

    rc = cli.main(["hook", "install"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "AISentinelHook" in out
    assert settings.read_text(encoding="utf-8") == '{"hooks": {}}'


def test_hook_command_uses_forward_slashes_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WorkBuddy 用 Git Bash 执行 Hook，反斜杠路径会被 bash 吃掉导致 exit 127。"""
    if os.name != "nt":
        pytest.skip("仅 Windows 路径格式")
    exe = tmp_path / "dist" / "AISentinel.exe"
    exe.parent.mkdir()
    hook = exe.with_name("AISentinelHook.exe")
    hook.write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    command = hooks.hook_command()
    assert "\\" not in command
    assert ":/" in command
    assert command.endswith("AISentinelHook.exe")


def test_hook_ask_approved_lets_action_continue(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_policy(capabilities={"browser": "ask"})
    calls: list[tuple[str, str, str, float]] = []

    def fake_approval(action: str, detail: str, reason: str, timeout: float) -> bool:
        calls.append((action, detail, reason, timeout))
        return True

    monkeypatch.setattr(hooks, "_request_approval", fake_approval)
    result = _pre("mcp__browser__tab_goto", {"url": "https://example.org"})
    assert result.exit_code == 0
    assert result.effect == "ask"
    assert result.action == "browser.navigate"
    assert "允许继续" in result.stdout
    assert calls and calls[0][0] == "browser.navigate"
    assert calls[0][3] == 60.0  # 默认 approval_timeout
    last = _activities()[-1]
    assert last["status"] == "approved"
    assert last["action"] == "browser.navigate"


def test_hook_ask_denied_and_timeout_block_with_reason(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_policy(capabilities={"browser": "ask"})
    monkeypatch.setattr(hooks, "_request_approval", lambda *_a: False)
    denied = _pre("mcp__browser__tab_goto", {"url": "https://example.org"})
    assert denied.exit_code == 2
    assert "用户点击了「拦截」" in denied.stderr
    assert _activities()[-1]["status"] == "denied"

    monkeypatch.setattr(hooks, "_request_approval", lambda *_a: None)
    timeout = _pre("mcp__browser__tab_goto", {"url": "https://example.org"})
    assert timeout.exit_code == 2
    assert "超时" in timeout.stderr


def test_hook_ask_is_skipped_when_paused(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save_policy(capabilities={"browser": "ask"})
    write_state(State.PAUSED, "test")

    def boom(*_args: object) -> bool:
        raise AssertionError("暂停状态下不应弹确认卡片")

    monkeypatch.setattr(hooks, "_request_approval", boom)
    result = _pre("mcp__browser__tab_goto", {"url": "https://example.org"})
    assert result.exit_code == 2
    assert "暂停" in result.stderr


def test_request_approval_polls_user_response(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aisentinel import toast
    from aisentinel.paths import approval_response_file

    seen: dict = {}

    def fake_request(
        title: str,
        message: str,
        *,
        kind: str | None = None,
        approval: dict | None = None,
    ) -> bool:
        seen.update(title=title, message=message, kind=kind, approval=approval)
        response = approval_response_file(approval["id"])
        response.parent.mkdir(parents=True, exist_ok=True)
        response.write_text(json.dumps({"approved": True, "ts": 0}), encoding="utf-8")
        return True

    monkeypatch.setattr(toast, "request", fake_request)
    ok = hooks._request_approval(
        "browser.navigate",
        "tab_goto https://example.org",
        "命中规则「权限：浏览器操作」",
        2.0,
    )
    assert ok is True
    assert seen["approval"]["id"] and seen["approval"]["timeout"] == 5
    assert seen["kind"] == "paused"
    assert "需要你确认" in seen["title"]
    assert "https://example.org" in seen["message"]
    assert not approval_response_file(seen["approval"]["id"]).exists()


def test_block_notify_is_throttled(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[str, str]] = []
    monkeypatch.delenv("AISENTINEL_NO_TOAST", raising=False)
    monkeypatch.setattr(
        hooks, "_send_block_notify", lambda title, body: sent.append((title, body))
    )
    hooks._notify_blocked("file.read", "命中规则「保护项：密钥与登录凭据」")
    hooks._notify_blocked("file.read", "命中规则「保护项：密钥与登录凭据」")
    assert len(sent) == 1
    assert "已拦截" in sent[0][0]
    assert "继续" in sent[0][1]
    assert "读取文件" in sent[0][1]


def test_paused_block_notifies_with_recovery_hint(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """暂停状态下被拦要弹通知，且明确告知三种恢复方式。"""
    sent: list[tuple[str, str]] = []
    monkeypatch.delenv("AISENTINEL_NO_TOAST", raising=False)
    monkeypatch.delenv("AISENTINEL_NO_NOTIFY", raising=False)
    monkeypatch.setattr(
        hooks, "_send_block_notify", lambda title, body: sent.append((title, body))
    )
    save_policy(capabilities={"shell": "ask"})
    write_state(State.PAUSED, "test-pause")

    result = _pre("Bash", {"command": "echo hi"})

    assert result.exit_code == 2
    assert "暂停" in result.stderr
    assert len(sent) == 1
    assert "已暂停" in sent[0][0]
    for hint in ("热键", "恢复 AI", "aisentinel resume"):
        assert hint in sent[0][1]


def test_locked_block_notifies_with_unlock_hint(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[str, str]] = []
    monkeypatch.delenv("AISENTINEL_NO_TOAST", raising=False)
    monkeypatch.delenv("AISENTINEL_NO_NOTIFY", raising=False)
    monkeypatch.setattr(
        hooks, "_send_block_notify", lambda title, body: sent.append((title, body))
    )
    save_policy(capabilities={"shell": "ask"})
    write_state(State.LOCKED, "test-lock")

    result = _pre("Bash", {"command": "echo hi"})

    assert result.exit_code == 2
    assert "锁定" in result.stderr
    assert len(sent) == 1
    assert "已锁定" in sent[0][0]
    assert "aisentinel unlock" in sent[0][1]


def test_state_notice_is_throttled(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[str, str]] = []
    monkeypatch.delenv("AISENTINEL_NO_TOAST", raising=False)
    monkeypatch.delenv("AISENTINEL_NO_NOTIFY", raising=False)
    monkeypatch.setattr(
        hooks, "_send_block_notify", lambda title, body: sent.append((title, body))
    )
    hooks._notify_state_blocked(State.PAUSED, "原因一")
    hooks._notify_state_blocked(State.PAUSED, "原因二")
    assert len(sent) == 1


def test_request_approval_dedupes_repeated_hook(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aisentinel import toast
    from aisentinel.paths import approval_response_file

    calls: list[str] = []
    answers = iter([True, False])

    def fake_request(
        title: str,
        message: str,
        *,
        kind: str | None = None,
        approval: dict | None = None,
    ) -> bool:
        calls.append(approval["id"])
        response = approval_response_file(approval["id"])
        response.parent.mkdir(parents=True, exist_ok=True)
        response.write_text(
            json.dumps({"approved": next(answers), "ts": 0}), encoding="utf-8"
        )
        return True

    monkeypatch.setattr(toast, "request", fake_request)
    args = (
        "browser.navigate",
        "tab_goto https://example.org",
        "命中规则「权限：浏览器操作」",
        2.0,
    )
    assert hooks._request_approval(*args) is True
    # 同一操作的第二次 Hook（10 秒内）直接复用点击结果，不再弹卡片
    assert hooks._request_approval(*args) is True
    assert len(calls) == 1
    # 不同操作（详情不同）需要重新询问，且拒绝结果同样被缓存
    other = ("browser.navigate", "tab_goto https://example.com", args[2], 2.0)
    assert hooks._request_approval(*other) is False
    assert hooks._request_approval(*other) is False
    assert len(calls) == 2


def test_request_approval_cache_expires(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aisentinel import paths, toast
    from aisentinel.paths import approval_response_file

    calls: list[str] = []

    def fake_request(
        title: str,
        message: str,
        *,
        kind: str | None = None,
        approval: dict | None = None,
    ) -> bool:
        calls.append(approval["id"])
        response = approval_response_file(approval["id"])
        response.parent.mkdir(parents=True, exist_ok=True)
        response.write_text(json.dumps({"approved": True, "ts": 0}), encoding="utf-8")
        return True

    monkeypatch.setattr(toast, "request", fake_request)
    args = ("browser.navigate", "tab_goto https://example.org", "命中规则", 2.0)
    assert hooks._request_approval(*args) is True
    cache = paths.home() / "runtime" / "approval-cache.json"
    data = json.loads(cache.read_text(encoding="utf-8"))
    data["ts"] = 0  # 让缓存过期
    cache.write_text(json.dumps(data), encoding="utf-8")
    assert hooks._request_approval(*args) is True
    assert len(calls) == 2


def test_request_approval_caches_timeout_for_duplicate_hook(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aisentinel import toast

    calls: list[str] = []

    def fake_request(
        title: str,
        message: str,
        *,
        kind: str | None = None,
        approval: dict | None = None,
    ) -> bool:
        calls.append(approval["id"])
        return True  # 卡片已投递，但用户始终没有点击

    monkeypatch.setattr(toast, "request", fake_request)
    args = ("browser.navigate", "tab_goto https://example.org", "命中规则", 1.0)
    assert hooks._request_approval(*args) is None
    # 超时后重复 Hook 立即判定失败，不再弹第二张卡片、不再等一轮超时
    assert hooks._request_approval(*args) is None
    assert len(calls) == 1
