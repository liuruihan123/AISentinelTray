"""L1 强制挂起：不依赖 AI 代理配合，直接冻结匹配的进程。

* Windows：``OpenProcess`` + ``ntdll.NtSuspendProcess / NtResumeProcess``；
* macOS / Linux：``SIGSTOP / SIGCONT``。

只在配置 ``target_processes`` 非空时启用（默认空 = 关闭，避免误伤）。
匹配方式：进程名（含/不含 ``.exe``）的 glob，或命令行子串（不区分大小写）。

安全护栏：永远跳过当前进程、父进程、PID 0/4 以及系统关键进程
（systemd / launchd / kernel_task 等）；记录挂起过的 PID 到
``~/.aisentinel/suspended.json``，恢复时只恢复自己挂起过的进程。
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Any

from ..config import load_config
from ..paths import suspended_file

# 永不挂起的进程名（去掉 .exe 后的小写比较）
_PROTECTED_NAMES = {
    "",
    "system",
    "system idle process",
    "init",
    "systemd",
    "launchd",
    "kernel_task",
    "windowsserver",
}


@dataclass(frozen=True)
class ProcInfo:
    """一个正在运行的进程。"""

    pid: int
    name: str
    cmdline: str


# ---------------------------------------------------------------------------
# 进程枚举
# ---------------------------------------------------------------------------
def _list_windows() -> list[ProcInfo]:
    """用 PowerShell 枚举 Windows 进程（含命令行）；失败回退 tasklist。"""
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if ps:
        script = (
            "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
            "Get-CimInstance Win32_Process | "
            "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"
        )
        try:
            r = subprocess.run(
                [ps, "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True,
                timeout=15,
                check=False,
            )
            text = r.stdout.decode("utf-8", errors="replace").strip()
            if text:
                data = json.loads(text)
                if isinstance(data, dict):
                    data = [data]
                out: list[ProcInfo] = []
                for item in data:
                    if not isinstance(item, dict) or item.get("ProcessId") is None:
                        continue
                    out.append(
                        ProcInfo(
                            pid=int(item["ProcessId"]),
                            name=str(item.get("Name") or ""),
                            cmdline=str(item.get("CommandLine") or ""),
                        )
                    )
                return out
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError):
            pass

    try:
        r = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            timeout=10,
            check=False,
        )
        text = r.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for line in text.splitlines():
        cells = [c.strip().strip('"') for c in line.split('","')]
        if len(cells) >= 2 and cells[1].strip('"').isdigit():
            out.append(
                ProcInfo(
                    pid=int(cells[1].strip('"')), name=cells[0].strip('"'), cmdline=""
                )
            )
    return out


def _list_posix() -> list[ProcInfo]:
    """用 ps 枚举进程（pid / comm / args）。"""
    try:
        r = subprocess.run(
            ["ps", "-eo", "pid=,comm=,args="],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    out: list[ProcInfo] = []
    for line in r.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 2 or not parts[0].isdigit():
            continue
        out.append(
            ProcInfo(
                pid=int(parts[0]),
                name=parts[1],
                cmdline=parts[2] if len(parts) > 2 else parts[1],
            )
        )
    return out


def list_processes() -> list[ProcInfo]:
    """枚举当前系统进程。"""
    if sys.platform == "win32":
        return _list_windows()
    return _list_posix()


# ---------------------------------------------------------------------------
# 挂起 / 恢复
# ---------------------------------------------------------------------------
def _set_suspend_windows(pid: int, suspend: bool) -> bool:
    """调用 ntdll 冻结/解冻进程，返回是否成功。"""
    import ctypes
    from ctypes import wintypes

    PROCESS_SUSPEND_RESUME = 0x0800
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    func = ntdll.NtSuspendProcess if suspend else ntdll.NtResumeProcess
    func.argtypes = [wintypes.HANDLE]
    func.restype = ctypes.c_long  # NTSTATUS

    handle = kernel32.OpenProcess(PROCESS_SUSPEND_RESUME, False, pid)
    if not handle:
        return False
    try:
        return int(func(handle)) == 0
    finally:
        kernel32.CloseHandle(handle)


def _set_suspend_posix(pid: int, suspend: bool) -> bool:
    """用 SIGSTOP / SIGCONT 冻结/解冻进程。"""
    import signal

    try:
        os.kill(pid, signal.SIGSTOP if suspend else signal.SIGCONT)
        return True
    except OSError:
        return False


def set_suspended(pid: int, suspend: bool) -> bool:
    """冻结（suspend=True）或恢复单个进程。"""
    if sys.platform == "win32":
        return _set_suspend_windows(pid, suspend)
    return _set_suspend_posix(pid, suspend)


# ---------------------------------------------------------------------------
# 匹配与记录
# ---------------------------------------------------------------------------
def _matches(info: ProcInfo, patterns: list[str]) -> bool:
    """进程名 glob（含/不含 .exe）或命令行子串匹配。"""
    import fnmatch

    name = info.name.strip().lower()
    stem = name[:-4] if name.endswith(".exe") else name
    cmdline = info.cmdline.lower()
    for raw in patterns:
        p = raw.strip().lower()
        if not p:
            continue
        if fnmatch.fnmatchcase(name, p) or fnmatch.fnmatchcase(stem, p):
            return True
        if p in cmdline:
            return True
    return False


def _protected(info: ProcInfo, protected_pids: set[int] | None = None) -> bool:
    """当前/父进程、其祖先链、PID 0/4、本工具自身与系统关键进程不允许被挂起。"""
    if info.pid in (0, 4, os.getpid(), os.getppid()):
        return True
    if protected_pids and info.pid in protected_pids:
        return True
    name = info.name.strip().lower()
    stem = name[:-4] if name.endswith(".exe") else name
    return stem in _PROTECTED_NAMES or stem.startswith("aisentinel")


def _ancestor_pids() -> set[int]:
    """枚举当前进程的全部祖先进程 PID（含自身与父进程）。

    目的：AISentinel 常被终端 / IDE / WorkBuddy 拉起，自动冻结 AI 代理时
    绝不能把承载它的上层进程一起冻住。失败时至少返回自身与父进程。

    Returns:
        PID 集合。
    """
    pids: set[int] = {os.getpid(), os.getppid()}
    parent_of: dict[int, int] = {}
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _PROCESSENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateToolhelp32Snapshot.argtypes = [
                wintypes.DWORD,
                wintypes.DWORD,
            ]
            kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            kernel32.Process32FirstW.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_PROCESSENTRY32W),
            ]
            kernel32.Process32FirstW.restype = wintypes.BOOL
            kernel32.Process32NextW.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_PROCESSENTRY32W),
            ]
            kernel32.Process32NextW.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL

            TH32CS_SNAPPROCESS = 0x00000002
            snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
            if snapshot and snapshot != wintypes.HANDLE(-1).value:
                try:
                    entry = _PROCESSENTRY32W()
                    entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
                    ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
                    while ok:
                        parent_of[int(entry.th32ProcessID)] = int(
                            entry.th32ParentProcessID
                        )
                        ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
                finally:
                    kernel32.CloseHandle(snapshot)
        else:
            r = subprocess.run(
                ["ps", "-eo", "pid=,ppid="],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            for line in r.stdout.splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    parent_of[int(parts[0])] = int(parts[1])
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return pids

    current = os.getpid()
    for _ in range(64):
        parent = parent_of.get(current)
        if not parent or parent in pids:
            break
        pids.add(parent)
        current = parent
    return pids


def _read_suspended() -> dict[str, str]:
    """读取已挂起记录（pid -> name）。"""
    try:
        data: Any = json.loads(suspended_file().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        pass
    return {}


def _write_suspended(data: dict[str, str]) -> None:
    """写回已挂起记录（原子替换）。"""
    f = suspended_file()
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        if not data:
            with contextlib.suppress(OSError):
                f.unlink()
            return
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)
    except OSError:
        pass


def configured_targets() -> list[str]:
    """读取配置里的目标进程模式列表。

    配置 ``watch_agents: true`` 时，自动附带内置 AI 代理进程名单
    （WorkBuddy / OpenAI ChatGPT·Skydive / Claude / Cursor 等），
    这样暂停/锁定会连带冻结正在运行的代理进程，无需手填进程名。
    """
    cfg = load_config()
    raw = cfg.get("target_processes") or []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        raw = []
    patterns = [str(x).strip() for x in raw if str(x).strip()]
    if cfg.get("watch_agents", False):
        from ..agents import agent_suspend_patterns

        for pattern in agent_suspend_patterns():
            if pattern not in patterns:
                patterns.append(pattern)
    return patterns


def suspend_targets(patterns: list[str]) -> list[tuple[int, str]]:
    """挂起所有匹配模式的进程。

    Args:
        patterns: 进程名 glob 或命令行子串。

    Returns:
        本次新挂起的 ``(pid, name)`` 列表。
    """
    pats = [p.strip() for p in patterns if str(p).strip()]
    if not pats:
        return []
    already = _read_suspended()
    protected_pids = _ancestor_pids()
    results: list[tuple[int, str]] = []
    for info in list_processes():
        if _protected(info, protected_pids) or not _matches(info, pats):
            continue
        if str(info.pid) in already:
            continue
        if set_suspended(info.pid, True):
            already[str(info.pid)] = info.name
            results.append((info.pid, info.name))
    if results:
        _write_suspended(already)
    return results


def resume_targets() -> list[tuple[int, str]]:
    """恢复之前由本工具挂起的所有进程。"""
    suspended = _read_suspended()
    if not suspended:
        return []
    results: list[tuple[int, str]] = []
    for pid_s, name in suspended.items():
        try:
            pid = int(pid_s)
        except ValueError:
            continue
        if set_suspended(pid, False):
            results.append((pid, name))
    _write_suspended({})
    return results


def enforce_pause() -> list[tuple[int, str]]:
    """按配置挂起目标进程；未配置目标时为空操作。"""
    return suspend_targets(configured_targets())


def enforce_resume() -> list[tuple[int, str]]:
    """恢复之前挂起的进程；未记录时为空操作。"""
    return resume_targets()
