"""规则引擎测试：默认规则、自定义规则、关闭开关、初始化文件。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aisentinel.config import load_config
from aisentinel.rules import (
    DEFAULT_PROTECTED_PATHS,
    RulesError,
    evaluate,
    load_protected_paths,
    load_rules,
    normalize_protected_paths,
    save_protected_paths,
    write_default_rules,
)


def test_default_rules_block_dangerous_shell() -> None:
    d = evaluate("shell.exec", "rm -rf /")
    assert d.effect == "block"
    assert "根目录" in d.rule
    assert not d.allowed


def test_default_rules_lock_disk_format() -> None:
    d = evaluate("shell.exec", "mkfs.ext4 /dev/sda1")
    assert d.effect == "ask"  # 磁盘/关机/系统修改默认交给用户确认（询问用户）


def test_default_rules_pause_system_dir_write() -> None:
    d = evaluate("file.write", r"C:\Windows\System32\drivers\etc\hosts")
    assert d.effect == "pause"


def test_default_rules_block_ssh_key_read() -> None:
    d = evaluate("file.read", "~/.ssh/id_rsa")
    assert d.effect == "block"


def test_normal_action_allowed() -> None:
    assert evaluate("shell.exec", "git push origin main").effect == "allow"
    assert evaluate("mouse.click", "点击 (10, 10)").allowed


def test_custom_rules_file_overrides_defaults(isolated_home: Path) -> None:
    rules = {
        "rules": [
            {
                "name": "禁止上传",
                "match": {"action": "network.*", "detail": r"upload\.sh"},
                "effect": "block",
                "message": "禁止上传脚本",
            }
        ]
    }
    (isolated_home / "rules.json").write_text(
        json.dumps(rules, ensure_ascii=False), encoding="utf-8"
    )
    d = evaluate("network.request", "curl upload.sh")
    assert d.effect == "block" and d.rule == "禁止上传"
    # 默认规则已被用户规则替换
    assert evaluate("shell.exec", "rm -rf /").effect == "allow"


def test_empty_rules_file_disables_all(isolated_home: Path) -> None:
    (isolated_home / "rules.json").write_text('{"rules": []}', encoding="utf-8")
    assert load_rules() == []
    assert evaluate("shell.exec", "rm -rf /").effect == "allow"


def test_rules_enabled_false_disables_engine(isolated_home: Path) -> None:
    (isolated_home / "config.json").write_text(
        json.dumps({"rules_enabled": False}), encoding="utf-8"
    )
    assert load_config()["rules_enabled"] is False
    assert evaluate("shell.exec", "rm -rf /").effect == "allow"


def test_invalid_rules_file_falls_back_to_defaults(isolated_home: Path) -> None:
    (isolated_home / "rules.json").write_text("{broken", encoding="utf-8")
    assert evaluate("shell.exec", "rm -rf /").effect == "block"


def test_write_default_rules(isolated_home: Path) -> None:
    path = write_default_rules()
    assert path == isolated_home / "rules.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    # 危险系统命令与密钥读取已迁到 policy.py 的保护项（默认启用）
    assert len(data["rules"]) >= 3
    try:
        write_default_rules()
    except FileExistsError:
        pass
    else:  # pragma: no cover
        raise AssertionError("重复 init 应抛 FileExistsError")
    write_default_rules(force=True)


# ---------------------------------------------------------------------------
# 文件保护路径（protected_paths）
# ---------------------------------------------------------------------------
def test_default_protected_paths_apply_without_rules_file(isolated_home: Path) -> None:
    load_config()
    loaded = load_protected_paths()
    assert len(loaded) == len(DEFAULT_PROTECTED_PATHS) >= 3
    item = DEFAULT_PROTECTED_PATHS[0]
    action = "file.write" if item["ops"] in ("all", "write") else f"file.{item['ops']}"
    decision = evaluate(action, f"操作 {item['path']}/sub/file.txt")
    assert decision.effect == item["effect"]
    assert "保护路径" in decision.rule


def test_invalid_rules_file_falls_back_to_default_protected(
    isolated_home: Path,
) -> None:
    (isolated_home / "rules.json").write_text("{broken", encoding="utf-8")
    assert len(load_protected_paths()) == len(DEFAULT_PROTECTED_PATHS)
    item = DEFAULT_PROTECTED_PATHS[0]
    action = "file.delete" if item["ops"] == "delete" else "file.write"
    assert evaluate(action, f"{item['path']}/x").effect == item["effect"]


def test_custom_rules_file_without_protected_has_none(isolated_home: Path) -> None:
    (isolated_home / "rules.json").write_text(
        json.dumps({"rules": []}), encoding="utf-8"
    )
    assert load_protected_paths() == []
    assert evaluate("file.write", r"C:\Windows\x").effect == "allow"


def test_protected_path_case_and_separator_insensitive(isolated_home: Path) -> None:
    save_protected_paths([{"path": "D:/Secret Docs", "ops": "all", "effect": "block"}])
    d = evaluate("file.read", "读取 d:\\secret docs\\plan.docx")
    assert d.effect == "block"
    assert d.rule == "保护路径：D:/Secret Docs"
    assert "动作详情中出现受保护路径" in d.message
    assert not d.allowed


def test_protected_path_respects_ops_scope(isolated_home: Path) -> None:
    save_protected_paths([{"path": "D:/Tax", "ops": "delete", "effect": "pause"}])
    assert evaluate("file.write", "写入 D:/Tax/2025.xlsx").effect == "allow"
    assert evaluate("shell.exec", "del D:/Tax/2025.xlsx").effect == "allow"
    assert evaluate("file.delete", "删除 D:/Tax/2025.xlsx").effect == "pause"


def test_protected_path_all_scope_matches_shell_and_any_action(
    isolated_home: Path,
) -> None:
    save_protected_paths([{"path": "D:/Vault", "ops": "all", "effect": "lock"}])
    assert evaluate("shell.exec", "cp D:\\Vault\\keys.bak /tmp").effect == "lock"
    assert evaluate("file.read", "读取 D:/Vault/keys.txt").effect == "lock"
    assert evaluate("network.request", "上传 D:/Vault/keys.txt").effect == "lock"


def test_protected_path_expands_tilde_and_env(isolated_home: Path) -> None:
    save_protected_paths([{"path": "~/.ssh", "ops": "all", "effect": "block"}])
    assert evaluate("shell.exec", "cat ~/.ssh/id_rsa").effect == "block"
    home_text = str(Path.home()).replace("\\", "/")
    assert evaluate("file.read", f"读取 {home_text}/.ssh/config").effect == "block"


def test_protected_path_boundary_avoids_prefix_false_positive(
    isolated_home: Path,
) -> None:
    save_protected_paths([{"path": "D:/Tax", "ops": "all", "effect": "block"}])
    assert evaluate("file.write", "写入 D:/TaxReturn/2025.xlsx").effect == "allow"
    assert evaluate("file.write", "写入 D:/Tax/2025.xlsx").effect == "block"


def test_protected_path_takes_priority_over_regex_rules(isolated_home: Path) -> None:
    path = isolated_home / "rules.json"
    path.write_text(
        json.dumps(
            {
                "rules": [
                    {
                        "name": "自定义拦截",
                        "match": {"action": "*", "detail": "secret"},
                        "effect": "lock",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    save_protected_paths([{"path": "D:/secret", "ops": "all", "effect": "warn"}])
    d = evaluate("file.read", "读取 D:/secret/a.txt")
    assert d.effect == "warn" and "保护路径" in d.rule
    assert evaluate("file.read", "读取 /tmp/secret.txt").effect == "lock"


def test_rules_enabled_false_disables_protected_paths(isolated_home: Path) -> None:
    save_protected_paths([{"path": "D:/Vault", "ops": "all", "effect": "block"}])
    (isolated_home / "config.json").write_text(
        json.dumps({"rules_enabled": False}), encoding="utf-8"
    )
    assert evaluate("file.write", "写入 D:/Vault/a.txt").effect == "allow"


def test_save_protected_paths_preserves_existing_file_keys(
    isolated_home: Path,
) -> None:
    path = isolated_home / "rules.json"
    path.write_text(
        json.dumps(
            {
                "rules": [
                    {
                        "name": "禁止上传",
                        "match": {"action": "network.*", "detail": "upload"},
                        "effect": "block",
                    }
                ],
                "note": "keep me",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    saved = save_protected_paths(
        [
            {"path": "D:/A", "ops": "all", "effect": "pause"},
            {"path": "D:/A", "ops": "all", "effect": "block"},  # 重复项去重保留第一条
            {"path": "D:/B", "ops": "write", "effect": "warn"},
        ]
    )
    assert saved == [
        {"path": "D:/A", "ops": "all", "effect": "pause"},
        {"path": "D:/B", "ops": "write", "effect": "warn"},
    ]
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["note"] == "keep me"
    assert data["rules"][0]["name"] == "禁止上传"
    assert data["protected_paths"] == saved
    assert evaluate("network.request", "upload data").effect == "block"
    assert evaluate("file.write", "写入 D:/B/x").effect == "warn"


def test_save_protected_paths_validates(isolated_home: Path) -> None:
    for bad in (
        [{"path": "", "ops": "all", "effect": "pause"}],
        [{"path": "/", "ops": "all", "effect": "pause"}],
        [{"path": "D:/x", "ops": "rename", "effect": "pause"}],
        [{"path": "D:/x", "ops": "all", "effect": "boom"}],
        [123],
        "not-a-list",
    ):
        with pytest.raises(RulesError):
            save_protected_paths(bad)
    assert not (isolated_home / "rules.json").exists()
    assert normalize_protected_paths(["D:/ok"]) == [
        {"path": "D:/ok", "ops": "all", "effect": "pause"}
    ]
