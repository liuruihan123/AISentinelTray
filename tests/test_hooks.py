"""Hook 桥接测试（hooks.py）：工具映射、拦截/警告/暂停/锁定与 CLI 入口。"""

from __future__ import annotations

import io
import json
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
