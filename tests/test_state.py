"""状态机与原子读写测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aisentinel.state import State, read_state, write_state


def test_missing_state_defaults_to_running(isolated_home: Path) -> None:
    snap = read_state()
    assert snap.state == State.RUNNING
    assert snap.seq == 0


def test_write_and_read_roundtrip(isolated_home: Path) -> None:
    snap = write_state(State.PAUSED, "test")
    assert snap.state == State.PAUSED
    assert snap.reason == "test"
    assert snap.seq == 1
    assert snap.pid > 0

    loaded = read_state()
    assert loaded.to_dict() == snap.to_dict()
    assert (
        json.loads((isolated_home / "state.json").read_text(encoding="utf-8"))
        == snap.to_dict()
    )


def test_seq_increments(isolated_home: Path) -> None:
    assert write_state(State.PAUSED).seq == 1
    assert write_state(State.LOCKED).seq == 2
    assert write_state(State.RUNNING).seq == 3


def test_invalid_state_raises(isolated_home: Path) -> None:
    with pytest.raises(ValueError):
        write_state("bogus")


def test_corrupt_file_fails_safe_to_paused(isolated_home: Path) -> None:
    (isolated_home / "state.json").write_text("{not json", encoding="utf-8")
    snap = read_state()
    assert snap.state == State.PAUSED
    assert snap.reason == "corrupt_state_file"


def test_invalid_state_value_fails_safe_to_paused(isolated_home: Path) -> None:
    (isolated_home / "state.json").write_text(
        json.dumps({"state": "unknown"}), encoding="utf-8"
    )
    snap = read_state()
    assert snap.state == State.PAUSED
    assert snap.reason == "invalid_state_file"


def test_non_dict_json_fails_safe(isolated_home: Path) -> None:
    (isolated_home / "state.json").write_text("[1, 2, 3]", encoding="utf-8")
    assert read_state().state == State.PAUSED
