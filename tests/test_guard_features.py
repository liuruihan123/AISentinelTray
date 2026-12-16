"""guard 与规则引擎 / 活动日志 / 详情的集成测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aisentinel import activity
from aisentinel.activity import tail as activity_tail
from aisentinel.guard import PolicyBlocked, check, guard
from aisentinel.state import State, read_state


def test_rule_block_raises_and_logs_activity(isolated_home: Path) -> None:
    activity._last_emit.clear()
    with pytest.raises(PolicyBlocked, match="根目录"):
        check("shell.exec", detail="rm -rf /")
    assert read_state().state == State.RUNNING  # block 不改变状态
    recs = activity_tail(10)
    assert recs[-1]["status"] == "denied"
    assert recs[-1]["detail"] == "rm -rf /"
    assert "根目录" in recs[-1]["rule"]


def test_rule_pause_effect_pauses_ai(isolated_home: Path) -> None:
    check  # noqa: B018
    with pytest.raises(PolicyBlocked):
        check("file.write", detail=r"C:\Windows\System32\test.dll")
    assert read_state().state == State.PAUSED
    assert read_state().reason.startswith("命中规则")


def test_detail_recorded_in_activity_for_allowed_action(isolated_home: Path) -> None:
    activity._last_emit.clear()
    check("mouse.click", detail="点击 (120, 340)")
    recs = activity_tail(5)
    assert recs[-1]["status"] == "allowed"
    assert recs[-1]["label"] == "鼠标点击"
    assert recs[-1]["detail"] == "点击 (120, 340)"


def test_decorator_supports_callable_detail(isolated_home: Path) -> None:
    activity._last_emit.clear()

    @guard("file.write", detail=lambda path: f"写入 {path}")
    def write(path: str) -> str:
        return path

    assert write("~/notes.md") == "~/notes.md"
    assert activity_tail(3)[-1]["detail"] == "写入 ~/notes.md"


def test_record_actions_false_suppresses_allowed_activity(isolated_home: Path) -> None:
    activity._last_emit.clear()
    (isolated_home / "config.json").write_text(
        json.dumps({"record_actions": False}), encoding="utf-8"
    )
    check("mouse.click", detail="点击 (1, 2)")
    assert activity_tail(10) == []


def test_warn_rule_allows_with_warning(isolated_home: Path) -> None:
    activity._last_emit.clear()
    rules = {
        "rules": [
            {
                "name": "提示大额操作",
                "match": {"action": "shell.*", "detail": "curl"},
                "effect": "warn",
                "message": "注意网络访问",
            }
        ]
    }
    (isolated_home / "rules.json").write_text(
        json.dumps(rules, ensure_ascii=False), encoding="utf-8"
    )
    snap = check("shell.exec", detail="curl https://example.com")
    assert snap.state == State.RUNNING
    rec = activity_tail(3)[-1]
    assert rec["status"] == "warned"
    assert rec["rule"] == "提示大额操作"


def test_detail_in_activity_when_paused(isolated_home: Path) -> None:
    from aisentinel.state import write_state

    activity._last_emit.clear()
    write_state(State.PAUSED, "hotkey")
    with pytest.raises(Exception, match="mouse.click"):
        check("mouse.click", detail="点击 (5, 6)")
    rec = activity_tail(3)[-1]
    assert rec["status"] == "blocked"
    assert rec["detail"] == "点击 (5, 6)"
    assert rec["reason"] == "hotkey"
