"""自绘通知链路测试：请求队列、通知宿主命令与后端选择（不弹真实窗口）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from aisentinel import paths, service, toast
from aisentinel.backends import notify


def test_infer_kind_by_title() -> None:
    assert toast.infer_kind("AISentinel：AI 已暂停") == "paused"
    assert toast.infer_kind("AISentinel：AI 已锁定") == "locked"
    assert toast.infer_kind("AISentinel：AI 已恢复") == "running"
    assert toast.infer_kind("AISentinel：已解锁") == "running"
    assert toast.infer_kind("AISentinel 已启动") == "running"
    assert toast.infer_kind("AISentinel 自检") == "info"


def test_request_respects_disable_env(isolated_home: Path) -> None:
    # conftest 已设置 AISENTINEL_NO_TOAST=1：测试里绝不真的拉起宿主
    assert toast.request("AISentinel：AI 已暂停", "按热键恢复") is False
    assert not paths.toast_dir().exists()


def test_request_enqueues_payload_and_spawns_host(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AISENTINEL_NO_TOAST", raising=False)
    spawned: list[bool] = []
    monkeypatch.setattr(toast, "_host_alive", lambda: False)
    monkeypatch.setattr(toast, "_spawn_host", lambda: spawned.append(True) or True)

    assert toast.request("AISentinel：AI 已暂停", "按热键恢复", kind="paused") is True
    assert spawned == [True]
    files = list(paths.toast_dir().glob("*.json"))
    assert len(files) == 1
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    assert payload["title"].endswith("已暂停")
    assert payload["message"] == "按热键恢复"
    assert payload["kind"] == "paused"

    consumed = toast._read_requests()
    assert len(consumed) == 1 and consumed[0]["kind"] == "paused"
    assert toast._read_requests() == []


def test_request_keeps_file_when_host_already_alive(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AISENTINEL_NO_TOAST", raising=False)
    monkeypatch.setattr(toast, "_host_alive", lambda: True)

    def _boom() -> bool:
        raise AssertionError("宿主已在运行时不应重复拉起")

    monkeypatch.setattr(toast, "_spawn_host", _boom)
    assert toast.request("AISentinel：已解锁", "AI 恢复运行") is True
    assert len(list(paths.toast_dir().glob("*.json"))) == 1
    assert toast._read_requests()[0]["kind"] == "running"


def test_request_removes_file_when_spawn_fails(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AISENTINEL_NO_TOAST", raising=False)
    monkeypatch.setattr(toast, "_host_alive", lambda: False)
    monkeypatch.setattr(toast, "_spawn_host", lambda: False)
    assert toast.request("AISentinel：AI 已暂停", "x") is False
    assert list(paths.toast_dir().glob("*.json")) == []


def test_read_requests_skips_corrupt_files(isolated_home: Path) -> None:
    directory = paths.toast_dir()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "bad.json").write_text("{not json", encoding="utf-8")
    (directory / "ok.json").write_text(
        json.dumps({"title": "A", "message": "B"}), encoding="utf-8"
    )
    requests = toast._read_requests()
    assert [r["title"] for r in requests] == ["A"]
    assert list(directory.glob("*.json")) == []


def test_host_argv_frozen_and_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    exe = tmp_path / "AISentinelTray.exe"
    exe.write_bytes(b"x")
    (tmp_path / "AISentinelw.exe").write_bytes(b"x")
    monkeypatch.setattr(sys, "executable", str(exe))
    assert service.notify_host_argv() == [
        str(tmp_path / "AISentinelw.exe"),
        "notify-host",
    ]

    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", "C:/fake/python.exe")
    argv = service.notify_host_argv()
    assert "-m" in argv and argv[-2:] == ["aisentinel", "notify-host"]


def test_windows_backend_prefers_custom_toast(monkeypatch: pytest.MonkeyPatch) -> None:
    if sys.platform != "win32":
        pytest.skip("仅 Windows 有自绘通知通道")
    monkeypatch.delenv("AISENTINEL_NO_TOAST", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert notify.backend() == "aisentinel-toast"
    assert notify._can_custom_toast() is True

    # 关闭自绘通道时回退到旧后端（PowerShell 气泡或控制台）
    monkeypatch.setenv("AISENTINEL_NO_TOAST", "1")
    assert notify._can_custom_toast() is False
    assert notify.backend() in ("powershell-balloon", "console")
