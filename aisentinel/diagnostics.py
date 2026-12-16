"""诊断：环境自检（doctor）与五链路自检（selfcheck）。

* ``run_doctor()``    — 检查依赖、平台权限、通知通道、监听状态、规则与强制层；
* ``run_selfcheck()`` — 在独立临时数据目录里验证 拦截 / 活动 / 日志 / 通知 / 热键 五条链路。

两者都返回进程退出码（0 通过，1 有问题），由 CLI 直接转发。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable

from . import __version__
from .activity import record as record_activity
from .activity import tail as activity_tail
from .backends.hotkey import HotkeyListener
from .backends.notify import backend as notify_backend
from .backends.notify import notify
from .config import load_config
from .events import log_event, tail
from .guard import LockedError, PausedError, check
from .paths import home, state_file
from .policy import CAPABILITIES, PRESETS, load_policy
from .rules import load_protected_paths, load_rules
from .service import running_pid
from .state import STATE_LABEL, State, read_state, write_state

Result = tuple[str, bool, str]
"""自检项：(名称, 是否通过, 详情)。"""

NOTIFY_CHANNEL_LABELS: dict[str, str] = {
    "aisentinel-toast": "AISentinel 自绘通知卡片",
    "powershell-balloon": "Windows PowerShell 气泡（回退）",
    "osascript": "macOS 通知中心",
    "notify-send": "Linux notify-send",
    "console": "终端输出（回退）",
}


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------
def _mac_accessibility() -> bool | None:
    """检测 macOS 辅助功能权限；非 macOS 或调用失败返回 None。"""
    if sys.platform != "darwin":
        return None
    from .backends.hotkey import macos_accessibility_trusted

    trusted = macos_accessibility_trusted()
    if trusted is not None:
        return trusted
    try:
        r = subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to UI elements enabled',
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return r.stdout.strip().lower() == "true"
    except (OSError, subprocess.SubprocessError):
        return None


def run_doctor() -> int:
    """打印环境自检结果。

    Returns:
        0 表示通过，1 表示存在需要处理的问题。
    """
    ok = True
    print(f"AISentinel v{__version__} 自检")
    print(f"  Python   : {sys.version.split()[0]}  ({sys.platform})")

    try:
        import pynput  # noqa: F401

        print("  pynput   : 已安装")
    except ImportError:
        ok = False
        print("  pynput   : 未安装  ->  pip install pynput")

    try:
        import PIL  # noqa: F401
        import pystray  # noqa: F401

        print("  托盘依赖 : 已安装（pystray + Pillow）")
    except ImportError:
        print(
            "  托盘依赖 : 未安装（托盘不可用，CLI/监听不受影响）-> pip install pystray pillow"
        )

    try:
        import tkinter  # noqa: F401

        print("  图形设置 : 可用（tkinter）")
    except ImportError:
        print("  图形设置 : 不可用（tkinter 缺失）-> 可用 aisentinel config show/set")

    if sys.platform == "darwin":
        acc = _mac_accessibility()
        if acc is None:
            print("  辅助功能 : 无法检测，请手动确认")
        elif acc:
            print("  辅助功能 : 已授权")
        else:
            ok = False
            print(
                "  辅助功能 : 未授权  ->  系统设置 > 隐私与安全性 > 辅助功能，勾选你的终端"
                "（若由开机自启后台运行，还需勾选所用的 Python）"
            )
    elif sys.platform == "win32":
        print("  热键权限 : 无需额外授权（Windows 全局键盘监听）")
    else:
        print("  热键权限 : 跳过（Linux 需可访问 X11/Wayland 输入设备）")

    channel = notify_backend()
    if channel == "console":
        if sys.platform in ("darwin", "win32"):
            ok = False
        print("  通知通道 : console（无系统通知通道，将降级为终端输出）")
    else:
        print(f"  通知通道 : {NOTIFY_CHANNEL_LABELS.get(channel, channel)}")

    snap = read_state()
    print(f"  当前状态 : {STATE_LABEL[snap.state]}")
    pid = running_pid()
    print(f"  监听进程 : 运行中 (PID {pid})" if pid else "  监听进程 : 未运行")
    cfg = load_config()
    rule_count = len(load_rules())
    protected_count = len(load_protected_paths())
    rules_state = "启用" if cfg.get("rules_enabled", True) else "关闭"
    print(
        f"  规则引擎 : {rules_state}（{rule_count} 条规则，"
        f"{protected_count} 个受保护路径）"
    )
    policy = load_policy()
    limited_caps = sum(
        1
        for cap in CAPABILITIES
        if policy.capabilities.get(cap.id, cap.default) != "allow"
    )
    active_presets = sum(
        1
        for preset in PRESETS
        if policy.presets.get(preset.id, preset.default) != "allow"
    )
    print(
        f"  权限与拦截 : 权限限制 {limited_caps}/{len(CAPABILITIES)} 项，"
        f"敏感信息与危险操作启用 {active_presets}/{len(PRESETS)} 项"
    )
    targets = cfg.get("target_processes") or []
    watch = bool(cfg.get("watch_agents", False))
    print(
        f"  强制挂起 : 已配置 {len(targets)} 个目标进程"
        + ("，并开启自动冻结 AI 代理进程" if watch else "")
        if (targets or watch)
        else "  强制挂起 : 未配置（仅协作式拦截 / Hook 拦截）"
    )
    try:
        from .agents import detect_agents

        detected = detect_agents()
    except Exception:  # noqa: BLE001 - 诊断不能因枚举进程失败而中断
        detected = []
    if detected:
        names = "、".join(f"{item.title} PID {item.pid}" for item in detected[:3])
        suffix = f" 等 {len(detected)} 个" if len(detected) > 3 else ""
        print(
            f"  AI 代理进程 : {names}{suffix}（自动冻结已开启）"
            if watch
            else f"  AI 代理进程 : {names}{suffix}（自动冻结未开启）"
        )
    else:
        print(
            "  AI 代理进程 : 未检测到已知代理"
            + ("（自动冻结已开启）" if watch else "（自动冻结未开启）")
        )
    print(f"  数据目录 : {home()}")
    print("  自检结果 : 通过" if ok else "  自检结果 : 存在需要处理的问题")
    return 0 if ok else 1


# ---------------------------------------------------------------------------
# selfcheck
# ---------------------------------------------------------------------------
def _wait_for(predicate: Callable[[], bool], timeout: float = 1.5) -> bool:
    """轮询等待条件成立（回调在后台线程执行）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def _check_guard() -> Result:
    """拦截链路：paused / locked 必须抛异常，running 必须放行，损坏状态 fail-safe。"""
    try:
        write_state(State.PAUSED, "selfcheck")
        paused_blocked = False
        try:
            check("selfcheck.action")
        except PausedError:
            paused_blocked = True

        write_state(State.LOCKED, "selfcheck")
        locked_blocked = False
        try:
            check("selfcheck.action")
        except LockedError:
            locked_blocked = True

        write_state(State.RUNNING, "selfcheck")
        allowed = check("selfcheck.action").state == State.RUNNING

        state_file().write_text("{broken", encoding="utf-8")
        fail_safe = read_state().state == State.PAUSED
        write_state(State.RUNNING, "selfcheck")

        ok = paused_blocked and locked_blocked and allowed and fail_safe
        detail = (
            f"paused 拦截={paused_blocked}, locked 拦截={locked_blocked}, "
            f"running 放行={allowed}, 损坏状态 fail-safe={fail_safe}"
        )
        return ("拦截链路", ok, detail)
    except Exception as exc:  # noqa: BLE001 - 自检必须给出结论而不是崩溃
        return ("拦截链路", False, f"异常: {exc!r}")


def _check_activity() -> Result:
    """活动链路：动作记录写入 activity JSONL，且拦截动作也有记录。"""
    try:
        record_activity(
            "mouse.click", detail="点击 (12, 34)", status="allowed", dedupe=False
        )
        records = activity_tail(100)
        allowed_ok = any(
            r.get("action") == "mouse.click"
            and r.get("detail") == "点击 (12, 34)"
            and r.get("status") == "allowed"
            for r in records
        )
        blocked_ok = any(r.get("status") == "blocked" for r in records)
        ok = allowed_ok and blocked_ok
        detail = (
            f"放行动作已记录={allowed_ok}, 拦截动作已记录={blocked_ok}, "
            f"可读记录={len(records)}"
        )
        return ("活动链路", ok, detail)
    except Exception as exc:  # noqa: BLE001
        return ("活动链路", False, f"异常: {exc!r}")


def _check_log() -> Result:
    """日志链路：事件写入 JSONL 且可被 tail() 读回。"""
    try:
        log_event("selfcheck_probe", marker=20261215)
        records = tail(100)
        probe_ok = any(
            r.get("event") == "selfcheck_probe" and r.get("marker") == 20261215
            for r in records
        )
        blocked_ok = any(r.get("event") == "action_blocked" for r in records)
        ok = probe_ok and blocked_ok
        detail = (
            f"JSONL 追加={probe_ok}, 拦截事件已落盘={blocked_ok}, "
            f"可读记录={len(records)}"
        )
        return ("日志链路", ok, detail)
    except Exception as exc:  # noqa: BLE001
        return ("日志链路", False, f"异常: {exc!r}")


def _check_notify() -> Result:
    """通知链路：当前平台存在系统通知通道且调用成功。"""
    try:
        channel = notify_backend()
        sent = notify("AISentinel 自检", "系统通知链路正常")
        ok = sent and channel != "console"
        name = NOTIFY_CHANNEL_LABELS.get(channel, channel)
        if ok:
            detail = f"通道={name}，已派发（请留意系统通知）"
        else:
            detail = f"通道={name}，仅终端输出（系统通知不可用）"
        return ("通知链路", ok, detail)
    except Exception as exc:  # noqa: BLE001
        return ("通知链路", False, f"异常: {exc!r}")


def _probe_os_hook() -> tuple[bool, str]:
    """真实启动一次 pynput 监听钩子，确认当前会话允许全局键盘监听。"""
    if sys.platform == "darwin":
        from .backends.hotkey import macos_accessibility_trusted

        if macos_accessibility_trusted() is False:
            return (
                False,
                "macOS 未授予辅助功能权限（系统设置 > 隐私与安全性 > 辅助功能，"
                "勾选终端；自启后台运行需勾选所用 Python）",
            )
    try:
        from pynput import keyboard

        probe = keyboard.Listener(on_press=lambda *_: None)
        probe.start()
        time.sleep(0.2)
        probe.stop()
        probe.join(timeout=1.0)
        ok = not probe.is_alive()
        return (ok, "OS 监听钩子可用" if ok else "OS 监听钩子未能正常退出")
    except Exception as exc:  # noqa: BLE001
        return (False, f"OS 监听钩子启动失败: {exc!r}")


def _check_hotkey() -> Result:
    """热键链路：pynput 可导入、组合键可解析、单击/双击判定与 OS 钩子可用。"""
    try:
        from pynput import keyboard
    except Exception as exc:  # noqa: BLE001
        return ("热键链路", False, f"缺少 pynput，请执行 pip install pynput（{exc}）")

    combo = str(load_config().get("hotkey", "<ctrl>+<shift>+p"))
    try:
        parsed = keyboard.HotKey.parse(combo)
    except Exception as exc:  # noqa: BLE001
        return ("热键链路", False, f"热键 {combo!r} 无法解析: {exc!r}")

    hits: dict[str, int] = {"single": 0, "double": 0}
    try:
        listener = HotkeyListener(
            combo,
            lambda: hits.__setitem__("single", hits["single"] + 1),
            lambda: hits.__setitem__("double", hits["double"] + 1),
            double_window=0.08,
        )

        def tap() -> None:
            # 用真实 pynput HotKey 模拟按下/松开组合键，不经过 OS 钩子
            for key in parsed:
                listener._hotkey.press(key)
            for key in parsed:
                listener._hotkey.release(key)

        tap()
        single_ok = _wait_for(lambda: hits["single"] == 1)
        time.sleep(0.12)  # 越过双击时间窗，避免与下一次敲击粘连
        tap()
        time.sleep(0.01)
        tap()
        double_ok = _wait_for(lambda: hits["double"] == 1)
        time.sleep(0.12)
    except Exception as exc:  # noqa: BLE001
        return ("热键链路", False, f"模拟激活失败: {exc!r}")

    hook_ok, hook_detail = _probe_os_hook()

    ok = single_ok and double_ok and hook_ok
    detail = (
        f"组合键={combo}, 单次触发={single_ok}, 连按两次锁定回调={double_ok}, "
        f"{hook_detail}"
    )
    return ("热键链路", ok, detail)


def run_selfcheck() -> int:
    """执行五链路自检并打印结果。

    Returns:
        0 表示全部通过，1 表示存在失败项。
    """
    old_home = os.environ.get("AISENTINEL_HOME")
    with tempfile.TemporaryDirectory(prefix="aisentinel-selfcheck-") as tmp:
        os.environ["AISENTINEL_HOME"] = tmp
        try:
            results: list[Result] = [
                _check_guard(),
                _check_activity(),
                _check_log(),
                _check_notify(),
                _check_hotkey(),
            ]
        finally:
            if old_home is None:
                os.environ.pop("AISENTINEL_HOME", None)
            else:
                os.environ["AISENTINEL_HOME"] = old_home

    print(f"AISentinel v{__version__} 五链路自检（{os.name}）")
    passed = 0
    for name, ok, detail in results:
        passed += int(ok)
        print(f"  [{'OK' if ok else 'FAIL':<4}] {name} : {detail}")
    print(f"结果：{passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1
