"""配置：默认值 + 可选的 ``~/.aisentinel/config.json`` 覆盖。

* ``load_config()``  — 读配置（带 mtime 缓存：``guard.check()`` 每个动作都读，
  只有文件变化时才重新解析）；配置损坏时静默退回默认值。
* ``save_config()``  — 校验后原子写回，只覆盖传入的键，保留用户其它自定义键。
* ``validate_settings()`` / ``parse_setting()`` — CLI 与设置界面共用的校验与解析。
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .backends.filelock import exclusive_lock
from .paths import config_file, config_lock_file

DEFAULTS: dict[str, Any] = {
    # pynput 语法：<ctrl> <shift> <alt> <cmd>，主键用字符或 <f1> 这类名称
    "hotkey": "<ctrl>+<shift>+p",
    # 短时间内连按两次 = 锁定（需要 CLI 显式解锁，防止误操作恢复）
    "double_tap_lock": True,
    "double_tap_window": 0.35,
    "log_retention_days": 14,
    # macOS 通知声音，例如 "Glass"；None 表示静音
    "sound": None,
    # 是否记录 AI 执行的每个动作（活动日志）；同动作去抖窗口内只记一次
    "record_actions": True,
    "action_dedupe_window": 1.0,
    # 是否启用规则引擎（~/.aisentinel/rules.json，不存在时用内置默认规则）
    "rules_enabled": True,
    # L1 强制挂起：暂停/锁定时挂起匹配的进程（默认空 = 关闭，避免误伤）
    # 支持进程名（python.exe / claude）或命令行子串
    "target_processes": [],
    # 自动冻结：暂停/锁定时连带冻结识别到的 AI 代理进程
    # （WorkBuddy / OpenAI ChatGPT·Skydive / Claude / Cursor 等，见 agents.py）
    "watch_agents": False,
    # 「询问用户(ask)」时等待用户在确认卡片上点击的秒数；超时按拦截处理
    "approval_timeout": 60,
}

BOOL_KEYS = {"double_tap_lock", "record_actions", "rules_enabled", "watch_agents"}

_TRUE_WORDS = {"1", "true", "yes", "on", "y", "t", "开", "是"}
_FALSE_WORDS = {"0", "false", "no", "off", "n", "f", "关", "否"}

# 配置项中文名（CLI config show 与设置界面展示用）
LABELS: dict[str, str] = {
    "hotkey": "全局热键",
    "double_tap_lock": "双击锁定",
    "double_tap_window": "双击判定窗口（秒）",
    "log_retention_days": "日志保留天数",
    "sound": "通知声音",
    "record_actions": "记录 AI 动作",
    "action_dedupe_window": "相同动作去抖（秒）",
    "rules_enabled": "启用规则引擎",
    "target_processes": "L1 强制挂起目标进程",
    "watch_agents": "自动冻结 AI 代理进程",
    "approval_timeout": "操作确认等待时间（秒）",
}

_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}


class ConfigError(ValueError):
    """配置项非法（未知键、类型错误或取值越界）。"""


def _read_raw(f: Path) -> dict[str, Any]:
    """读取用户原始配置字典；不存在或损坏时返回空字典。"""
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """加载配置，用户配置覆盖默认值。

    Args:
        path: 配置文件路径；为 None 时使用 ``config_file()``。

    Returns:
        合并后的配置字典。配置损坏时静默退回默认值 —— 安全工具不应因
        配置笔误而无法启动。
    """
    f = Path(path) if path is not None else config_file()
    key = str(f)
    try:
        st = f.stat()
    except OSError:
        return dict(DEFAULTS)

    sig = (st.st_mtime_ns, st.st_size)
    cached = _CACHE.get(key)
    if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
        return dict(cached[2])

    cfg = dict(DEFAULTS)
    cfg.update(_read_raw(f))
    _CACHE[key] = (sig[0], sig[1], dict(cfg))
    return dict(cfg)


def _validate_hotkey(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError("hotkey 不能为空，例如 <ctrl>+<shift>+p")
    combo = value.strip()
    try:
        from pynput import keyboard
    except ImportError:
        return combo  # 未安装 pynput 时只做非空校验
    try:
        parsed = keyboard.HotKey.parse(combo)
    except (ValueError, TypeError) as exc:
        raise ConfigError(f"热键格式不合法：{combo}（{exc}）") from exc
    if not parsed:
        raise ConfigError(f"热键格式不合法：{combo}")
    return combo


def validate_settings(updates: Mapping[str, Any]) -> dict[str, Any]:
    """校验并规范化一组配置项。

    Args:
        updates: 待写入的配置键值。

    Returns:
        规范化后的配置字典。

    Raises:
        ConfigError: 存在未知键或取值非法。
    """
    cleaned: dict[str, Any] = {}
    for key, value in updates.items():
        if key not in DEFAULTS:
            raise ConfigError(f"未知配置项：{key}")
        if key == "hotkey":
            cleaned[key] = _validate_hotkey(value)
        elif key in BOOL_KEYS:
            if not isinstance(value, bool):
                raise ConfigError(f"{key} 必须是布尔值（true/false）")
            cleaned[key] = value
        elif key == "double_tap_window":
            cleaned[key] = _number(key, value, 0.05, 5.0)
        elif key == "action_dedupe_window":
            cleaned[key] = _number(key, value, 0.0, 60.0)
        elif key == "log_retention_days":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ConfigError("log_retention_days 必须是整数")
            if not 1 <= value <= 3650:
                raise ConfigError("log_retention_days 需在 1–3650 之间")
            cleaned[key] = value
        elif key == "approval_timeout":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ConfigError("approval_timeout 必须是整数（秒）")
            if not 5 <= value <= 600:
                raise ConfigError("approval_timeout 需在 5–600 秒之间")
            cleaned[key] = value
        elif key == "sound":
            if value is None:
                cleaned[key] = None
            elif isinstance(value, str):
                cleaned[key] = value.strip() or None
            else:
                raise ConfigError("sound 必须是字符串或 null")
        elif key == "target_processes":
            if isinstance(value, str):
                items = [value]
            elif isinstance(value, (list, tuple)):
                items = list(value)
            else:
                raise ConfigError("target_processes 必须是字符串列表")
            result: list[str] = []
            for item in items:
                if not isinstance(item, str):
                    raise ConfigError("target_processes 的每一项都必须是字符串")
                text = item.strip()
                if text and text not in result:
                    result.append(text)
            cleaned[key] = result
    return cleaned


def _number(key: str, value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{key} 必须是数字")
    number = float(value)
    if not low <= number <= high:
        raise ConfigError(f"{key} 需在 {low}–{high} 之间")
    return number


def parse_setting(key: str, raw: str) -> Any:
    """把命令行字符串解析成对应配置项的类型。

    Args:
        key: 配置项名称。
        raw: 用户输入的原始字符串。

    Returns:
        解析后的值（尚未校验范围）。

    Raises:
        ConfigError: 未知配置项或无法解析。
    """
    if key not in DEFAULTS:
        raise ConfigError(f"未知配置项：{key}")
    default = DEFAULTS[key]
    text = raw.strip()

    if key in BOOL_KEYS:
        lowered = text.casefold()
        if lowered in _TRUE_WORDS:
            return True
        if lowered in _FALSE_WORDS:
            return False
        raise ConfigError(f"{key} 需要布尔值（true/false），收到：{raw!r}")

    if default is None:  # sound
        return None if text.casefold() in {"", "none", "null"} else raw

    if isinstance(default, bool):  # pragma: no cover - 已被 BOOL_KEYS 覆盖
        return bool(raw)

    if isinstance(default, (int, float)):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            try:
                return float(text)
            except ValueError as exc:
                raise ConfigError(f"{key} 需要数字，收到：{raw!r}") from exc

    if isinstance(default, list):
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = text.split(",")
        if isinstance(parsed, str):
            parsed = parsed.split(",")
        if not isinstance(parsed, list):
            raise ConfigError("target_processes 需要列表或逗号分隔的字符串")
        return parsed

    return raw


def save_config(updates: Mapping[str, Any]) -> dict[str, Any]:
    """校验后原子写入 config.json，只更新传入的键。

    Args:
        updates: 待更新的配置键值。

    Returns:
        写入后的完整生效配置。

    Raises:
        ConfigError: 校验失败。
        OSError: 写文件失败。
    """
    cleaned = validate_settings(updates)
    f = config_file()
    f.parent.mkdir(parents=True, exist_ok=True)

    with exclusive_lock(config_lock_file()):
        merged = _read_raw(f)
        merged.update(cleaned)
        fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=".config-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                json.dump(merged, fp, ensure_ascii=False, indent=2)
                fp.write("\n")
                fp.flush()
                os.fsync(fp.fileno())
            os.replace(tmp, f)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    _CACHE.pop(str(f), None)
    return load_config()


def reset_config() -> bool:
    """删除用户配置文件，恢复默认值。

    Returns:
        True 表示确实删除了文件；False 表示本来就没有。
    """
    f = config_file()
    _CACHE.pop(str(f), None)
    try:
        f.unlink()
    except FileNotFoundError:
        return False
    return True
