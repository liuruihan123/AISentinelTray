"""活动日志测试：可读字段、按天 JSONL、去抖、tail 读回。"""

from __future__ import annotations

import json
from pathlib import Path

from aisentinel import activity
from aisentinel.activity import label_for, record, status_label, tail


def test_record_writes_readable_fields(isolated_home: Path) -> None:
    activity._last_emit.clear()
    rec = record("mouse.click", detail="点击 (120, 340)", status="allowed")
    assert rec is not None
    files = list((isolated_home / "logs").glob("activity-*.jsonl"))
    assert len(files) == 1
    saved = json.loads(files[0].read_text(encoding="utf-8").splitlines()[0])
    assert saved["action"] == "mouse.click"
    assert saved["label"] == "鼠标点击"
    assert saved["detail"] == "点击 (120, 340)"
    assert saved["status"] == "allowed"


def test_tail_returns_records_in_order(isolated_home: Path) -> None:
    activity._last_emit.clear()
    record("file.write", detail="写入 a.txt", dedupe=False)
    record("file.write", detail="写入 b.txt", dedupe=False)
    records = tail(10)
    assert [r["detail"] for r in records] == ["写入 a.txt", "写入 b.txt"]


def test_dedupe_collapses_identical_repeats(isolated_home: Path) -> None:
    activity._last_emit.clear()
    assert record("agent.step", detail="等待响应") is not None
    assert record("agent.step", detail="等待响应") is None  # 去抖窗口内重复
    assert record("agent.step", detail="等待响应 2") is not None  # 详情不同要记
    assert record("agent.step", detail="等待响应", status="blocked") is not None
    assert len(tail(10)) == 3


def test_labels_and_status_labels() -> None:
    assert label_for("shell.exec") == "执行命令"
    assert label_for("custom.action") == "custom.action"
    assert status_label("allowed") == "已执行"
    assert status_label("blocked") == "已拦截·暂停"
