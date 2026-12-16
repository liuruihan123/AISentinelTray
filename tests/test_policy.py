"""权限与敏感信息拦截策略（policy.json）测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aisentinel import policy as policy_mod
from aisentinel.policy import (
    CAPABILITIES,
    POLICY_EFFECTS,
    PRESETS,
    PolicyError,
    default_policy,
    evaluate_policy,
    load_policy,
    normalize_policy,
    policy_to_dict,
    reset_policy,
    save_policy,
)
from aisentinel.rules import evaluate, save_protected_paths


def test_catalog_ids_and_defaults_are_valid() -> None:
    ids = [cap.id for cap in CAPABILITIES] + [p.id for p in PRESETS]
    assert len(ids) == len(set(ids))
    assert len(CAPABILITIES) == 12 and len(PRESETS) == 7
    for item in (*CAPABILITIES, *PRESETS):
        assert item.default in POLICY_EFFECTS
    assert all(cap.default == "allow" for cap in CAPABILITIES)

    defaults = default_policy()
    assert all(value == "allow" for value in defaults.capabilities.values())
    assert defaults.presets["credentials"] == "block"
    assert defaults.presets["browser_secrets"] == "ask"
    assert defaults.presets["chat_mail"] == "ask"
    assert defaults.presets["wallet"] == "lock"
    assert defaults.presets["personal_docs"] == "warn"
    assert defaults.presets["camera_mic"] == "ask"
    assert defaults.presets["dangerous_system"] == "ask"


# ---------------------------------------------------------------------------
# 默认保护项：敏感信息与危险操作
# ---------------------------------------------------------------------------
def test_default_policy_catches_sensitive_data(isolated_home: Path) -> None:
    hit = evaluate_policy("file.read", "~/.ssh/id_rsa")
    assert hit is not None
    assert (hit.effect, hit.rule) == ("block", "保护项：密钥与登录凭据")

    hit = evaluate_policy(
        "file.read",
        r"读取 C:/Users/Alice/AppData/Local/Google/Chrome/User Data/Default/Login Data",
    )
    assert hit is not None and hit.effect == "ask"
    assert "浏览器" in hit.rule

    hit = evaluate_policy(
        "file.read", r"读取 C:/Users/Alice/Documents/WeChat Files/wxid/msg.db"
    )
    assert hit is not None and hit.effect == "ask"
    assert "聊天" in hit.rule

    hit = evaluate_policy("file.read", "读取 D:/Exodus/exodus.wallet 与助记词")
    assert hit is not None and hit.effect == "lock"
    assert "钱包" in hit.rule

    hit = evaluate_policy("file.write", r"写入 C:/Users/Alice/Documents/report.docx")
    assert hit is not None and hit.effect == "warn"
    assert hit.message and "个人文档" in hit.message

    hit = evaluate_policy("camera.open", "打开摄像头")
    assert hit is not None and hit.effect == "ask"
    assert "摄像头" in hit.rule

    for command in (
        "shutdown /s /t 0",
        "mkfs.ext4 /dev/sda1",
        "Format-Volume -DriveLetter D",
    ):
        hit = evaluate_policy("shell.exec", command)
        assert hit is not None and hit.effect == "ask", command
        assert hit.rule == "保护项：磁盘、关机与系统修改"


def test_normal_actions_are_allowed(isolated_home: Path) -> None:
    assert evaluate_policy("shell.exec", "git status") is None
    assert evaluate_policy("mouse.click", "点击 (10, 20)") is None
    assert evaluate_policy("browser.type", "在搜索框输入 MetaMask") is None
    assert evaluate_policy("file.write", "写入 ~/notes.md") is None


def test_integrated_evaluate_uses_policy_defaults(isolated_home: Path) -> None:
    # SSH 私钥：默认文件保护路径（~/.ssh）先命中
    ssh = evaluate("file.read", "~/.ssh/id_rsa")
    assert ssh.effect == "block"
    # 云凭证：走保护项（policy）
    cloud = evaluate("file.read", "读取 C:/Users/Alice/.aws/credentials")
    assert cloud.effect == "block" and cloud.rule == "保护项：密钥与登录凭据"
    assert not cloud.allowed
    # 危险系统命令：由保护项交给用户确认
    fmt = evaluate("shell.exec", "mkfs.ext4 /dev/sda1")
    assert fmt.effect == "ask"
    # 摄像头
    cam = evaluate("camera.open", "打开摄像头")
    assert cam.effect == "ask"


def test_evaluate_layer_priority(isolated_home: Path) -> None:
    detail = "读取 D:/Exodus/exodus.wallet"
    # 默认：钱包保护项 lock
    assert evaluate("file.read", detail).rule == "保护项：加密钱包与助记词"

    # 高级正则规则（rules.json）优先于保护项
    (isolated_home / "rules.json").write_text(
        json.dumps(
            {
                "rules": [
                    {
                        "name": "自定义钱包读取",
                        "match": {"action": "file.read", "detail": "exodus"},
                        "effect": "warn",
                        "message": "仅提醒",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    d = evaluate("file.read", detail)
    assert d.effect == "warn" and d.rule == "自定义钱包读取"

    # 文件保护路径优先于高级正则规则
    save_protected_paths([{"path": "D:/Exodus", "ops": "all", "effect": "block"}])
    d = evaluate("file.read", detail)
    assert d.effect == "block" and d.rule == "保护路径：D:/Exodus"

    # 清空保护路径后，关闭保护项时由权限类别（动作大类）兜底
    save_protected_paths([])
    (isolated_home / "rules.json").unlink()
    save_policy(
        presets={"wallet": "allow"},
        capabilities={"file_read": "pause"},
    )
    d = evaluate("file.read", detail)
    assert d.effect == "pause" and d.rule == "权限：读取文件"
    assert "AI 正在尝试读取文件" in d.message


# ---------------------------------------------------------------------------
# 权限类别
# ---------------------------------------------------------------------------
def test_capabilities_control_action_classes(isolated_home: Path) -> None:
    save_policy(
        capabilities={
            "shell": "pause",
            "file_delete": "block",
            "screen": "warn",
            "mouse": "lock",
        }
    )
    shell = evaluate("shell.exec", "git status")
    assert shell.effect == "pause" and shell.rule == "权限：执行终端命令"
    assert not shell.allowed
    assert evaluate("shell.command", "ls").effect == "pause"

    delete = evaluate("file.delete", "删除 /tmp/a.txt")
    assert delete.effect == "block" and delete.rule == "权限：删除文件"

    screen = evaluate("screen.capture", "截取屏幕")
    assert screen.effect == "warn" and screen.allowed

    mouse = evaluate("mouse.click", "点击 (1, 2)")
    assert mouse.effect == "lock" and mouse.rule == "权限：控制鼠标"

    # 未设置的权限保持允许
    assert evaluate("file.read", "读取 notes.txt").effect == "allow"
    assert evaluate("keyboard.type", "输入 hello").effect == "allow"


def test_presets_can_be_disabled_and_locked_down(isolated_home: Path) -> None:
    save_policy(
        presets={
            "credentials": "allow",
            "personal_docs": "lock",
            "dangerous_system": "warn",
        }
    )
    assert (
        evaluate("file.read", "读取 C:/Users/Alice/.aws/credentials").effect == "allow"
    )
    docs = evaluate("file.write", "写入 C:/Users/Alice/Documents/a.txt")
    assert docs.effect == "lock" and docs.rule == "保护项：个人文档与相册"
    shutdown = evaluate("shell.exec", "shutdown -h now")
    assert shutdown.effect == "warn" and shutdown.allowed

    # 单项修改不影响其它项
    pol = load_policy()
    assert pol.presets["wallet"] == "lock"
    assert pol.presets["chat_mail"] == "ask"


# ---------------------------------------------------------------------------
# 文件读写 / 校验 / 容错 / 命令行辅助
# ---------------------------------------------------------------------------
def test_save_load_partial_file_and_preserve_keys(isolated_home: Path) -> None:
    path = isolated_home / "policy.json"
    path.write_text(
        json.dumps(
            {"capabilities": {"shell": "block"}, "note": "keep me"},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    pol = load_policy()
    assert pol.capabilities["shell"] == "block"
    assert pol.capabilities["mouse"] == "allow"
    assert pol.presets["wallet"] == "lock"  # 缺失的键用默认
    assert evaluate("shell.exec", "git status").effect == "block"

    save_policy(presets={"credentials": "allow", "wallet": "warn"})
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["note"] == "keep me"
    assert data["capabilities"]["shell"] == "block"
    assert data["presets"]["credentials"] == "allow"
    assert data["presets"]["wallet"] == "warn"
    assert list(data["presets"]) == [p.id for p in PRESETS]


def test_invalid_policy_file_falls_back_to_defaults(isolated_home: Path) -> None:
    path = isolated_home / "policy.json"
    path.write_text("{broken", encoding="utf-8")
    assert load_policy() == default_policy()
    assert evaluate_policy("file.read", "~/.ssh/id_rsa") is not None

    path.write_text(
        json.dumps(
            {
                "capabilities": {"shell": "boom", "unknown": "pause"},
                "presets": {"credentials": "what"},
            }
        ),
        encoding="utf-8",
    )
    pol = load_policy()
    assert pol.capabilities["shell"] == "allow"
    assert "unknown" not in pol.capabilities
    assert pol.presets["credentials"] == "block"  # 非法值回退默认


def test_validation_errors(isolated_home: Path) -> None:
    with pytest.raises(PolicyError):
        normalize_policy(capabilities={"nope": "pause"})
    with pytest.raises(PolicyError):
        normalize_policy(capabilities={"shell": "boom"})
    with pytest.raises(PolicyError):
        normalize_policy(presets={"wallet": 3})  # type: ignore[dict-item]
    with pytest.raises(PolicyError):
        normalize_policy(capabilities=["shell"])  # type: ignore[arg-type]

    with pytest.raises(PolicyError):
        save_policy(capabilities={"nope": "pause"})
    assert not (isolated_home / "policy.json").exists()
    assert evaluate("shell.exec", "git status").effect == "allow"


def test_rules_enabled_false_disables_policy(isolated_home: Path) -> None:
    save_policy(capabilities={"shell": "lock"})
    (isolated_home / "config.json").write_text(
        json.dumps({"rules_enabled": False}), encoding="utf-8"
    )
    assert evaluate("shell.exec", "git status").effect == "allow"
    assert (
        evaluate("file.read", "读取 C:/Users/Alice/.aws/credentials").effect == "allow"
    )


def test_cache_invalidates_and_reset_policy(isolated_home: Path) -> None:
    target = "读取 C:/Users/Alice/.aws/credentials"
    assert evaluate("file.read", target).effect == "block"
    save_policy(presets={"credentials": "allow"})
    assert evaluate("file.read", target).effect == "allow"
    assert reset_policy() is True
    assert reset_policy() is False
    assert evaluate("file.read", target).effect == "block"


def test_policy_to_dict_is_json_serializable() -> None:
    data = policy_to_dict(default_policy())
    assert list(data) == ["capabilities", "presets"]
    assert list(data["capabilities"]) == [cap.id for cap in CAPABILITIES]
    assert json.loads(json.dumps(data))["presets"]["wallet"] == "lock"
    assert policy_mod.POLICY_EFFECTS == (
        "allow",
        "warn",
        "ask",
        "block",
        "pause",
        "lock",
    )
