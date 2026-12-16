"""测试夹具：隔离数据目录，并拦截系统通知避免测试时真的弹窗。"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

Notification = tuple[str, str, str | None]


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """每个测试使用独立的数据目录。"""
    monkeypatch.setenv("AISENTINEL_HOME", str(tmp_path))
    # 测试期间不允许真的弹出系统通知卡片（避免拉起通知宿主进程）
    monkeypatch.setenv("AISENTINEL_NO_TOAST", "1")
    yield tmp_path


@pytest.fixture(autouse=True)
def sent_notifications(
    monkeypatch: pytest.MonkeyPatch,
) -> list[Notification]:
    """拦截 Controller 的系统通知，记录调用而不真正弹窗。"""
    sent: list[Notification] = []

    def fake_notify(title: str, message: str, sound: str | None = None) -> bool:
        sent.append((title, message, sound))
        return True

    monkeypatch.setattr("aisentinel.controller.send_notification", fake_notify)
    return sent
