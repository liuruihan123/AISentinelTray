"""CLI 新命令测试：rules / log 可读展示 / 自检。"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

from aisentinel import activity
from aisentinel.cli import main
from aisentinel.guard import PausedError, check


def test_rules_list_and_test(isolated_home: Path, capsys) -> None:
    assert main(["rules", "list"]) == 0
    out = capsys.readouterr().out
    assert "禁止递归删除根目录" in out

    assert main(["rules", "test", "shell.exec", "rm -rf /"]) == 0
    assert "[block]" in capsys.readouterr().out

    assert main(["rules", "test", "mouse.click", "点击 (1, 2)"]) == 0
    assert "[allow]" in capsys.readouterr().out


def test_rules_init_creates_file(isolated_home: Path, capsys) -> None:
    assert main(["rules", "init"]) == 0
    assert (isolated_home / "rules.json").exists()
    assert main(["rules", "init"]) == 1
    assert main(["rules", "init", "--force"]) == 0


def test_rules_list_and_test_include_protected_paths(
    isolated_home: Path, capsys
) -> None:
    from aisentinel.rules import save_protected_paths

    save_protected_paths([{"path": "D:/Vault", "ops": "all", "effect": "block"}])
    assert main(["rules", "list"]) == 0
    out = capsys.readouterr().out
    assert "受保护路径" in out and "D:/Vault" in out and "范围=全部操作" in out
    assert "禁止递归删除根目录" in out

    assert main(["rules", "test", "file.read", "读取 D:/Vault/a.txt"]) == 0
    out = capsys.readouterr().out
    assert "[block]" in out and "保护路径" in out

    assert main(["rules", "init", "--force"]) == 0
    assert (isolated_home / "rules.json").exists()


def test_log_shows_clear_activity_lines(isolated_home: Path, capsys) -> None:
    activity._last_emit.clear()
    check("mouse.click", detail="点击 (120, 340)")
    assert main(["log", "-n", "5"]) == 0
    out = capsys.readouterr().out
    assert "AI 活动记录" in out
    assert "[已执行]" in out
    assert "鼠标点击" in out
    assert "点击 (120, 340)" in out


def test_log_shows_blocked_with_reason(isolated_home: Path, capsys) -> None:
    activity._last_emit.clear()
    main(["pause", "--no-notify"])
    with contextlib.suppress(PausedError):
        check("shell.exec", detail="执行 git push")
    assert main(["log", "-n", "5", "--only", "activity"]) == 0
    out = capsys.readouterr().out
    assert "[已拦截·暂停]" in out
    assert "执行命令" in out
    assert "执行 git push" in out
    assert "命令行" in out


def test_autostart_status_runs(isolated_home: Path, capsys) -> None:
    assert main(["autostart", "status"]) == 0
    assert "开机自启" in capsys.readouterr().out


def test_policy_cli_show_set_reset(isolated_home: Path, capsys) -> None:
    assert main(["policy", "show"]) == 0
    out = capsys.readouterr().out
    assert "AI 权限" in out and "执行终端命令" in out
    assert "密钥与登录凭据" in out and "默认策略" in out

    assert main(["policy", "set", "shell", "pause"]) == 0
    out = capsys.readouterr().out
    assert "执行终端命令" in out and "暂停 AI" in out and "即时生效" in out
    assert main(["rules", "test", "shell.exec", "git status"]) == 0
    out = capsys.readouterr().out
    assert "[pause]" in out and "权限" in out

    assert main(["policy", "set", "credentials", "allow"]) == 0
    capsys.readouterr()
    assert (
        main(
            [
                "rules",
                "test",
                "file.read",
                "读取 C:/Users/Alice/.aws/credentials",
            ]
        )
        == 0
    )
    assert "[allow]" in capsys.readouterr().out

    # 非法 ID / 处理方式报错且不写入
    assert main(["policy", "set", "nope", "pause"]) == 1
    assert "未知" in capsys.readouterr().err
    assert main(["policy", "set", "shell", "boom"]) == 1
    assert "无效" in capsys.readouterr().err

    assert main(["policy", "show", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["capabilities"]["shell"] == "pause"
    assert data["presets"]["credentials"] == "allow"

    assert main(["policy", "reset"]) == 0
    assert "已删除策略文件" in capsys.readouterr().out
    assert main(["policy", "reset"]) == 0
    assert "不存在" in capsys.readouterr().out
    assert main(["policy", "show"]) == 0
    assert "默认策略" in capsys.readouterr().out


def test_agents_cli_and_watch_agents_config(
    isolated_home: Path, capsys, monkeypatch
) -> None:
    import aisentinel.agents as agents_mod
    from aisentinel.config import load_config

    fake = [
        agents_mod.AgentProcess(
            pid=4321,
            name="WorkBuddy-app.exe",
            cmdline="WorkBuddy-app.exe --type=renderer",
            family="workbuddy",
            title="WorkBuddy",
            kind="desktop",
        ),
        agents_mod.AgentProcess(
            pid=8765,
            name="ChatGPT",
            cmdline="/Applications/ChatGPT.app/Contents/MacOS/ChatGPT",
            family="skydive",
            title="OpenAI ChatGPT · Skydive",
            kind="desktop",
        ),
    ]
    monkeypatch.setattr(agents_mod, "detect_agents", lambda: fake)

    assert main(["agents"]) == 0
    out = capsys.readouterr().out
    assert "WorkBuddy" in out
    assert "Skydive" in out
    assert "PID 4321" in out
    assert "未开启" in out

    assert main(["agents", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["watch_agents"] is False
    assert [item["pid"] for item in data["agents"]] == [4321, 8765]

    assert main(["config", "set", "watch_agents", "true"]) == 0
    assert "自动冻结 AI 代理进程" in capsys.readouterr().out
    assert load_config()["watch_agents"] is True

    assert main(["agents"]) == 0
    assert "已开启" in capsys.readouterr().out

    monkeypatch.setattr(agents_mod, "detect_agents", lambda: [])
    assert main(["agents"]) == 0
    assert "未检测到" in capsys.readouterr().out

    assert main(["config", "set", "watch_agents", "not-bool"]) == 1
    capsys.readouterr()
