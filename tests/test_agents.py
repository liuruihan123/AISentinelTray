"""AI 代理进程识别测试（agents.py）。"""

from __future__ import annotations

from aisentinel.agents import (
    AGENT_FAMILIES,
    agent_match_patterns,
    detect_agents,
    match_family,
)
from aisentinel.backends.process import ProcInfo


def test_match_family_known_agents() -> None:
    assert match_family("WorkBuddy-app.exe").id == "workbuddy"  # type: ignore[union-attr]
    assert match_family("WorkBuddy AI").id == "workbuddy"  # type: ignore[union-attr]
    assert match_family("CodeBuddy.exe").id == "workbuddy"  # type: ignore[union-attr]
    assert match_family("ChatGPT").id == "skydive"  # type: ignore[union-attr]
    assert match_family("Skydive Helper").id == "skydive"  # type: ignore[union-attr]
    assert match_family("Claude").id == "claude"  # type: ignore[union-attr]
    assert match_family("Cursor.exe").id == "cursor"  # type: ignore[union-attr]
    assert (
        match_family("node.exe", "node .workbuddy/cli/codebuddy.js run").id
        == "workbuddy"
    )  # type: ignore[union-attr]
    assert match_family("python.exe", "python -m browser_use run").id == "browseruse"  # type: ignore[union-attr]


def test_match_family_ignores_humans_and_own_tools() -> None:
    assert match_family("chrome.exe", "chrome --type=renderer") is None
    assert match_family("Code.exe") is None
    assert match_family("node.exe", "node C:/work/site/index.js") is None
    # 本工具自身进程不算 AI 代理
    assert match_family("AISentinel.exe") is None
    assert match_family("AISentinelTray.exe") is None
    assert match_family("aisentinel-hook.exe") is None
    assert match_family("") is None


def test_detect_agents_filters_and_sorts() -> None:
    fake = [
        ProcInfo(
            pid=500,
            name="WorkBuddy-app.exe",
            cmdline="WorkBuddy-app.exe --type=renderer",
        ),
        ProcInfo(
            pid=100,
            name="ChatGPT",
            cmdline="/Applications/ChatGPT.app/Contents/MacOS/ChatGPT",
        ),
        ProcInfo(pid=200, name="chrome.exe", cmdline="chrome.exe"),
        ProcInfo(
            pid=300, name="AISentinel.exe", cmdline="AISentinel.exe hook pre-tool"
        ),
        ProcInfo(
            pid=400,
            name="python.exe",
            cmdline="python.exe -m browser_use --task run",
        ),
    ]
    found = detect_agents(fake)
    assert [item.pid for item in found] == [100, 400, 500]
    by_pid = {item.pid: item for item in found}
    assert by_pid[100].family == "skydive"
    assert by_pid[100].kind == "desktop"
    assert by_pid[100].title.startswith("OpenAI ChatGPT")
    assert by_pid[400].family == "browseruse"
    assert by_pid[500].family == "workbuddy"


def test_agent_match_patterns_cover_all_families() -> None:
    patterns = agent_match_patterns()
    assert len(patterns) == len(set(patterns))
    for family in AGENT_FAMILIES:
        assert family.name_globs[0] in patterns
    assert "workbuddy*" in patterns
    assert "chatgpt*" in patterns
    assert "claude*" in patterns
