"""已知 AI 代理进程识别（进程级护栏的"名单"）。

用途：

* ``aisentinel agents`` 展示当前有哪些已知 AI 代理正在运行；
* 配置 ``watch_agents: true`` 时，暂停/锁定除 ``target_processes`` 外还会冻结
  这些进程（L1 强制挂起）。对无法接入 ``check()`` / Hook 的桌面代理
  （例如 OpenAI Skydive / ChatGPT 桌面端），这是唯一能立刻停住它的方式。

匹配规则（不区分大小写）：

* ``name_globs``：进程名 glob（``WorkBuddy.exe``、``ChatGPT`` 等）；
* ``cmdline_tokens``：命令行子串，用于以解释器/运行时启动的 CLI 代理
  （例如 node 跑 WorkBuddy 内置 CLI）。

本模块只做"识别"，不做任何挂起；真正挂起在 ``backends/process.py``，
那里另有一层护栏：永不挂起本工具自身与它所在进程的祖先链。
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass

KIND_LABELS: dict[str, str] = {
    "desktop": "桌面代理",
    "ide": "AI IDE",
    "cli": "命令行代理",
}


@dataclass(frozen=True)
class AgentFamily:
    """一类 AI 代理产品的进程特征。"""

    id: str
    title: str
    kind: str
    name_globs: tuple[str, ...]
    cmdline_tokens: tuple[str, ...] = ()
    note: str = ""


# 只收录"确实在替用户操作电脑 / 写文件"的 AI 代理产品；列表可按需扩展。
AGENT_FAMILIES: tuple[AgentFamily, ...] = (
    AgentFamily(
        "workbuddy",
        "WorkBuddy",
        "desktop",
        ("workbuddy*", "codebuddy*"),
        ("workbuddy.exe", "workbuddy ai", "codebuddy.js", "codebuddy-lite-wb.mjs"),
        "腾讯 WorkBuddy / CodeBuddy 桌面端及其内置 CLI",
    ),
    AgentFamily(
        "skydive",
        "OpenAI ChatGPT · Skydive",
        "desktop",
        ("chatgpt*", "skydive*"),
        ("chatgpt.exe", "chatgpt.app", "skydive"),
        "OpenAI Skydive（搭载于 macOS 版 ChatGPT 桌面端）",
    ),
    AgentFamily(
        "claude",
        "Claude / Claude Code",
        "desktop",
        ("claude*",),
        ("claude-code", "@anthropic-ai/claude-code"),
        "Claude 桌面端与 Claude Code CLI",
    ),
    AgentFamily(
        "codex",
        "OpenAI Codex",
        "cli",
        ("codex*",),
        ("openai-codex",),
        "OpenAI Codex CLI",
    ),
    AgentFamily("cursor", "Cursor", "ide", ("cursor*",), (), "Cursor AI 编辑器"),
    AgentFamily("windsurf", "Windsurf", "ide", ("windsurf*",), (), "Windsurf 编辑器"),
    AgentFamily("trae", "Trae", "ide", ("trae*",), (), "Trae AI IDE"),
    AgentFamily(
        "openhands",
        "OpenHands",
        "desktop",
        ("openhands*",),
        ("openhands",),
        "OpenHands 自主代理",
    ),
    AgentFamily(
        "browseruse",
        "browser-use",
        "cli",
        ("browser-use*",),
        ("browser-use", "browser_use"),
        "browser-use 浏览器代理",
    ),
    AgentFamily("aider", "Aider", "cli", ("aider*",), (), "Aider 编码代理"),
    AgentFamily("gemini", "Gemini CLI", "cli", ("gemini*",), (), "Gemini CLI"),
)


@dataclass(frozen=True)
class AgentProcess:
    """一个被识别出来的 AI 代理进程。"""

    pid: int
    name: str
    cmdline: str
    family: str
    title: str
    kind: str


def _is_own_process(name: str) -> bool:
    """本工具自己的进程（AISentinel / AISentinelHook / AISentinelTray…）不算代理。"""
    stem = name.strip().lower()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    return stem.startswith("aisentinel")


def match_family(name: str, cmdline: str = "") -> AgentFamily | None:
    """判断一个进程属于哪类已知 AI 代理；不匹配返回 None。

    Args:
        name: 进程名（可带 ``.exe``）。
        cmdline: 完整命令行（可为空）。
    """
    raw_name = name.strip().lower()
    if not raw_name or _is_own_process(raw_name):
        return None
    stem = raw_name[:-4] if raw_name.endswith(".exe") else raw_name
    cmd = cmdline.lower()
    for family in AGENT_FAMILIES:
        if any(
            fnmatch.fnmatchcase(raw_name, glob) or fnmatch.fnmatchcase(stem, glob)
            for glob in family.name_globs
        ):
            return family
        if any(token in cmd for token in family.cmdline_tokens):
            return family
    return None


def detect_agents(processes: list[object] | None = None) -> list[AgentProcess]:
    """枚举当前运行的已知 AI 代理进程。

    Args:
        processes: 可选的进程列表（测试注入，元素需有 pid/name/cmdline 属性）；
            为 None 时调用 ``backends.process.list_processes()``。

    Returns:
        按 PID 升序排列的识别结果（同一进程只出现一次）。
    """
    if processes is None:
        from .backends.process import list_processes

        processes = list_processes()
    found: dict[int, AgentProcess] = {}
    for info in processes:
        pid = int(getattr(info, "pid", 0) or 0)
        name = str(getattr(info, "name", "") or "")
        cmdline = str(getattr(info, "cmdline", "") or "")
        if pid <= 4 or pid in found:
            continue
        family = match_family(name, cmdline)
        if family is None:
            continue
        found[pid] = AgentProcess(
            pid=pid,
            name=name,
            cmdline=cmdline,
            family=family.id,
            title=family.title,
            kind=family.kind,
        )
    return sorted(found.values(), key=lambda item: item.pid)


def agent_match_patterns() -> list[str]:
    """返回用于 ``backends.process`` 匹配的进程模式列表（去重、保序）。"""
    patterns: list[str] = []
    for family in AGENT_FAMILIES:
        for pattern in (*family.name_globs, *family.cmdline_tokens):
            if pattern not in patterns:
                patterns.append(pattern)
    return patterns


def agent_suspend_patterns() -> list[str]:
    """别名：供 ``configured_targets`` 拼接自动冻结模式。"""
    return agent_match_patterns()
