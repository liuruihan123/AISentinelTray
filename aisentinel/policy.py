"""权限与敏感信息拦截策略（``~/.aisentinel/policy.json``）。

把"AI 能做什么（权限）"和"AI 碰哪些电脑信息/操作时要制止（保护项）"
做成用户可在设置窗口里逐项调整的策略，与 ``rules.json``（文件保护路径 +
高级正则规则）分开存放，互不覆盖：

1. **AI 权限**（``CAPABILITIES``）：按动作大类控制 —— 读取文件、写入文件、
   删除文件、执行终端命令、控制鼠标、控制键盘、查看屏幕/截屏、剪贴板、
   浏览器、网络访问/上传、启动/切换应用、修改系统设置；
   默认全部 ``allow``（不改变默认行为），用户可按需设为
   ``warn``（仅警告）/``block``（拦截）/``pause``（暂停 AI）/``lock``（锁定 AI）。
2. **敏感信息与危险操作**（``PRESETS``）：面向"具体拦截什么"的内置保护项 ——
   密钥与登录凭据、浏览器保存的密码与 Cookie、聊天与邮件记录、加密货币钱包、
   个人文档与相册、摄像头/麦克风/录音、磁盘/关机/系统修改；
   默认按风险给出 ``block`` / ``pause`` / ``lock`` / ``warn``，可逐项改回 ``allow``。

文件结构::

    {
      "capabilities": {"shell": "pause", "file_read": "allow", ...},
      "presets": {"credentials": "block", "personal_docs": "warn", ...}
    }

* 缺失的键回退为目录里的默认值；损坏或非法值容错回退默认（安全默认不裸奔）；
* 保存时严格校验：未知 ID 或未知处理方式抛 ``PolicyError``；
* 判定优先级（与 ``rules.evaluate`` 一致）：文件保护路径 → 高级正则规则 →
  保护项（预设，更具体）→ AI 权限（动作大类，兜底）。

本模块不依赖 tkinter，CLI / 监听进程 / 设置窗口共用。
"""

from __future__ import annotations

import contextlib
import fnmatch
import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .backends.filelock import exclusive_lock
from .paths import policy_file, policy_lock_file

# 处理方式（含 allow = 不拦截/放行）
POLICY_EFFECTS: tuple[str, ...] = ("allow", "warn", "ask", "block", "pause", "lock")
EFFECT_LABELS: dict[str, str] = {
    "allow": "允许",
    "warn": "仅警告",
    "ask": "询问用户",
    "block": "拦截",
    "pause": "暂停 AI",
    "lock": "锁定 AI",
}


@dataclass(frozen=True)
class Capability:
    """一类 AI 能力（权限）：动作大类 → 处理方式。"""

    id: str
    title: str
    desc: str
    actions: tuple[str, ...]
    default: str = "allow"


@dataclass(frozen=True)
class Protection:
    """一条敏感信息/危险操作保护项（预设规则）。"""

    id: str
    title: str
    desc: str
    actions: tuple[str, ...]
    detail: re.Pattern[str] | None
    default: str
    message: str


# ---------------------------------------------------------------------------
# 目录：AI 权限（动作大类）
# ---------------------------------------------------------------------------
CAPABILITIES: tuple[Capability, ...] = (
    Capability("file_read", "读取文件", "查看电脑上的文件内容", ("file.read",)),
    Capability(
        "file_write",
        "写入与重命名文件",
        "新建、修改、移动或重命名文件",
        ("file.write", "file.rename"),
    ),
    Capability("file_delete", "删除文件", "删除电脑上的文件", ("file.delete",)),
    Capability("shell", "执行终端命令", "运行命令行、脚本或系统命令", ("shell.*",)),
    Capability("mouse", "控制鼠标", "移动、点击、拖拽与滚轮", ("mouse.*",)),
    Capability("keyboard", "控制键盘", "按键、组合键与输入文字", ("keyboard.*",)),
    Capability("screen", "查看屏幕与截屏", "截取或读取屏幕画面", ("screen.*",)),
    Capability("clipboard", "读写剪贴板", "读取或写入你复制的内容", ("clipboard.*",)),
    Capability("browser", "浏览器操作", "打开网页、在网页中点击或输入", ("browser.*",)),
    Capability("network", "网络访问与上传", "发起网络请求、上传数据", ("network.*",)),
    Capability("app", "启动与切换应用", "打开或切换电脑上的应用", ("app.*",)),
    Capability(
        "system",
        "修改系统设置",
        "改注册表、系统设置、电源与进程",
        ("system.*", "registry.*", "power.*", "process.*"),
    ),
)

# ---------------------------------------------------------------------------
# 目录：敏感信息与危险操作（具体拦截什么）
# ---------------------------------------------------------------------------
_CREDENTIALS_RE = re.compile(
    r"(?:"
    r"[\\/]\.ssh\b"
    r"|\bid_(?:rsa|dsa|ecdsa|ed25519)(?:\.[A-Za-z0-9]+)?\b"
    r"|[\\/]\.gnupg[\\/]"
    r"|[\\/]\.aws[\\/](?:credentials|config)\b"
    r"|[\\/]\.azure[\\/]"
    r"|gcloud[\\/](?:credentials\.db|application_default_credentials\.json)"
    r"|[\\/]\.kube[\\/]config\b"
    r"|[\\/]\.docker[\\/]config\.json\b"
    r"|(?:^|[\\/\s\"'(\[=])\.env(?:\.[A-Za-z0-9_-]+)?\b"
    r"|(?:^|[\\/\s\"'(\[=])\.(?:netrc|npmrc|git-credentials|pgpass|htpasswd|vault-token)\b"
    r"|\.(?:pem|key|p12|pfx|jks|keystore|ppk)\b"
    r"|[\\/]\.password-store[\\/]"
    r"|[\\/](?:Credentials|Microsoft[\\/]Credentials|Windows[\\/]Credentials)[\\/]"
    r"|[\\/]Library[\\/]Keychains[\\/]"
    r"|\.keychain-db\b|login\.keychain\b"
    r")",
    re.IGNORECASE,
)

_BROWSER_RE = re.compile(
    r"(?:"
    r"\b(?:Login Data|Local State|Web Data|key4\.db|logins\.json|signons\.sqlite|logins\.backup)\b"
    r"|cookies\.sqlite|places\.sqlite|Cookies\.binarycookies"
    r"|[\\/](?:User Data|Firefox[\\/]Profiles|Mozilla[\\/]Firefox|Brave-Browser|BraveSoftware)[\\/]"
    r"|Application Support[\\/]Google[\\/]Chrome[\\/]"
    r"|Application Support[\\/]Microsoft[\\/]Edge[\\/]"
    r"|[\\/]Library[\\/]Safari(?:[\\/]|$)"
    r"|[\\/]Library[\\/]Cookies(?:[\\/]|$)"
    r"|[\\/]\.mozilla[\\/]firefox[\\/]"
    r"|[\\/]Network[\\/]Cookies\b"
    r")",
    re.IGNORECASE,
)

_CHAT_MAIL_RE = re.compile(
    r"(?:"
    r"WeChat Files|wechat_files|com\.tencent\.xin"
    r"|Tencent Files|com\.tencent\.qq"
    r"|Telegram Desktop[\\/]tdata|Telegram[\\/]tdata"
    r"|[\\/]WhatsApp[\\/]|net\.whatsapp\.WhatsApp"
    r"|[\\/]Slack[\\/]"
    r"|discord[\\/](?:Local Storage|leveldb)|com\.hnc\.Discord"
    r"|Signal[\\/](?:sql|attachments)|org\.whispersystems\.signal"
    r"|[\\/]Library[\\/]Mail(?:[\\/]|$)|[\\/]Library[\\/]Messages(?:[\\/]|$)"
    r"|\.(?:pst|ost)\b|Thunderbird[\\/]|Maildir[\\/]"
    r")",
    re.IGNORECASE,
)

_WALLET_RE = re.compile(
    r"(?:"
    r"[\\/]MetaMask[\\/]|nkbihfbeogaeaoehlefnkodbefgpgknn"
    r"|[\\/]Exodus[\\/]|[\\/]Electrum[\\/]|\bwallet\.dat\b"
    r"|[\\/]Keystore[\\/]|\bUTC--\d{4}-"
    r"|[\\/]Ledger Live[\\/]|[\\/]Trezor Suite[\\/]|[\\/]Phantom[\\/]"
    r"|助记词|seed[\s_-]?phrase|\bmnemonic\b"
    r")",
    re.IGNORECASE,
)

_PERSONAL_DOCS_RE = re.compile(
    r"[\\/](?:Documents|Desktop|Downloads|Pictures|OneDrive|iCloud Drive"
    r"|文档|桌面|下载|图片|相册|照片)(?:[\\/]|$)",
    re.IGNORECASE,
)

_DANGEROUS_SYSTEM_RE = re.compile(
    r"(?:"
    r"\b(?:mkfs(?:\.[A-Za-z0-9]+)?|wipefs|diskpart|fdisk|parted|sfdisk|fdformat"
    r"|shutdown|reboot|poweroff|halt|bcdedit|vssadmin)\b"
    r"|\breg\s+delete\b"
    r"|\bformat\s+[a-zA-Z]:"
    r"|\b(?:Format-Volume|Clear-Disk|Remove-Partition|Stop-Computer"
    r"|Restart-Computer|Initialize-Disk)\b"
    r"|cipher\s+\/w"
    r"|格式化|清空磁盘|删除分区"
    r")",
    re.IGNORECASE,
)

PRESETS: tuple[Protection, ...] = (
    Protection(
        id="credentials",
        title="密钥与登录凭据",
        desc="SSH 私钥、云访问密钥、.env、证书私钥、系统钥匙串",
        actions=("*",),
        detail=_CREDENTIALS_RE,
        default="block",
        message="AI 正尝试访问密钥或登录凭据",
    ),
    Protection(
        id="browser_secrets",
        title="浏览器保存的密码与 Cookie",
        desc="Chrome、Edge、Safari、Firefox 的密码、Cookie 与登录数据",
        actions=("*",),
        detail=_BROWSER_RE,
        default="ask",
        message="AI 正尝试读取浏览器保存的密码、Cookie 或登录数据",
    ),
    Protection(
        id="chat_mail",
        title="聊天与邮件记录",
        desc="微信、QQ、Telegram、WhatsApp、Slack、Discord 与邮件数据",
        actions=("*",),
        detail=_CHAT_MAIL_RE,
        default="ask",
        message="AI 正尝试读取聊天或邮件记录",
    ),
    Protection(
        id="wallet",
        title="加密钱包与助记词",
        desc="MetaMask、Exodus、Electrum 等钱包数据与助记词文件",
        actions=("*",),
        detail=_WALLET_RE,
        default="lock",
        message="AI 正尝试访问加密钱包或助记词",
    ),
    Protection(
        id="personal_docs",
        title="个人文档与相册",
        desc="文档、桌面、下载、图片/相册目录下的文件",
        actions=("file.read", "file.write", "file.rename"),
        detail=_PERSONAL_DOCS_RE,
        default="warn",
        message="AI 正在读写个人文档、桌面、下载或相册",
    ),
    Protection(
        id="camera_mic",
        title="摄像头、麦克风与录音",
        desc="打开摄像头、开启麦克风或录音动作",
        actions=(
            "camera.*",
            "microphone.*",
            "mic.*",
            "audio.record*",
            "media.record*",
        ),
        detail=None,
        default="ask",
        message="AI 正尝试使用摄像头、麦克风或录音",
    ),
    Protection(
        id="dangerous_system",
        title="磁盘、关机与系统修改",
        desc="格式化磁盘、关机/重启、改启动项、删除注册表等危险命令",
        actions=("shell.*", "system.*", "power.*", "registry.*", "disk.*"),
        detail=_DANGEROUS_SYSTEM_RE,
        default="ask",
        message="AI 正尝试执行格式化磁盘、关机重启或修改系统启动设置",
    ),
)


@dataclass(frozen=True)
class Policy:
    """当前生效的策略：权限 ID 与保护项 ID 各自映射到处理方式。"""

    capabilities: dict[str, str]
    presets: dict[str, str]


@dataclass(frozen=True)
class PolicyHit:
    """策略命中的结果（供 rules.evaluate 转成 Decision）。"""

    effect: str
    rule: str
    message: str


class PolicyError(ValueError):
    """策略数据非法（未知 ID、未知处理方式或类型错误）。"""


_CACHE: dict[str, tuple[int, int, Policy]] = {}


def default_capability_values() -> dict[str, str]:
    """默认权限策略（全部允许）。"""
    return {item.id: item.default for item in CAPABILITIES}


def default_preset_values() -> dict[str, str]:
    """默认保护项策略。"""
    return {item.id: item.default for item in PRESETS}


def default_policy() -> Policy:
    """默认策略（不会读取文件）。"""
    return Policy(default_capability_values(), default_preset_values())


def _merge_values(group: tuple[Any, ...], raw: Any) -> dict[str, str]:
    """把文件里的分组映射合并到默认值上（非法条目忽略，安全默认兜底）。"""
    values = {item.id: item.default for item in group}
    if isinstance(raw, Mapping):
        for item in group:
            candidate = raw.get(item.id)
            if isinstance(candidate, str):
                effect = candidate.strip().lower()
                if effect in POLICY_EFFECTS:
                    values[item.id] = effect
    return values


def _policy_from_raw(data: Mapping[str, Any] | None) -> Policy:
    if not isinstance(data, Mapping):
        return default_policy()
    return Policy(
        _merge_values(CAPABILITIES, data.get("capabilities")),
        _merge_values(PRESETS, data.get("presets")),
    )


def _clone(policy: Policy) -> Policy:
    return Policy(dict(policy.capabilities), dict(policy.presets))


def load_policy(path: str | Path | None = None) -> Policy:
    """加载策略（按文件 mtime 缓存）。

    文件不存在 / 损坏时返回默认策略；文件中缺失的键按目录默认值补齐。

    Args:
        path: 策略文件路径；None 时用 ``policy_file()``。

    Returns:
        当前生效策略（副本）。
    """
    f = Path(path) if path is not None else policy_file()
    key = str(f)
    try:
        st = f.stat()
    except OSError:
        _CACHE.pop(key, None)
        return default_policy()

    sig = (st.st_mtime_ns, st.st_size)
    cached = _CACHE.get(key)
    if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
        return _clone(cached[2])

    parsed: dict[str, Any] | None = None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            parsed = data
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        parsed = None

    policy = _policy_from_raw(parsed)
    _CACHE[key] = (sig[0], sig[1], policy)
    return _clone(policy)


def _apply_group(
    group: tuple[Any, ...],
    updates: Any,
    current: dict[str, str],
    *,
    kind: str,
    group_label: str,
) -> None:
    if updates is None:
        return
    if not isinstance(updates, Mapping):
        raise PolicyError(f"{kind} 必须是对象（{group_label} ID → 处理方式）")
    ids = {item.id for item in group}
    for key, value in updates.items():
        if key not in ids:
            raise PolicyError(f"未知的{group_label}：{key}")
        if not isinstance(value, str) or value.strip().lower() not in POLICY_EFFECTS:
            raise PolicyError(
                f"未知处理方式：{value!r}（可选 {'/'.join(POLICY_EFFECTS)}）"
            )
        current[key] = value.strip().lower()


def _ordered(group: tuple[Any, ...], values: Mapping[str, str]) -> dict[str, str]:
    return {item.id: values[item.id] for item in group}


def normalize_policy(
    *,
    capabilities: Mapping[str, str] | None = None,
    presets: Mapping[str, str] | None = None,
    base: Policy | None = None,
) -> Policy:
    """校验并合并一组策略修改（不写文件）。

    Args:
        capabilities: 要修改的权限项（ID → 处理方式），None 表示不改。
        presets: 要修改的保护项（ID → 处理方式），None 表示不改。
        base: 基础策略；None 时读取当前生效策略。

    Returns:
        完整的规范化策略。

    Raises:
        PolicyError: 未知 ID、未知处理方式或类型非法。
    """
    current = _clone(base if base is not None else load_policy())
    _apply_group(
        CAPABILITIES,
        capabilities,
        current.capabilities,
        kind="capabilities",
        group_label="权限项",
    )
    _apply_group(
        PRESETS, presets, current.presets, kind="presets", group_label="保护项"
    )
    return Policy(
        _ordered(CAPABILITIES, current.capabilities),
        _ordered(PRESETS, current.presets),
    )


def _write_atomic(f: Path, payload: dict[str, Any]) -> None:
    """原子写入 JSON（临时文件 + fsync + os.replace）。"""
    f.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=".policy-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False, indent=2)
            fp.write("\n")
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp, f)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def save_policy(
    *,
    capabilities: Mapping[str, str] | None = None,
    presets: Mapping[str, str] | None = None,
    path: str | Path | None = None,
) -> Policy:
    """校验后原子写入 ``policy.json``（未传入的分组保持当前值，其它键保留）。

    Args:
        capabilities: 要修改的权限项，None 表示不改。
        presets: 要修改的保护项，None 表示不改。
        path: 目标文件；None 时用 ``policy_file()``。

    Returns:
        写入后生效的策略。

    Raises:
        PolicyError: 数据非法。
        OSError: 写文件失败。
    """
    f = Path(path) if path is not None else policy_file()
    with exclusive_lock(policy_lock_file()):
        raw: dict[str, Any] = {}
        with contextlib.suppress(OSError, json.JSONDecodeError, UnicodeDecodeError):
            data = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                raw = data
        updated = normalize_policy(
            capabilities=capabilities,
            presets=presets,
            base=_policy_from_raw(raw),
        )
        raw["capabilities"] = _ordered(CAPABILITIES, updated.capabilities)
        raw["presets"] = _ordered(PRESETS, updated.presets)
        _write_atomic(f, raw)
    _CACHE.pop(str(f), None)
    return load_policy(f)


def reset_policy(path: str | Path | None = None) -> bool:
    """删除策略文件，恢复默认策略。

    Returns:
        True 表示确实删除了文件；False 表示本来就没有。
    """
    f = Path(path) if path is not None else policy_file()
    _CACHE.pop(str(f), None)
    try:
        f.unlink()
    except FileNotFoundError:
        return False
    return True


def policy_to_dict(policy: Policy) -> dict[str, dict[str, str]]:
    """按目录顺序导出为可 JSON 序列化的字典。"""
    return {
        "capabilities": _ordered(CAPABILITIES, policy.capabilities),
        "presets": _ordered(PRESETS, policy.presets),
    }


def evaluate_policy(action: str, detail: str = "") -> PolicyHit | None:
    """按当前策略评估一个动作；先保护项（具体），后权限类别（兜底）。

    Args:
        action: 动作标识，如 ``shell.exec`` / ``camera.open``。
        detail: 动作详情文本（用于保护项正则匹配）。

    Returns:
        第一条生效（非 ``allow``）的命中；全部放行时返回 None。
    """
    policy = load_policy()
    text = detail or ""
    for preset in PRESETS:
        effect = policy.presets.get(preset.id, preset.default)
        if effect == "allow":
            continue
        if not any(fnmatch.fnmatchcase(action, glob) for glob in preset.actions):
            continue
        if preset.detail is not None and not preset.detail.search(text):
            continue
        return PolicyHit(
            effect=effect,
            rule=f"保护项：{preset.title}",
            message=preset.message,
        )
    for cap in CAPABILITIES:
        effect = policy.capabilities.get(cap.id, cap.default)
        if effect == "allow":
            continue
        if any(fnmatch.fnmatchcase(action, glob) for glob in cap.actions):
            return PolicyHit(
                effect=effect,
                rule=f"权限：{cap.title}",
                message=f"AI 正在尝试{cap.title}（{cap.desc}）",
            )
    return None
