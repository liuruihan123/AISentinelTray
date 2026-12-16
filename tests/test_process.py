"""L1 强制挂起：匹配/保护逻辑用假进程验证，不真正挂起任何进程。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from aisentinel.backends import process
from aisentinel.backends.process import ProcInfo


def test_matches_name_glob_and_cmdline() -> None:
    info = ProcInfo(pid=1234, name="python.exe", cmdline="python agent.py --run")
    assert process._matches(info, ["python"])  # 去掉 .exe 后匹配
    assert process._matches(info, ["python.exe"])
    assert process._matches(info, ["agent.py --run"])  # 命令行子串
    assert not process._matches(info, ["chrome"])


def test_protected_excludes_self_and_system() -> None:
    me = ProcInfo(pid=os.getpid(), name="python.exe", cmdline="")
    sysd = ProcInfo(pid=999, name="systemd", cmdline="")
    assert process._protected(me)
    assert process._protected(sysd)
    assert not process._protected(ProcInfo(pid=4242, name="my-agent", cmdline=""))


def test_suspend_resume_roundtrip_with_fake_processes(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fakes = [
        ProcInfo(pid=4242, name="ai-agent.exe", cmdline="ai-agent.exe"),
        ProcInfo(pid=4243, name="chrome.exe", cmdline="chrome.exe"),
        ProcInfo(pid=os.getpid(), name="ai-agent.exe", cmdline="self"),
        ProcInfo(pid=1, name="systemd", cmdline="systemd"),
    ]
    calls: list[tuple[int, bool]] = []

    monkeypatch.setattr(process, "list_processes", lambda: fakes)

    def fake_set(pid: int, suspend: bool) -> bool:
        calls.append((pid, suspend))
        return True

    monkeypatch.setattr(process, "set_suspended", fake_set)

    suspended = process.suspend_targets(["ai-agent"])
    assert suspended == [(4242, "ai-agent.exe")]
    assert calls == [(4242, True)]
    data = json.loads((isolated_home / "suspended.json").read_text(encoding="utf-8"))
    assert data == {"4242": "ai-agent.exe"}

    # 已记录的不重复挂起
    assert process.suspend_targets(["ai-agent"]) == []
    assert calls == [(4242, True)]

    resumed = process.resume_targets()
    assert resumed == [(4242, "ai-agent.exe")]
    assert calls == [(4242, True), (4242, False)]
    assert not (isolated_home / "suspended.json").exists()


def test_enforce_pause_is_noop_without_targets(isolated_home: Path) -> None:
    assert process.enforce_pause() == []
    assert process.enforce_resume() == []


def test_watch_agents_adds_known_agent_patterns(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aisentinel.config import save_config

    assert "workbuddy*" not in process.configured_targets()
    save_config({"watch_agents": True})
    targets = process.configured_targets()
    assert "workbuddy*" in targets
    assert "chatgpt*" in targets
    assert "claude*" in targets
    # 与手动配置合并、去重
    save_config({"target_processes": ["my-agent", "workbuddy*"]})
    merged = process.configured_targets()
    assert merged[0] == "my-agent"
    assert merged.count("workbuddy*") == 1


def test_protected_skips_ancestors_and_own_processes(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process, "_ancestor_pids", lambda: {1111, os.getpid()})
    fakes = [
        ProcInfo(pid=1111, name="WorkBuddy-app.exe", cmdline=""),
        ProcInfo(pid=2222, name="AISentinelHook.exe", cmdline=""),
        ProcInfo(pid=3333, name="WorkBuddy-app.exe", cmdline=""),
    ]
    calls: list[tuple[int, bool]] = []
    monkeypatch.setattr(process, "list_processes", lambda: fakes)
    monkeypatch.setattr(
        process,
        "set_suspended",
        lambda pid, suspend: calls.append((pid, suspend)) or True,
    )
    suspended = process.suspend_targets(["workbuddy*"])
    assert suspended == [(3333, "WorkBuddy-app.exe")]
    assert calls == [(3333, True)]


def test_ancestor_pids_include_self_and_parent() -> None:
    pids = process._ancestor_pids()
    assert os.getpid() in pids
    assert os.getppid() in pids
    assert process._protected(ProcInfo(pid=os.getppid(), name="bash", cmdline=""), pids)


def test_target_watch_loop_freezes_only_while_paused(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aisentinel import cli
    from aisentinel.state import State, write_state

    calls: list[str] = []

    class FakeStop:
        def __init__(self, rounds: int) -> None:
            self.rounds = rounds
            self.waits = 0

        def wait(self, interval: float) -> bool:
            self.waits += 1
            return self.waits > self.rounds

    monkeypatch.setattr(process, "configured_targets", lambda: ["x"])
    monkeypatch.setattr(
        process,
        "enforce_pause",
        lambda: calls.append("pause") or [(4242, "WorkBuddy-app.exe")],
    )

    write_state(State.RUNNING, "test")
    cli._target_watch_loop(FakeStop(1), interval=0)  # type: ignore[arg-type]
    assert calls == []

    write_state(State.PAUSED, "test")
    cli._target_watch_loop(FakeStop(1), interval=0)  # type: ignore[arg-type]
    assert calls == ["pause"]
