"""事件日志测试。"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from aisentinel.events import log_event, prune, tail


def test_log_event_writes_jsonl(isolated_home: Path) -> None:
    rec = log_event("paused", source="test", n=1)
    files = list((isolated_home / "logs").glob("events-*.jsonl"))
    assert len(files) == 1
    lines = files[0].read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == rec
    assert rec["event"] == "paused"
    assert rec["source"] == "test"


def test_tail_returns_last_n(isolated_home: Path) -> None:
    for i in range(3):
        log_event("tick", i=i)
    assert [r["i"] for r in tail(2)] == [1, 2]


def test_tail_ignores_corrupt_lines(isolated_home: Path) -> None:
    d = isolated_home / "logs"
    d.mkdir(parents=True, exist_ok=True)
    p = next(d.glob("events-*.jsonl"), d / "events-2000-01-01.jsonl")
    p.write_text('{"event":"ok"}\nbroken\n{"event":"ok2"}\n', encoding="utf-8")
    assert [r["event"] for r in tail()] == ["ok", "ok2"]


def test_prune_removes_old_files(isolated_home: Path) -> None:
    d = isolated_home / "logs"
    d.mkdir(parents=True, exist_ok=True)
    old = d / "events-2000-01-01.jsonl"
    new = d / "events-2999-01-01.jsonl"
    old.write_text("{}\n", encoding="utf-8")
    new.write_text("{}\n", encoding="utf-8")
    old_time = time.time() - 100 * 86400
    os.utime(old, (old_time, old_time))

    removed = prune(days=14)
    assert "events-2000-01-01.jsonl" in removed
    assert not old.exists()
    assert new.exists()
