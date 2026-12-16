"""规则引擎：在 AI 动作执行前判断是否属于高风险操作。

规则来源（优先级从低到高）：

1. 内置默认规则 ``DEFAULT_RULES``（当 ``~/.aisentinel/rules.json`` 不存在时生效）；
2. 用户规则文件 ``~/.aisentinel/rules.json``（存在时完全替代默认规则）；
3. 配置项 ``rules_enabled: false`` 可整体关闭规则引擎（文件保护、高级规则、
   权限与保护项策略一起关闭）。

``evaluate()`` 的判定顺序（命中第一条即返回）：

1. **文件保护路径**（``rules.json -> protected_paths``，自定义精确路径）；
2. **高级正则规则**（``rules.json -> rules``，用户自定义）；
3. **敏感信息与危险操作保护项**（``policy.json -> presets``，更具体）；
4. **AI 权限类别**（``policy.json -> capabilities``，动作大类兜底）。

第 3、4 层的目录、默认值、读写与判定在 ``policy.py`` 中，设置窗口的
「权限与拦截」页可视化编辑，``aisentinel policy show/set/reset`` 可命令行管理。

除高级正则规则外，``rules.json`` 还可包含结构化的**文件保护路径**
（``protected_paths``，设置窗口「文件保护」卡片可视化编辑）::

    {
      "rules": [...],
      "protected_paths": [
        {"path": "C:\\\\Windows", "ops": "all", "effect": "pause"},
        {"path": "~/.ssh", "ops": "all", "effect": "block"}
      ]
    }

* ``path``：受保护的文件夹或文件（支持 ``~`` 与环境变量展开；匹配时大小写不敏感、
  ``/`` 与 ``\\`` 视为等价）；
* ``ops``：``all``（任何动作的详情里出现该路径即命中，含 shell 命令文本）/
  ``delete``（仅 ``file.delete``）/ ``write``（仅 ``file.write``）/
  ``read``（仅 ``file.read``）；
* ``effect``：``warn``（记录警告但仍放行）/ ``block``（拦截本次动作）/
  ``pause``（暂停 AI 并拦截）/ ``lock``（锁定 AI 并拦截）。

文件保护按书写顺序**优先于**高级正则规则匹配，命中第一条即返回。

高级规则 JSON 结构::

    {
      "rules": [
        {
          "name": "禁止递归删除根目录",
          "match": {"action": "shell.*", "detail": "rm\\\\s+-rf\\\\s+/"},
          "effect": "block",
          "message": "检测到递归删除根目录的命令"
        }
      ]
    }

* ``match.action``：动作 glob（``fnmatch``），省略或 ``"*"`` 匹配全部；
* ``match.detail``：详情正则（``re.search``），省略匹配任意详情；
* ``effect``：同上；
* 规则按书写顺序匹配，命中第一条即返回。
"""

from __future__ import annotations

import contextlib
import fnmatch
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .backends.filelock import exclusive_lock
from .config import load_config
from .paths import rules_file, rules_lock_file

DEFAULT_RULES: list[dict[str, Any]] = [
    {
        "name": "禁止递归删除根目录",
        "match": {
            "action": "shell.*",
            "detail": r"rm\s+-[a-zA-Z]*r[a-zA-Z]*\s+/(\s|$|\*)",
        },
        "effect": "block",
        "message": "检测到递归删除根目录的命令",
    },
    {
        "name": "禁止修改系统关键目录",
        "match": {
            "action": "file.*",
            "detail": r"(/etc/|C:\\Windows\\|/System/)",
        },
        "effect": "pause",
        "message": "正在操作系统关键目录",
    },
    {
        "name": "禁止删除用户目录文件",
        "match": {
            "action": "file.delete",
            "detail": r"(/home/|/Users/|C:\\Users\\)",
        },
        "effect": "pause",
        "message": "正在删除用户目录下的文件",
    },
]
# 说明：格式化磁盘/关机重启/改写启动项等危险命令、读取 SSH 私钥等敏感信息，
# 已迁到 policy.py 的 PRESETS 保护项（可在设置窗口逐项开关与调整处理方式）。

VALID_EFFECTS = {"warn", "ask", "block", "pause", "lock"}
VALID_OPS = ("all", "delete", "write", "read")

# 供设置界面展示的中文标签
OPS_LABELS: dict[str, str] = {
    "all": "全部操作",
    "delete": "删除",
    "write": "写入",
    "read": "读取",
}
EFFECT_LABELS: dict[str, str] = {
    "pause": "暂停 AI",
    "block": "拦截",
    "lock": "锁定 AI",
    "warn": "仅警告",
}

# 内置默认文件保护：按平台给出最常被误操作的路径。
# 仅在 rules.json 不存在（或损坏）时生效；文件中显式写了 protected_paths（含 []）以文件为准。
if sys.platform == "win32":
    DEFAULT_PROTECTED_PATHS: list[dict[str, Any]] = [
        {"path": r"C:\Windows", "ops": "all", "effect": "pause"},
        {"path": r"C:\Program Files", "ops": "all", "effect": "pause"},
        {"path": r"C:\Users", "ops": "delete", "effect": "pause"},
        {"path": "~/.ssh", "ops": "all", "effect": "block"},
    ]
elif sys.platform == "darwin":
    DEFAULT_PROTECTED_PATHS = [
        {"path": "/System", "ops": "all", "effect": "pause"},
        {"path": "/Library", "ops": "all", "effect": "pause"},
        {"path": "/Users", "ops": "delete", "effect": "pause"},
        {"path": "~/.ssh", "ops": "all", "effect": "block"},
    ]
else:
    DEFAULT_PROTECTED_PATHS = [
        {"path": "/etc", "ops": "all", "effect": "pause"},
        {"path": "/usr", "ops": "all", "effect": "pause"},
        {"path": "/boot", "ops": "all", "effect": "pause"},
        {"path": "/home", "ops": "delete", "effect": "pause"},
        {"path": "~/.ssh", "ops": "all", "effect": "block"},
    ]


@dataclass(frozen=True)
class Rule:
    """编译后的单条规则。"""

    name: str
    action_glob: str
    detail_pattern: re.Pattern[str] | None
    effect: str
    message: str

    def matches(self, action: str, detail: str) -> bool:
        """动作名匹配 glob 且详情匹配正则。"""
        if not fnmatch.fnmatchcase(action, self.action_glob):
            return False
        return self.detail_pattern is None or bool(self.detail_pattern.search(detail))


@dataclass(frozen=True)
class ProtectedPath:
    """编译后的单条文件保护路径。"""

    path: str
    ops: str
    effect: str
    patterns: tuple[re.Pattern[str], ...]

    def matches(self, action: str, detail: str) -> bool:
        """动作范围符合且详情中出现受保护路径。"""
        if self.ops != "all" and action != f"file.{self.ops}":
            return False
        return any(pattern.search(detail) for pattern in self.patterns)


@dataclass(frozen=True)
class Decision:
    """规则评估结果。"""

    effect: str = "allow"
    rule: str = ""
    message: str = ""

    @property
    def allowed(self) -> bool:
        """是否允许动作继续执行（warn 放行；ask 需用户确认，这里视为未放行）。"""
        return self.effect in ("allow", "warn")


class RulesError(ValueError):
    """规则或保护路径数据非法。"""


_cache: dict[str, tuple[int, int, list[Rule], list[ProtectedPath]]] = {}


def _compile(items: list[dict[str, Any]]) -> list[Rule]:
    """把规则字典列表编译成 Rule；非法条目跳过。"""
    rules: list[Rule] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        effect = str(item.get("effect", "warn")).lower()
        if effect not in VALID_EFFECTS:
            continue
        match = item.get("match") or {}
        if not isinstance(match, dict):
            continue
        action_glob = str(match.get("action") or "*")
        raw_detail = match.get("detail")
        try:
            pattern = re.compile(str(raw_detail)) if raw_detail else None
        except re.error:
            continue
        rules.append(
            Rule(
                name=str(item.get("name") or f"rule-{len(rules) + 1}"),
                action_glob=action_glob,
                detail_pattern=pattern,
                effect=effect,
                message=str(item.get("message") or ""),
            )
        )
    return rules


# ---------------------------------------------------------------------------
# 文件保护路径：校验 / 编译 / 匹配
# ---------------------------------------------------------------------------
_SEP = r"[\\/]+"
_BOUNDARY_AFTER = r"(?=$|[\\/\s\"'`,;:)\]}>，。；：）】》])"
_BOUNDARY_BEFORE = r"(?<![A-Za-z0-9_])"


def _strip_trailing_sep(text: str) -> str:
    """去掉末尾分隔符，但保留根路径与盘符根（如 ``C:\\`` → ``C:``）。"""
    if len(text) <= 1:
        return text
    if re.fullmatch(r"[A-Za-z]:[\\/]", text):
        return text[:2]
    stripped = text.rstrip("\\/")
    return stripped or text


def _path_pattern(text: str) -> re.Pattern[str]:
    """把一条路径编译成匹配动作详情文本的正则（大小写不敏感，/ 与 \\ 等价）。"""
    raw = _strip_trailing_sep(text.strip())
    parts = [part for part in re.split(r"[\\/]+", raw) if part]
    if not parts:
        raise RulesError(f"保护路径不合法：{text!r}")
    joined = _SEP.join(re.escape(part) for part in parts)
    prefix = r"[\\/]+" if raw.startswith(("/", "\\")) else ""
    return re.compile(f"(?i){_BOUNDARY_BEFORE}{prefix}{joined}{_BOUNDARY_AFTER}")


def _path_variants(raw: str) -> list[str]:
    """同一路径的原文与展开形式（``~`` / 环境变量），去重保序。"""
    text = raw.strip()
    expanded = os.path.expandvars(os.path.expanduser(text))
    variants: list[str] = []
    for candidate in (text, expanded):
        if candidate and candidate not in variants:
            variants.append(candidate)
    return variants


def _normalize_one(item: Any) -> dict[str, Any] | None:
    """校验并规范化单条保护路径；非法返回 None。"""
    if isinstance(item, str):
        item = {"path": item}
    if not isinstance(item, dict):
        return None
    raw_path = item.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    path = raw_path.strip()
    if path in ("/", "\\"):
        return None  # 整个磁盘根目录过于宽泛，不允许
    ops = str(item.get("ops") or "all").lower()
    if ops not in VALID_OPS:
        return None
    effect = str(item.get("effect") or "pause").lower()
    if effect not in VALID_EFFECTS:
        return None
    return {"path": path, "ops": ops, "effect": effect}


def normalize_protected_paths(entries: Any) -> list[dict[str, Any]]:
    """严格校验一组保护路径（保存前使用），非法时抛 ``RulesError``。

    Args:
        entries: 保护项列表，每项为 ``{"path", "ops", "effect"}``
            （兼容纯字符串路径，默认 ``ops="all"`` / ``effect="pause"``）。

    Returns:
        规范化、去重后的保护项列表。

    Raises:
        RulesError: 某项为空、格式错误或取值非法。
    """
    if not isinstance(entries, (list, tuple)):
        raise RulesError("protected_paths 必须是列表")
    cleaned: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in entries:
        if isinstance(item, str):
            item = {"path": item}
        if not isinstance(item, dict):
            raise RulesError("每条保护路径都必须是对象")
        path = item.get("path")
        if not isinstance(path, str) or not path.strip():
            raise RulesError("保护路径不能为空")
        path = path.strip()
        if path in ("/", "\\"):
            raise RulesError(
                "不能保护整个磁盘根目录，请填写具体文件夹（例如 C:\\Windows 或 /etc）"
            )
        ops = str(item.get("ops") or "all").lower()
        if ops not in VALID_OPS:
            raise RulesError(f"未知操作范围：{ops}（可选 {'/'.join(VALID_OPS)}）")
        effect = str(item.get("effect") or "pause").lower()
        if effect not in VALID_EFFECTS:
            raise RulesError(f"未知处理方式：{effect}（可选 warn/block/pause/lock）")
        key = (path.casefold(), ops)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append({"path": path, "ops": ops, "effect": effect})
    return cleaned


def _compile_protected(items: Any) -> list[ProtectedPath]:
    """把保护项列表编译成 ProtectedPath；单条非法只跳过该条。"""
    if not isinstance(items, list):
        return []
    compiled: list[ProtectedPath] = []
    seen: set[tuple[str, str]] = set()
    for raw in items:
        item = _normalize_one(raw)
        if item is None:
            continue
        key = (item["path"].casefold(), item["ops"])
        if key in seen:
            continue
        patterns: list[re.Pattern[str]] = []
        for variant in _path_variants(item["path"]):
            with contextlib.suppress(re.error, RulesError):
                patterns.append(_path_pattern(variant))
        if not patterns:
            continue
        seen.add(key)
        compiled.append(
            ProtectedPath(
                path=item["path"],
                ops=item["ops"],
                effect=item["effect"],
                patterns=tuple(patterns),
            )
        )
    return compiled


def default_rules() -> list[Rule]:
    """编译内置默认规则。"""
    return _compile(DEFAULT_RULES)


def default_protected_paths() -> list[ProtectedPath]:
    """编译内置默认文件保护路径。"""
    return _compile_protected(DEFAULT_PROTECTED_PATHS)


def default_protected_config() -> list[dict[str, Any]]:
    """内置默认文件保护配置的副本（设置窗口“恢复默认列表”用）。"""
    return [dict(item) for item in DEFAULT_PROTECTED_PATHS]


def _load_bundle(f: Path) -> tuple[list[Rule], list[ProtectedPath]]:
    """按 rules.json 的 mtime 缓存加载（规则, 文件保护）。

    文件不存在 → 内置默认规则 + 内置默认保护路径；
    文件损坏/非对象 → 两者都退回内置默认（安全工具不能因规则写坏而裸奔）；
    文件有效 → ``rules`` 缺省用默认规则，``protected_paths`` 缺省为空
    （旧版只写 ``rules`` 的自定义文件不会被塞入默认保护路径）。
    """
    key = str(f)
    try:
        st = f.stat()
    except OSError:
        _cache.pop(key, None)
        return default_rules(), default_protected_paths()

    sig = (st.st_mtime_ns, st.st_size)
    cached = _cache.get(key)
    if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
        return cached[2], cached[3]

    parsed: dict[str, Any] | None = None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            parsed = data
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        parsed = None

    if parsed is None:
        rules = default_rules()
        protected = default_protected_paths()
    else:
        raw_rules = parsed.get("rules")
        rules = _compile(raw_rules) if isinstance(raw_rules, list) else default_rules()
        raw_paths = parsed.get("protected_paths")
        protected = _compile_protected(raw_paths) if isinstance(raw_paths, list) else []

    _cache[key] = (sig[0], sig[1], rules, protected)
    return rules, protected


def load_rules(path: str | Path | None = None) -> list[Rule]:
    """加载高级正则规则（带 mtime 缓存）。

    规则文件不存在时返回内置默认规则；文件里显式写 ``{"rules": []}`` 表示禁用全部规则。

    Args:
        path: 规则文件路径；None 时用 ``rules_file()``。

    Returns:
        编译后的规则列表。
    """
    f = Path(path) if path is not None else rules_file()
    return _load_bundle(f)[0]


def load_protected_paths(path: str | Path | None = None) -> list[ProtectedPath]:
    """加载文件保护路径（带 mtime 缓存）。

    Args:
        path: 规则文件路径；None 时用 ``rules_file()``。

    Returns:
        编译后的保护路径列表；``rules.json`` 不存在时返回内置默认保护。
    """
    f = Path(path) if path is not None else rules_file()
    return _load_bundle(f)[1]


def evaluate(action: str, detail: str = "") -> Decision:
    """用当前文件保护、规则与权限/保护项策略评估一个动作。

    顺序：文件保护路径 → 高级正则规则 → 敏感信息/危险操作保护项 →
    AI 权限类别；命中第一条即返回。配置 ``rules_enabled: false`` 时直接放行。

    Args:
        action: 动作标识，如 ``shell.exec`` / ``file.delete``。
        detail: 动作详情，如 ``rm -rf /`` / ``删除 C:\\Windows\\x``。

    Returns:
        第一条命中的决策；未命中返回 allow。
    """
    if not load_config().get("rules_enabled", True):
        return Decision()
    for item in load_protected_paths():
        if item.matches(action, detail):
            return Decision(
                effect=item.effect,
                rule=f"保护路径：{item.path}",
                message=(
                    "动作详情中出现受保护路径"
                    f"（范围：{OPS_LABELS.get(item.ops, item.ops)}）"
                ),
            )
    for rule in load_rules():
        if rule.matches(action, detail):
            return Decision(effect=rule.effect, rule=rule.name, message=rule.message)
    from .policy import evaluate_policy

    hit = evaluate_policy(action, detail)
    if hit is not None:
        return Decision(effect=hit.effect, rule=hit.rule, message=hit.message)
    return Decision()


def _write_atomic(f: Path, payload: dict[str, Any]) -> None:
    """原子写入 JSON（临时文件 + fsync + os.replace）。"""
    f.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=f.parent, prefix=".rules-", suffix=".tmp")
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


def save_protected_paths(
    entries: Any, path: str | Path | None = None
) -> list[dict[str, Any]]:
    """校验后把文件保护路径写入 rules.json（保留文件中已有的 rules 等其它键）。

    Args:
        entries: 保护项列表，见 ``normalize_protected_paths()``。
        path: 目标规则文件；None 时用 ``rules_file()``。

    Returns:
        规范化后的保护项列表。

    Raises:
        RulesError: 数据非法。
        OSError: 写文件失败。
    """
    normalized = normalize_protected_paths(entries)
    f = Path(path) if path is not None else rules_file()

    with exclusive_lock(rules_lock_file()):
        raw: dict[str, Any] = {}
        with contextlib.suppress(OSError, json.JSONDecodeError, UnicodeDecodeError):
            data = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                raw = data
        # 不主动写入 rules：缺失时加载器继续使用内置默认规则，未来默认规则升级仍能生效
        raw["protected_paths"] = normalized
        _write_atomic(f, raw)

    _cache.pop(str(f), None)
    return normalized


def write_default_rules(path: str | Path | None = None, *, force: bool = False) -> Path:
    """把内置默认规则与默认文件保护写到用户规则文件，方便用户修改。

    Args:
        path: 目标路径；None 时用 ``rules_file()``。
        force: 文件已存在时是否覆盖。

    Returns:
        写入的路径。

    Raises:
        FileExistsError: 文件已存在且 force=False。
    """
    f = Path(path) if path is not None else rules_file()
    if f.exists() and not force:
        raise FileExistsError(str(f))
    f.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "rules": DEFAULT_RULES,
        "protected_paths": DEFAULT_PROTECTED_PATHS,
    }
    with exclusive_lock(rules_lock_file()):
        _write_atomic(f, payload)
    _cache.pop(str(f), None)
    return f
