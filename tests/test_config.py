"""配置层测试：校验、解析、原子保存、缓存失效与 config 命令。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aisentinel import config
from aisentinel.cli import main


def test_defaults_without_file(isolated_home: Path) -> None:
    cfg = config.load_config()
    assert cfg["hotkey"] == "<ctrl>+<shift>+p"
    assert cfg["record_actions"] is True
    assert cfg["target_processes"] == []


def test_save_config_merges_and_invalidates_cache(isolated_home: Path) -> None:
    assert config.load_config()["hotkey"] == "<ctrl>+<shift>+p"
    updated = config.save_config(
        {
            "hotkey": "<cmd>+<shift>+k",
            "target_processes": ["claude", " claude ", "ai.exe"],
        }
    )
    assert updated["hotkey"] == "<cmd>+<shift>+k"
    assert updated["target_processes"] == ["claude", "ai.exe"]
    assert config.load_config()["hotkey"] == "<cmd>+<shift>+k"

    # 保留用户手写的未知键与其他已有键
    f = isolated_home / "config.json"
    raw = json.loads(f.read_text(encoding="utf-8"))
    raw["custom_note"] = "keep me"
    f.write_text(json.dumps(raw), encoding="utf-8")
    config.save_config({"rules_enabled": False})
    saved = json.loads(f.read_text(encoding="utf-8"))
    assert saved["custom_note"] == "keep me"
    assert saved["rules_enabled"] is False
    assert saved["hotkey"] == "<cmd>+<shift>+k"


def test_validate_rejects_bad_values() -> None:
    with pytest.raises(config.ConfigError):
        config.validate_settings({"not_a_key": 1})
    with pytest.raises(config.ConfigError):
        config.validate_settings({"double_tap_window": 99})
    with pytest.raises(config.ConfigError):
        config.validate_settings({"double_tap_lock": "yes"})  # type: ignore[dict-item]
    with pytest.raises(config.ConfigError):
        config.validate_settings({"log_retention_days": 0})
    with pytest.raises(config.ConfigError):
        config.validate_settings({"target_processes": [1]})
    with pytest.raises(config.ConfigError):
        config.validate_settings({"hotkey": "not a real combo !!!"})
    with pytest.raises(config.ConfigError):
        config.validate_settings({"hotkey": "   "})


def test_parse_setting_types() -> None:
    assert config.parse_setting("double_tap_lock", "false") is False
    assert config.parse_setting("rules_enabled", "开") is True
    assert config.parse_setting("log_retention_days", "30") == 30
    assert config.parse_setting("double_tap_window", "0.5") == 0.5
    parsed_targets = config.parse_setting(
        "target_processes", "claude, ai.exe ,, claude"
    )
    assert config.validate_settings({"target_processes": parsed_targets})[
        "target_processes"
    ] == ["claude", "ai.exe"]
    assert config.parse_setting("target_processes", '["a.exe","b.exe"]') == [
        "a.exe",
        "b.exe",
    ]
    assert config.parse_setting("sound", "null") is None
    assert config.parse_setting("sound", "Glass") == "Glass"
    with pytest.raises(config.ConfigError):
        config.parse_setting("double_tap_lock", "maybe")
    with pytest.raises(config.ConfigError):
        config.parse_setting("log_retention_days", "abc")
    with pytest.raises(config.ConfigError):
        config.parse_setting("unknown", "1")


def test_cli_config_show_set_reset(isolated_home: Path, capsys) -> None:
    assert main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "全局热键" in out and "<ctrl>+<shift>+p" in out

    assert main(["config", "set", "hotkey", "<ctrl>+<shift>+k"]) == 0
    assert "已设置" in capsys.readouterr().out
    assert main(["config", "set", "target_processes", "claude.exe, ai.exe"]) == 0
    assert main(["config", "set", "record_actions", "false"]) == 0
    capsys.readouterr()

    assert main(["config", "show", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["hotkey"] == "<ctrl>+<shift>+k"
    assert data["target_processes"] == ["claude.exe", "ai.exe"]
    assert data["record_actions"] is False
    assert (isolated_home / "config.json").exists()

    assert main(["config", "set", "double_tap_window", "abc"]) == 1
    assert "配置无效" in capsys.readouterr().err

    assert main(["config", "reset"]) == 0
    assert "已删除配置文件" in capsys.readouterr().out
    assert not (isolated_home / "config.json").exists()
    assert main(["config", "reset"]) == 0
    assert "不存在" in capsys.readouterr().out
    assert config.load_config()["hotkey"] == "<ctrl>+<shift>+p"
