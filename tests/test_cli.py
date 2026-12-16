"""CLI 端到端测试（不启动热键监听）。"""

from __future__ import annotations

import json
from pathlib import Path

from aisentinel.cli import EXIT_CODES, main
from aisentinel.state import State, read_state


def test_status_running(isolated_home: Path, capsys) -> None:
    code = main(["status"])
    assert code == EXIT_CODES[State.RUNNING]
    assert "运行中" in capsys.readouterr().out


def test_pause_resume_lock_unlock_flow(isolated_home: Path, capsys) -> None:
    assert main(["pause", "--no-notify", "--reason", "test"]) == 0
    assert read_state().state == State.PAUSED
    assert read_state().reason == "test"

    assert main(["status"]) == EXIT_CODES[State.PAUSED]
    assert main(["resume", "--no-notify"]) == 0
    assert read_state().state == State.RUNNING

    assert main(["lock"]) == 0
    assert read_state().state == State.LOCKED
    assert main(["status"]) == EXIT_CODES[State.LOCKED]

    # 锁定状态下 pause/resume 被拒绝
    assert main(["pause", "--no-notify"]) == EXIT_CODES[State.LOCKED]
    assert main(["resume", "--no-notify"]) == EXIT_CODES[State.LOCKED]

    assert main(["unlock"]) == 0
    assert read_state().state == State.RUNNING


def test_status_json(isolated_home: Path, capsys) -> None:
    main(["pause", "--no-notify"])
    capsys.readouterr()  # 清掉 pause 命令的输出，只保留 status --json
    assert main(["status", "--json"]) == EXIT_CODES[State.PAUSED]
    data = json.loads(capsys.readouterr().out.strip())
    assert data["state"] == State.PAUSED
    assert data["seq"] == 1


def test_log_command(isolated_home: Path, capsys) -> None:
    main(["pause", "--no-notify"])
    assert main(["log", "-n", "5"]) == 0
    out = capsys.readouterr().out
    assert "paused" in out
