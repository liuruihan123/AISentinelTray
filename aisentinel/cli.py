"""命令行入口 —— 只做参数解析与输出，业务动作委托给 controller / service / diagnostics。

aisentinel start              # 后台常驻监听（推荐）
aisentinel stop               # 停止后台监听（不改变 AI 状态）
aisentinel quit               # 彻底退出（恢复 AI 状态 + 停止后台监听）
aisentinel run                # 前台运行监听（调试用）
aisentinel status             # 查看状态与监听进程，退出码 0/2/3
aisentinel pause|resume|lock|unlock
aisentinel log -n 30          # 查看 AI 活动记录 + 系统事件
aisentinel rules list|test|init
aisentinel policy show|set|reset   # AI 权限与敏感信息保护策略
aisentinel hook pre-tool      # 代理 Hook 桥接：拦截 WorkBuddy / Claude Code 等的工具调用
aisentinel agents             # 列出检测到的 AI 代理进程（WorkBuddy / Skydive / Claude…）
aisentinel autostart install|uninstall|status
aisentinel config show|set|reset # 查看 / 修改配置
aisentinel tray               # 启动托盘图标（无主窗口）
aisentinel settings [--logs]  # 打开设置窗口 / 活动记录窗口
aisentinel doctor             # 环境自检
aisentinel selfcheck          # 五链路自检
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import sys
import threading
import time
from typing import Any

from . import __version__
from .backends import autostart
from .backends.filelock import InstanceLock
from .backends.hotkey import (
    HotkeyListener,
    HotkeyPermissionError,
    ensure_hotkey_permission,
)
from .backends.notify import notify
from .config import (
    DEFAULTS,
    LABELS,
    ConfigError,
    load_config,
    parse_setting,
    reset_config,
    save_config,
)
from .controller import Controller, LockedStateError
from .diagnostics import run_doctor, run_selfcheck
from .events import log_event, prune
from .paths import config_file, home, listener_lock_file, pid_file, policy_file
from .policy import (
    CAPABILITIES,
    POLICY_EFFECTS,
    PRESETS,
    PolicyError,
    load_policy,
    policy_to_dict,
    reset_policy,
    save_policy,
)
from .policy import EFFECT_LABELS as POLICY_EFFECT_LABELS
from .rendering import SOURCE_LABELS, render_log_text
from .rules import (
    OPS_LABELS,
    load_protected_paths,
    load_rules,
    write_default_rules,
)
from .rules import evaluate as evaluate_rule
from .service import (
    quit_all,
    read_pid,
    running_pid,
    start_background,
    stop_listener,
)
from .state import STATE_LABEL, State, read_state

# 方便 shell 脚本判断：0=运行中 2=已暂停 3=已锁定
EXIT_CODES = {State.RUNNING: 0, State.PAUSED: 2, State.LOCKED: 3}


# ---------------------------------------------------------------------------
# 监听进程
# ---------------------------------------------------------------------------
def cmd_run(args: argparse.Namespace) -> int:
    """前台运行热键监听（单实例保护）。"""
    lock = InstanceLock(listener_lock_file())
    if not lock.acquire():
        other = read_pid()
        print(
            f"监听已在运行（PID {other or '未知'}），无需重复启动；"
            "如需重启请先执行 aisentinel stop",
            file=sys.stderr,
        )
        return 1

    pid_file().parent.mkdir(parents=True, exist_ok=True)
    pid_file().write_text(str(os.getpid()), encoding="utf-8")
    try:
        return _run_listener(args)
    finally:
        with contextlib.suppress(OSError):
            if read_pid() == os.getpid():
                pid_file().unlink()
        lock.release()


def _run_listener(args: argparse.Namespace) -> int:
    """实际启动监听（调用方已持有单实例锁与 PID 文件）。"""
    try:
        ensure_hotkey_permission()
    except HotkeyPermissionError as exc:
        print(f"无法启动全局热键监听：{exc}", file=sys.stderr, flush=True)
        log_event("error", where="hotkey_permission", error=str(exc))
        return 1

    cfg = load_config()
    combo = args.hotkey or cfg["hotkey"]
    double_lock = (not args.no_double_lock) and bool(cfg["double_tap_lock"])
    sound = cfg.get("sound")
    controller = Controller(sound=sound)

    def on_single() -> None:
        controller.toggle("hotkey")

    def on_double() -> None:
        controller.lock("hotkey_double")

    try:
        listener = HotkeyListener(
            combo,
            on_single=on_single,
            on_double=on_double if double_lock else None,
            double_window=float(cfg.get("double_tap_window", 0.35)),
        )
    except ImportError:
        print("缺少依赖 pynput，请先执行：pip install pynput", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - 初始化失败需给用户明确提示
        print(f"热键初始化失败：{exc}", file=sys.stderr)
        log_event("error", where="init", error=repr(exc))
        return 1

    def _on_signal(signum: int, _frame: object) -> None:
        listener.stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        # 非主线程环境无法注册信号处理，忽略即可
        with contextlib.suppress(ValueError, OSError):
            signal.signal(sig, _on_signal)

    prune(int(cfg.get("log_retention_days", 14)))
    controller.enforce_current()
    log_event("started", hotkey=combo, double_lock=double_lock, pid=os.getpid())

    snap = read_state()
    print(f"AISentinel v{__version__} 已启动", flush=True)
    print(f"  热键      : {combo}  （单击切换暂停，双击锁定）", flush=True)
    print(f"  当前状态  : {STATE_LABEL[snap.state]}", flush=True)
    print(f"  数据目录  : {home()}", flush=True)
    print("  按 Ctrl+C 退出监听（不会改变 AI 状态）", flush=True)
    notify("AISentinel 已启动", f"{combo} 暂停 / 恢复 AI", sound)

    stop_watch = threading.Event()
    watcher = threading.Thread(
        target=_target_watch_loop,
        args=(stop_watch,),
        name="aisentinel-target-watch",
        daemon=True,
    )
    watcher.start()
    try:
        listener.run()
    finally:
        stop_watch.set()
        watcher.join(timeout=1.0)
        log_event("stopped", pid=os.getpid())
        print("\nAISentinel 监听已退出（AI 状态保持不变）", flush=True)
    return 0


def _target_watch_loop(stop: threading.Event, interval: float = 2.0) -> None:
    """暂停/锁定期间持续补冻新出现的 AI 代理进程（守护线程）。

    仅在已有目标进程（``target_processes`` 或 ``watch_agents``）时枚举进程；
    冻结失败只记事件，不让线程退出。
    """
    from .backends import process as proc

    while not stop.wait(interval):
        try:
            if read_state().state == State.RUNNING:
                continue
            if not proc.configured_targets():
                continue
            newly = proc.enforce_pause()
            if newly:
                log_event(
                    "processes_suspended",
                    pids=[pid for pid, _ in newly],
                    names=[name for _, name in newly],
                    source="watch",
                )
        except Exception as exc:  # noqa: BLE001 - 守护线程不能因异常退出
            log_event("error", where="watch_targets", error=repr(exc))


def cmd_start(args: argparse.Namespace) -> int:
    """后台常驻启动监听。"""
    return start_background(args.hotkey)


def cmd_stop(args: argparse.Namespace) -> int:
    """停止后台监听（不影响 AI 状态）。"""
    return stop_listener()


def cmd_quit(args: argparse.Namespace) -> int:
    """彻底退出：恢复 AI 状态 + 停止后台监听。"""
    rc = quit_all(notify=not args.no_notify)
    print("已彻底退出：后台监听已停止，AI 恢复运行")
    return rc


# ---------------------------------------------------------------------------
# 状态与开关
# ---------------------------------------------------------------------------
def cmd_status(args: argparse.Namespace) -> int:
    """打印当前状态，可选阻塞等待恢复。"""
    snap = read_state()
    if args.json:
        print(json.dumps(snap.to_dict(), ensure_ascii=False))
    else:
        print(f"状态: {STATE_LABEL[snap.state]}  (state={snap.state})")
        if snap.reason:
            print(f"原因: {SOURCE_LABELS.get(snap.reason, snap.reason)}")
        if snap.since:
            print(
                f"时间: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(snap.since))}"
            )
        print(f"序号: {snap.seq}")
        pid = running_pid()
        print(f"监听进程: 运行中 (PID {pid})" if pid else "监听进程: 未运行")

    if args.wait:
        deadline = time.monotonic() + args.timeout if args.timeout else None
        while read_state().state != State.RUNNING:
            if deadline and time.monotonic() > deadline:
                return 4
            time.sleep(0.2)
        return 0

    return EXIT_CODES[snap.state]


def cmd_pause(args: argparse.Namespace) -> int:
    """CLI 暂停。"""
    try:
        result = Controller().pause("cli", args.reason, notify=not args.no_notify)
    except LockedStateError as exc:
        print(str(exc))
        return EXIT_CODES[State.LOCKED]
    print("已暂停 AI 操作" if result.changed else "AI 已处于暂停状态")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    """CLI 恢复。"""
    try:
        result = Controller().resume("cli", notify=not args.no_notify)
    except LockedStateError as exc:
        print(str(exc))
        return EXIT_CODES[State.LOCKED]
    print("已恢复 AI 操作" if result.changed else "AI 已在运行")
    return 0


def cmd_lock(args: argparse.Namespace) -> int:
    """CLI 锁定（热键无法恢复）。"""
    result = Controller().lock("cli")
    print(
        "已锁定 AI 操作（热键无法恢复，需 aisentinel unlock）"
        if result.changed
        else "AI 已处于锁定状态"
    )
    return 0


def cmd_unlock(args: argparse.Namespace) -> int:
    """CLI 解锁。"""
    result = Controller().unlock("cli")
    print("已解锁，AI 恢复运行" if result.changed else "当前未锁定，无需解锁")
    return 0


# ---------------------------------------------------------------------------
# 日志展示
# ---------------------------------------------------------------------------
def cmd_log(args: argparse.Namespace) -> int:
    """打印 AI 活动记录与系统事件（人类可读时间线）。"""
    print(render_log_text(args.n, args.only))
    return 0


# ---------------------------------------------------------------------------
# 配置命令（与设置界面共用 config 模块的校验/保存逻辑）
# ---------------------------------------------------------------------------
def _format_config_value(key: str, value: Any) -> str:
    if isinstance(value, bool):
        return "开" if value else "关"
    if value is None:
        return "（无）"
    if isinstance(value, list):
        return "、".join(str(v) for v in value) if value else "（空）"
    return str(value)


def cmd_config(args: argparse.Namespace) -> int:
    """查看 / 修改 / 重置配置。"""
    action = args.config_cmd
    if action == "show":
        cfg = load_config()
        if args.json:
            print(json.dumps(cfg, ensure_ascii=False, indent=2))
            return 0
        print(f"配置文件：{config_file()}")
        for key, default in DEFAULTS.items():
            value = cfg.get(key, default)
            print(
                f"  {LABELS.get(key, key)} ({key}): {_format_config_value(key, value)}"
            )
        return 0

    if action == "set":
        try:
            parsed = parse_setting(args.key, args.value)
            cfg = save_config({args.key: parsed})
        except ConfigError as exc:
            print(f"配置无效：{exc}", file=sys.stderr)
            return 1
        except OSError as exc:
            print(f"保存失败：{exc}", file=sys.stderr)
            return 1
        value = cfg.get(args.key)
        print(
            f"已设置 {LABELS.get(args.key, args.key)} ({args.key}) = {_format_config_value(args.key, value)}"
        )
        if running_pid() is not None:
            print(
                "提示：监听正在运行，执行 aisentinel stop 再 start（或重启托盘）后生效"
            )
        return 0

    if action == "reset":
        removed = reset_config()
        print(
            "已删除配置文件，恢复默认值"
            if removed
            else "配置文件不存在，当前就是默认值"
        )
        return 0

    return 1  # pragma: no cover - argparse 已限制取值


# ---------------------------------------------------------------------------
# 托盘与图形界面入口（UI 是独立进程，不阻塞/不影响后台监听）
# ---------------------------------------------------------------------------
def cmd_tray(args: argparse.Namespace) -> int:
    """启动托盘图标。"""
    from .tray import run_tray

    return run_tray()


def cmd_settings(args: argparse.Namespace) -> int:
    """打开设置窗口或活动记录窗口。"""
    from .ui import run_settings

    return run_settings(logs_only=args.logs)


def cmd_notify_host(args: argparse.Namespace) -> int:
    """内部命令：自绘通知的宿主进程（由通知通道自动拉起，无需手动调用）。"""
    from .toast import run_host

    return run_host()


# ---------------------------------------------------------------------------
# 规则引擎命令
# ---------------------------------------------------------------------------
def cmd_rules_list(args: argparse.Namespace) -> int:
    """列出当前生效的文件保护路径与规则。"""
    rules = load_rules()
    protected = load_protected_paths()
    if not rules and not protected:
        print("当前没有任何规则（规则引擎不拦截动作）")
        return 0
    if protected:
        print(f"受保护路径（共 {len(protected)} 条，优先于高级规则匹配）：")
        for i, item in enumerate(protected, 1):
            ops = OPS_LABELS.get(item.ops, item.ops)
            print(f"  {i}. [{item.effect:<5}] {item.path}  范围={ops}")
    if rules:
        if protected:
            print()
        print(f"当前生效规则（共 {len(rules)} 条）：")
        for i, rule in enumerate(rules, 1):
            detail = (
                f"  detail~={rule.detail_pattern.pattern}"
                if rule.detail_pattern
                else ""
            )
            print(
                f"  {i}. [{rule.effect:<5}] {rule.name}  action={rule.action_glob}{detail}"
            )
            if rule.message:
                print(f"       {rule.message}")
    print(
        "\n提示：AI 权限类别与敏感信息保护项请用 aisentinel policy show 查看"
        "（设置窗口「权限与拦截」页可逐项编辑）"
    )
    return 0


def cmd_rules_test(args: argparse.Namespace) -> int:
    """测试一个动作会被规则引擎如何判定。"""
    decision = evaluate_rule(args.action, args.detail)
    if decision.allowed:
        if decision.effect == "warn":
            print(f"[warn] 放行但警告：命中规则「{decision.rule}」：{decision.message}")
        else:
            print(f"[allow] 未命中任何规则（action={args.action}）")
        return 0
    print(f"[{decision.effect}] 命中规则「{decision.rule}」：{decision.message}")
    return 0


def cmd_rules_init(args: argparse.Namespace) -> int:
    """把内置默认规则写入用户规则文件。"""
    try:
        path = write_default_rules(force=args.force)
    except FileExistsError:
        print("规则文件已存在；如需覆盖请加 --force")
        return 1
    print(f"已写入默认规则：{path}")
    return 0


# ---------------------------------------------------------------------------
# 权限与拦截策略命令（policy.json）
# ---------------------------------------------------------------------------
def cmd_policy(args: argparse.Namespace) -> int:
    """查看 / 设置 / 恢复默认的 AI 权限与敏感信息保护策略。"""
    action = args.policy_cmd
    if action == "show":
        policy = load_policy()
        if args.json:
            print(json.dumps(policy_to_dict(policy), ensure_ascii=False, indent=2))
            return 0
        source = "默认策略" if not policy_file().exists() else str(policy_file())
        print(f"权限与拦截策略（{source}）")
        print(f"AI 权限（{len(CAPABILITIES)} 项，默认允许）：")
        for cap in CAPABILITIES:
            effect = policy.capabilities.get(cap.id, cap.default)
            print(
                f"  [{POLICY_EFFECT_LABELS.get(effect, effect):<5}] "
                f"{cap.title} ({cap.id}) — {cap.desc}"
            )
        print(f"敏感信息与危险操作（{len(PRESETS)} 项）：")
        for preset in PRESETS:
            effect = policy.presets.get(preset.id, preset.default)
            print(
                f"  [{POLICY_EFFECT_LABELS.get(effect, effect):<5}] "
                f"{preset.title} ({preset.id}) — {preset.desc}"
            )
        return 0

    if action == "set":
        cap_ids = {cap.id for cap in CAPABILITIES}
        preset_ids = {preset.id for preset in PRESETS}
        if args.target not in cap_ids and args.target not in preset_ids:
            print(
                f"未知的权限/保护项 ID：{args.target}（可用 aisentinel policy show 查看）",
                file=sys.stderr,
            )
            return 1
        effect = args.effect.strip().lower()
        if effect not in POLICY_EFFECTS:
            print(
                f"处理方式无效：{args.effect}（可选 {'/'.join(POLICY_EFFECTS)}）",
                file=sys.stderr,
            )
            return 1
        try:
            if args.target in cap_ids:
                save_policy(capabilities={args.target: effect})
                title = next(c.title for c in CAPABILITIES if c.id == args.target)
                kind = "权限"
            else:
                save_policy(presets={args.target: effect})
                title = next(p.title for p in PRESETS if p.id == args.target)
                kind = "保护项"
        except (PolicyError, OSError) as exc:
            print(f"保存失败：{exc}", file=sys.stderr)
            return 1
        print(
            f"已设置 {kind}「{title}」= "
            f"{POLICY_EFFECT_LABELS.get(effect, effect)}（即时生效）"
        )
        return 0

    if action == "reset":
        removed = reset_policy()
        print(
            "已删除策略文件，恢复默认权限与保护项"
            if removed
            else "策略文件不存在，当前就是默认策略"
        )
        return 0

    return 1  # pragma: no cover - argparse 已限制取值


# ---------------------------------------------------------------------------
# 自启命令
# ---------------------------------------------------------------------------
def cmd_autostart(args: argparse.Namespace) -> int:
    """管理开机自启。"""
    action = args.action or "status"
    if action == "install":
        print(autostart.install())
        print("提示：下次登录后自动后台启动；现在想立刻运行请执行 aisentinel start")
        return 0
    if action == "uninstall":
        print(autostart.uninstall())
        return 0
    enabled, detail = autostart.status()
    print(f"开机自启：{'已启用' if enabled else '未启用'}")
    print(f"  {detail}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """环境自检。"""
    return run_doctor()


def cmd_selfcheck(args: argparse.Namespace) -> int:
    """四链路自检：热键 / 通知 / 拦截 / 日志。"""
    return run_selfcheck()


# ---------------------------------------------------------------------------
# Hook 桥接与 AI 代理进程识别
# ---------------------------------------------------------------------------
def _read_hook_stdin() -> bytes:
    """读取 Hook 客户端经 stdin 传入的 JSON（兼容无 .buffer 的文本流）。"""
    stream = getattr(sys.stdin, "buffer", None)
    if stream is not None:
        return stream.read()
    return str(sys.stdin.read() or "").encode("utf-8")


def cmd_hook(args: argparse.Namespace) -> int:
    """Hook 入口：处理 PreToolUse，拦截返回退出码 2，放行返回 0。"""
    event = getattr(args, "hook_event", "pre-tool") or "pre-tool"
    if event == "install":
        from .hooks import install_client_hooks

        rc, lines = install_client_hooks()
        for line in lines:
            print(line)
        if not lines:
            print(
                "未发现 WorkBuddy / Claude Code / CodeBuddy 的用户设置，无需注册 Hook。"
            )
        elif rc == 0:
            print("Hook 已注册；重启客户端或开始新任务后生效。")
        return rc
    if event != "pre-tool":
        return 0
    try:
        raw = _read_hook_stdin()
    except (OSError, ValueError):
        raw = b""
    text = raw.decode("utf-8-sig", errors="replace").strip()
    if not text:
        return 0
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        # 输入格式异常时不误伤正常工具调用，只记一条事件便于排查
        log_event("hook_error", where="parse")
        return 0

    from .hooks import evaluate_pre_tool

    result = evaluate_pre_tool(payload)
    if result.stdout:
        sys.stdout.write(result.stdout + "\n")
        sys.stdout.flush()
    if result.stderr:
        sys.stderr.write(result.stderr + "\n")
        sys.stderr.flush()
    return int(result.exit_code)


def cmd_agents(args: argparse.Namespace) -> int:
    """列出当前检测到的已知 AI 代理进程。"""
    from .agents import KIND_LABELS, detect_agents

    agents = detect_agents()
    watch = bool(load_config().get("watch_agents", False))
    if getattr(args, "json", False):
        payload = {
            "watch_agents": watch,
            "agents": [
                {
                    "pid": item.pid,
                    "name": item.name,
                    "cmdline": item.cmdline,
                    "family": item.family,
                    "title": item.title,
                    "kind": item.kind,
                    "kind_label": KIND_LABELS.get(item.kind, item.kind),
                }
                for item in agents
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if agents:
        print(f"检测到 {len(agents)} 个 AI 代理进程：")
        for item in agents:
            kind = KIND_LABELS.get(item.kind, item.kind)
            print(f"  [{kind}] {item.title}  PID {item.pid}  {item.name}")
    else:
        print(
            "未检测到已知 AI 代理进程"
            "（WorkBuddy / ChatGPT·Skydive / Claude / Cursor 等）"
        )
    if watch:
        print("自动冻结：已开启（暂停/锁定时连带冻结以上进程）")
    else:
        print("自动冻结：未开启（执行 aisentinel config set watch_agents true 开启）")
    return 0


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """构造 argparse 解析器。"""
    p = argparse.ArgumentParser(
        prog="aisentinel", description="AI 桌面代理的本地急停开关"
    )
    p.add_argument(
        "-V", "--version", action="version", version=f"%(prog)s {__version__}"
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="前台运行全局热键监听（调试用）")
    r.add_argument("--hotkey", help="覆盖热键，例如 '<cmd>+<shift>+p'")
    r.add_argument("--no-double-lock", action="store_true", help="关闭双击锁定")
    r.set_defaults(func=cmd_run)

    for name, func, help_text, is_start in [
        ("start", cmd_start, "后台常驻启动监听", True),
        ("stop", cmd_stop, "停止后台监听（不改变 AI 状态）", False),
    ]:
        sp = sub.add_parser(name, help=help_text)
        if is_start:
            sp.add_argument("--hotkey", help="覆盖热键")
        sp.set_defaults(func=func)

    q = sub.add_parser("quit", help="彻底退出（恢复 AI + 停止后台监听）")
    q.add_argument("--no-notify", action="store_true", help="不弹退出通知")
    q.set_defaults(func=cmd_quit)

    s = sub.add_parser("status", help="查看当前状态")
    s.add_argument("--json", action="store_true", help="以 JSON 输出")
    s.add_argument("--wait", action="store_true", help="阻塞直到恢复运行")
    s.add_argument("--timeout", type=float, default=0, help="--wait 的超时秒数")
    s.set_defaults(func=cmd_status)

    for name, func, help_text in [
        ("pause", cmd_pause, "暂停 AI 操作"),
        ("resume", cmd_resume, "恢复 AI 操作"),
        ("lock", cmd_lock, "锁定 AI 操作（热键无法恢复）"),
        ("unlock", cmd_unlock, "解除锁定"),
    ]:
        sp = sub.add_parser(name, help=help_text)
        if name == "pause":
            sp.add_argument("--reason", default="")
            sp.add_argument("--no-notify", action="store_true")
        if name == "resume":
            sp.add_argument("--no-notify", action="store_true")
        sp.set_defaults(func=func)

    lg = sub.add_parser("log", help="查看 AI 活动记录与系统事件")
    lg.add_argument("-n", type=int, default=20, help="每类显示的最近条数，默认 20")
    lg.add_argument(
        "--only",
        choices=("all", "activity", "events"),
        default="all",
        help="只显示活动（activity）或系统事件（events）",
    )
    lg.set_defaults(func=cmd_log)

    tr = sub.add_parser("tray", help="启动系统托盘（无主窗口；自动确保后台监听运行）")
    tr.set_defaults(func=cmd_tray)

    se = sub.add_parser("settings", help="打开图形设置窗口（需要 tkinter）")
    se.add_argument("--logs", action="store_true", help="只打开 AI 活动记录窗口")
    se.set_defaults(func=cmd_settings)

    # 内部命令：自绘通知宿主（不出现在 --help 列表里）
    nh = sub.add_parser("notify-host", help=argparse.SUPPRESS)
    nh.set_defaults(func=cmd_notify_host)

    cf = sub.add_parser("config", help="查看 / 修改 / 重置配置")
    cf_sub = cf.add_subparsers(dest="config_cmd", required=True)
    cf_show = cf_sub.add_parser("show", help="显示当前生效配置")
    cf_show.add_argument("--json", action="store_true", help="以 JSON 输出")
    cf_show.set_defaults(func=cmd_config)
    cf_set = cf_sub.add_parser(
        "set", help="修改一个配置项，例如 config set hotkey '<cmd>+<shift>+p'"
    )
    cf_set.add_argument("key", choices=list(DEFAULTS.keys()))
    cf_set.add_argument("value", help="新值；target_processes 可用逗号分隔")
    cf_set.set_defaults(func=cmd_config)
    cf_reset = cf_sub.add_parser("reset", help="删除配置文件，恢复默认值")
    cf_reset.set_defaults(func=cmd_config)

    ru = sub.add_parser("rules", help="规则引擎：查看 / 测试 / 初始化规则")
    ru_sub = ru.add_subparsers(dest="rules_cmd", required=True)
    ru_list = ru_sub.add_parser("list", help="列出当前生效规则")
    ru_list.set_defaults(func=cmd_rules_list)
    ru_test = ru_sub.add_parser("test", help="测试一个动作的规则判定")
    ru_test.add_argument("action", help="动作标识，如 shell.exec")
    ru_test.add_argument("detail", nargs="?", default="", help="动作详情")
    ru_test.set_defaults(func=cmd_rules_test)
    ru_init = ru_sub.add_parser("init", help="写入内置默认规则文件")
    ru_init.add_argument("--force", action="store_true", help="覆盖已存在的规则文件")
    ru_init.set_defaults(func=cmd_rules_init)

    po = sub.add_parser("policy", help="权限与敏感信息保护：查看 / 设置 / 恢复默认")
    po_sub = po.add_subparsers(dest="policy_cmd", required=True)
    po_show = po_sub.add_parser("show", help="显示 AI 权限与敏感信息保护项策略")
    po_show.add_argument("--json", action="store_true", help="以 JSON 输出")
    po_show.set_defaults(func=cmd_policy)
    po_set = po_sub.add_parser(
        "set", help="设置一项权限/保护项的处理方式（如 policy set shell pause）"
    )
    po_set.add_argument("target", help="权限或保护项 ID（如 shell、credentials）")
    po_set.add_argument("effect", help="allow / warn / block / pause / lock")
    po_set.set_defaults(func=cmd_policy)
    po_reset = po_sub.add_parser("reset", help="删除 policy.json，恢复默认策略")
    po_reset.set_defaults(func=cmd_policy)

    au = sub.add_parser("autostart", help="开机自启：install / uninstall / status")
    au.add_argument(
        "action",
        nargs="?",
        choices=("install", "uninstall", "status"),
        default="status",
    )
    au.set_defaults(func=cmd_autostart)

    hk = sub.add_parser(
        "hook",
        help="Hook 桥接：拦截 WorkBuddy / Claude Code / CodeBuddy 的工具调用（PreToolUse）",
    )
    hk.add_argument(
        "hook_event",
        nargs="?",
        default="pre-tool",
        choices=("pre-tool", "install"),
        help="Hook 事件：pre-tool 处理回调；install 把 Hook 注册进本机客户端设置",
    )
    hk.set_defaults(func=cmd_hook)

    ag = sub.add_parser(
        "agents", help="列出检测到的 AI 代理进程（WorkBuddy / Skydive / Claude 等）"
    )
    ag.add_argument("--json", action="store_true", help="以 JSON 输出")
    ag.set_defaults(func=cmd_agents)

    d = sub.add_parser("doctor", help="环境自检")
    d.set_defaults(func=cmd_doctor)

    sc = sub.add_parser("selfcheck", help="四链路自检（热键/通知/拦截/日志）")
    sc.set_defaults(func=cmd_selfcheck)

    return p


def _ensure_utf8_stdio() -> None:
    """让中文输出在管道/重定向下也稳定为 UTF-8（避免 Windows cp936 乱码）。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(Exception):
                reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口。

    Args:
        argv: 参数列表；None 时取 sys.argv[1:]。

    Returns:
        进程退出码。
    """
    _ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
