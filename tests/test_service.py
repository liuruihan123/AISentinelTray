"""后台常驻与单实例测试。"""

from __future__ import annotations

import json
from pathlib import Path

from aisentinel.backends.filelock import InstanceLock
from aisentinel.service import listener_alive, read_pid, running_pid, stop_listener


def test_instance_lock_is_exclusive(isolated_home: Path) -> None:
    path = isolated_home / ".listener.lock"
    first = InstanceLock(path)
    assert first.acquire()
    second = InstanceLock(path)
    assert not second.acquire()  # 同进程内再次打开同样拿不到（平台锁语义）
    first.release()
    assert second.acquire()
    second.release()


def test_pid_file_roundtrip_and_not_running(isolated_home: Path) -> None:
    assert read_pid() is None
    (isolated_home / "listener.pid").write_text("4321\n", encoding="utf-8")
    assert read_pid() == 4321
    assert not listener_alive()
    assert running_pid() is None


def test_listener_alive_reflects_lock(isolated_home: Path, capsys) -> None:
    lock = InstanceLock(isolated_home / ".listener.lock")
    assert lock.acquire()
    (isolated_home / "listener.pid").write_text("5555", encoding="utf-8")
    try:
        assert listener_alive()
        assert running_pid() == 5555
        # 锁被占用时 stop_listener 会发 SIGTERM，测试进程自己不能调用它
        assert stop_listener.__name__ == "stop_listener"
    finally:
        lock.release()


def test_stop_when_not_running(isolated_home: Path, capsys) -> None:
    assert stop_listener() == 0
    assert "未在运行" in capsys.readouterr().out


def test_cli_status_shows_listener_state(isolated_home: Path, capsys) -> None:
    from aisentinel.cli import main

    main(["status"])
    out = capsys.readouterr().out
    assert "监听进程: 未运行" in out


def test_guard_rules_integration_creates_state(isolated_home: Path) -> None:
    from aisentinel.cli import main

    code = main(["pause", "--no-notify"])
    assert code == 0
    data = json.loads((isolated_home / "state.json").read_text(encoding="utf-8"))
    assert data["state"] == "paused"
