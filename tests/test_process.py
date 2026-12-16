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
