"""自绘系统通知卡片（Windows 优先通道）。

以前 Windows 用 PowerShell 发气泡通知，通知抬头永远显示 "Windows PowerShell"，
看起来像脚本弹窗。这里改成 AISentinel 自己的通知卡片：

* ``request(title, message)``：把通知请求写成 ``runtime/toast/*.json`` 文件，
  并确保通知宿主进程在跑（隐藏子命令 ``aisentinel notify-host``）；
* 宿主是独立的无窗口 Tk 进程：轮询请求目录，在屏幕右下角（任务栏上方）
  堆叠显示卡片，空闲后自动退出；短命的 CLI 命令和后台监听都能用；
* 卡片内容：状态色圆形图标 + 品牌行 + 标题 + 正文 + 关闭按钮，
  圆角（Win11 DWM）、淡入淡出、悬停暂停倒计时、不抢焦点。
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import subprocess
import time
import uuid
from typing import Any

try:  # 无 tkinter 的精简 Python 仍可用请求队列 / 标题推断
    import tkinter as tk
except ImportError:  # pragma: no cover - 取决于运行环境
    tk = None  # type: ignore[assignment]

from . import paths
from .backends.filelock import InstanceLock
from .theme import (
    Palette,
    apply_dwm,
    enable_dpi_awareness,
    font,
    get_palette,
    work_area,
)

DEFAULT_DURATION = 5000
POLL_MS = 120
IDLE_EXIT_SECONDS = 12.0
WIDTH = 380
MARGIN = 14
GAP = 10
_CLOSE_HOVER = "#E5484D"

# 每个 Tk 根上当前显示的通知（按显示顺序，最新的在末尾）
_ACTIVE: dict[int, list[Toast]] = {}


def infer_kind(title: str) -> str:
    """根据标题推断卡片状态色：暂停/恢复/锁定/信息。"""
    if "解锁" in title or "恢复" in title or "启动" in title or "运行" in title:
        return "running"
    if "暂停" in title:
        return "paused"
    if "锁定" in title:
        return "locked"
    return "info"


def _strip_brand(title: str) -> str:
    """去掉标题里重复的 "AISentinel：" 前缀（卡片顶部已有品牌行）。"""
    for sep in ("：", ":", " — ", " - "):
        prefix, found, rest = title.partition(sep)
        if found and prefix.strip().lower() == "aisentinel" and rest.strip():
            return rest.strip()
    return title


class Toast:
    """一条通知卡片窗口（由 ``show_toast`` 创建并自动管理生命周期）。"""

    def __init__(
        self,
        root: tk.Misc,
        *,
        title: str,
        body: str,
        kind: str,
        palette: Palette,
        duration: int = DEFAULT_DURATION,
        approval: dict[str, Any] | None = None,
    ) -> None:
        self.root = root
        self.palette = palette
        self.kind = kind if kind in ("running", "paused", "locked", "info") else "info"
        self.approval: dict[str, Any] | None = None
        if isinstance(approval, dict) and approval.get("id"):
            self.approval = approval
            try:
                wait_ms = int(float(approval.get("timeout", 60)) * 1000)
            except (TypeError, ValueError):
                wait_ms = 60000
            # 确认卡片不自动消失，只留安全兜底（后端超时会按拦截处理）
            self._duration = max(5000, wait_ms + 2000)
        else:
            self._duration = max(800, int(duration))
        self._closed = False
        self._timers: set[str] = set()
        self._dismiss_timer: str | None = None
        self._alpha = 0.0
        self.height = 96

        top = tk.Toplevel(root)
        self.top = top
        top.withdraw()
        top.overrideredirect(True)
        top.configure(bg=palette.surface)
        with contextlib.suppress(tk.TclError):
            top.attributes("-topmost", True)
        with contextlib.suppress(tk.TclError):
            top.attributes("-toolwindow", True)

        frame = tk.Frame(
            top,
            bg=palette.surface,
            highlightthickness=1,
            highlightbackground=palette.border,
            highlightcolor=palette.border,
            bd=0,
        )
        self.frame = frame
        frame.pack(fill="both", expand=True)

        inner = tk.Frame(frame, bg=palette.surface)
        inner.pack(fill="both", expand=True, padx=15, pady=13)
        inner.columnconfigure(1, weight=1)

        self._icon_photo = self._load_icon()
        self._icon_label = tk.Label(inner, bg=palette.surface, image=self._icon_photo)
        self._icon_label.grid(row=1, column=0, rowspan=2, sticky="n", padx=(0, 12))

        tk.Label(
            inner,
            text="AISentinel",
            bg=palette.surface,
            fg=palette.muted,
            font=font(8, weight="bold"),
            anchor="w",
        ).grid(row=0, column=1, sticky="w")

        self._close = tk.Label(
            inner,
            text="✕",
            bg=palette.surface,
            fg=palette.faint,
            font=font(9),
            cursor="hand2",
            padx=2,
        )
        self._close.grid(row=0, column=2, sticky="ne", padx=(4, 0), pady=(0, 0))
        self._close.bind("<Button-1>", self._on_close_click)
        self._close.bind("<Enter>", self._on_close_enter)
        self._close.bind("<Leave>", self._on_close_leave)

        self._title = tk.Label(
            inner,
            text=_strip_brand(str(title)),
            bg=palette.surface,
            fg=palette.text,
            font=font(11, weight="bold"),
            anchor="w",
            justify="left",
            wraplength=280,
        )
        self._title.grid(row=1, column=1, columnspan=2, sticky="w", pady=(3, 4))

        self._body = tk.Label(
            inner,
            text=str(body),
            bg=palette.surface,
            fg=palette.muted,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=300,
        )
        self._body.grid(row=2, column=1, columnspan=2, sticky="w", padx=(0, 10))

        self._allow_btn: tk.Label | None = None
        self._deny_btn: tk.Label | None = None
        if self.approval is not None:
            actions = tk.Frame(inner, bg=palette.surface)
            actions.grid(row=3, column=1, columnspan=2, sticky="e", pady=(11, 0))
            self._deny_btn = self._make_button(
                actions, "拦截", primary=False, command=lambda: self._decide(False)
            )
            self._deny_btn.pack(side="left", padx=(0, 8))
            self._allow_btn = self._make_button(
                actions, "允许继续", primary=True, command=lambda: self._decide(True)
            )
            self._allow_btn.pack(side="left")

        top.bind("<ButtonRelease-1>", self._on_click)
        frame.bind("<Enter>", self._on_enter)
        frame.bind("<Leave>", self._on_leave)

    # ---- 确认卡片按钮 -----------------------------------------------------
    def _make_button(
        self, master: tk.Misc, text: str, *, primary: bool, command: Any
    ) -> tk.Label:
        """确认卡片上的操作按钮（危险动作按钮用强调色）。"""
        p = self.palette
        bg = p.accent if primary else p.surface
        hover = p.accent_hover if primary else p.surface_alt
        fg = p.on_accent if primary else p.text
        btn = tk.Label(
            master,
            text=text,
            bg=bg,
            fg=fg,
            font=font(9, weight="bold"),
            padx=13,
            pady=5,
            cursor="hand2",
            highlightthickness=0 if primary else 1,
            highlightbackground=p.border,
        )
        btn.bind("<Button-1>", lambda _e: command())
        btn.bind("<Enter>", lambda _e: btn.configure(bg=hover))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
        return btn

    def _decide(self, approved: bool) -> None:
        """用户点击「允许继续」或「拦截」：写回结果并关闭卡片。"""
        if self._closed:
            return
        approval = self.approval or {}
        approval_id = str(approval.get("id") or "")
        if approval_id:
            write_approval_response(approval_id, approved)
        self.close()

    # ---- 基础 -------------------------------------------------------------
    def _load_icon(self) -> tk.PhotoImage:
        from .icons import icon_png

        try:
            data = base64.b64encode(icon_png(self.kind, 40)).decode("ascii")
            return tk.PhotoImage(data=data)
        except Exception:  # noqa: BLE001 - 图标失败不阻塞通知
            return tk.PhotoImage(width=40, height=40)

    def _after(self, ms: int, callback: Any) -> str | None:
        if self._closed:
            return None
        with contextlib.suppress(tk.TclError):
            job = self.top.after(ms, callback)
            self._timers.add(job)
            return job
        return None

    def _cancel(self, job: str | None) -> None:
        if not job:
            return
        self._timers.discard(job)
        with contextlib.suppress(tk.TclError):
            self.top.after_cancel(job)

    # ---- 定位与显示 -------------------------------------------------------
    def measure(self) -> int:
        """计算卡片高度（先隐藏状态下量需求高度）。"""
        with contextlib.suppress(tk.TclError):
            self.top.update_idletasks()
            self.height = max(72, int(self.frame.winfo_reqheight()))
        return self.height

    def place(self, right: int, bottom: int) -> None:
        """把卡片放到 (right, bottom) 为右下角的屏幕位置。"""
        height = self.measure()
        x = int(right) - WIDTH
        y = int(bottom) - height
        with contextlib.suppress(tk.TclError):
            self.top.geometry(f"{WIDTH}x{height}+{x}+{y}")

    def present(self) -> None:
        """淡入显示并开始自动关闭倒计时（位置由 ``place`` 预先设好）。"""
        with contextlib.suppress(tk.TclError):
            self.top.attributes("-alpha", 0.0)
            self.top.deiconify()
            apply_dwm(self.top, dark=self.palette.dark, rounded=True)
            self.top.lift()
        self._fade(to=1.0)
        self._arm_dismiss()

    def _fade(self, *, to: float, then: Any = None) -> None:
        up = to > self._alpha
        step = 0.14 if up else 0.2
        self._alpha = min(to, self._alpha + step) if up else max(to, self._alpha - step)
        with contextlib.suppress(tk.TclError):
            self.top.attributes("-alpha", round(self._alpha, 2))
        if abs(self._alpha - to) < 1e-6:
            if then is not None:
                then()
            return
        self._after(14, lambda: self._fade(to=to, then=then))

    # ---- 倒计时 -----------------------------------------------------------
    def _arm_dismiss(self) -> None:
        self._cancel(self._dismiss_timer)
        self._dismiss_timer = self._after(self._duration, self.dismiss)

    def _on_enter(self, _event: Any = None) -> None:
        if self.approval is not None:
            return  # 确认卡片必须等用户点击，悬停不暂停计时
        self._cancel(self._dismiss_timer)
        self._dismiss_timer = None

    def _on_leave(self, _event: Any = None) -> None:
        if not self._closed and self.approval is None:
            self._arm_dismiss()

    def _on_click(self, _event: Any = None) -> None:
        if self.approval is not None:
            return  # 点卡片空白处不消失，必须点按钮
        self.dismiss()

    def _on_close_click(self, _event: Any = None) -> str:
        if self.approval is not None:
            self._decide(False)  # 点右上角 ✕ 视为拦截
            return "break"
        self.close()
        return "break"

    def _on_close_enter(self, _event: Any = None) -> None:
        with contextlib.suppress(tk.TclError):
            self._close.configure(fg=_CLOSE_HOVER)

    def _on_close_leave(self, _event: Any = None) -> None:
        with contextlib.suppress(tk.TclError):
            self._close.configure(fg=self.palette.faint)

    # ---- 关闭 -------------------------------------------------------------
    def dismiss(self) -> None:
        """淡出后关闭。"""
        if self._closed:
            return
        self._cancel(self._dismiss_timer)
        self._dismiss_timer = None
        self._fade(to=0.0, then=self.close)

    def close(self) -> None:
        """立即关闭并让其余通知重新堆叠。"""
        if self._closed:
            return
        self._closed = True
        for job in list(self._timers):
            self._cancel(job)
        self._timers.clear()
        with contextlib.suppress(tk.TclError):
            self.top.destroy()
        _remove(self.root, self)


def _active(root: tk.Misc) -> list[Toast]:
    return _ACTIVE.setdefault(id(root), [])


def _remove(root: tk.Misc, toast: Toast) -> None:
    items = _ACTIVE.get(id(root))
    if not items:
        return
    with contextlib.suppress(ValueError):
        items.remove(toast)
    _relayout(root)
    if not items:
        _ACTIVE.pop(id(root), None)


def _relayout(root: tk.Misc) -> None:
    """从右下角向上堆叠当前所有通知。"""
    items = _ACTIVE.get(id(root)) or []
    if not items:
        return
    left, top_edge, right, bottom_edge = work_area(root)
    right_edge = right - MARGIN
    cursor = bottom_edge - MARGIN
    for toast in reversed(items):  # 最新的在最下面
        if toast._closed:
            continue
        toast.place(right_edge, cursor)
        cursor -= toast.height + GAP


def write_approval_response(approval_id: str, approved: bool) -> None:
    """把用户点击结果原子写回响应文件（Hook 进程轮询读取）。"""
    try:
        directory = paths.approval_dir()
        directory.mkdir(parents=True, exist_ok=True)
        target = paths.approval_response_file(approval_id)
        tmp = target.with_name(f".{target.name}.tmp")
        tmp.write_text(
            json.dumps({"approved": bool(approved), "ts": time.time()}),
            encoding="utf-8",
        )
        os.replace(tmp, target)
    except OSError:
        pass


def show_toast(
    root: tk.Misc,
    *,
    title: str,
    body: str,
    kind: str | None = None,
    duration: int = DEFAULT_DURATION,
    palette: Palette | None = None,
    approval: dict[str, Any] | None = None,
) -> Toast:
    """在当前 Tk 进程中显示一条通知卡片（自动堆叠、自动消失）。"""
    palette = palette or get_palette()
    resolved = kind or infer_kind(title)
    toast = Toast(
        root,
        title=title,
        body=body,
        kind=resolved,
        palette=palette,
        duration=duration,
        approval=approval,
    )
    _active(root).append(toast)
    _relayout(root)  # 先把所有卡片（含新卡片）排好位置
    toast.present()
    return toast


# ---------------------------------------------------------------------------
# 通知宿主进程（跨进程队列）
# ---------------------------------------------------------------------------
def _read_requests() -> list[dict[str, Any]]:
    """消费请求目录里的所有通知请求。"""
    result: list[dict[str, Any]] = []
    try:
        files = sorted(paths.toast_dir().glob("*.json"))
    except OSError:
        return result
    for path in files:
        data: Any = None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        with contextlib.suppress(OSError):
            path.unlink()
        if isinstance(data, dict):
            result.append(data)
    return result


def _host_alive() -> bool:
    lock = InstanceLock(paths.toast_lock_file())
    if lock.acquire():
        lock.release()
        return False
    return True


def _spawn_host() -> bool:
    """拉起通知宿主（无窗口、脱离当前进程）。"""
    from .service import notify_host_argv

    argv = notify_host_argv()
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(argv, **kwargs)
        return True
    except OSError:
        return False


def request(
    title: str,
    message: str,
    *,
    kind: str | None = None,
    approval: dict[str, Any] | None = None,
) -> bool:
    """投递一条通知：写请求文件并确保宿主进程在运行。

    Args:
        title: 通知标题。
        message: 通知正文。
        kind: 图标语义（running / paused / locked / info），缺省按标题推断。
        approval: 确认请求 ``{"id": ..., "timeout": 秒}``；带上后卡片显示
            「拦截」「允许继续」按钮并写回 ``paths.approval_dir()``。

    Returns:
        True 表示请求已投递（宿主已在运行或成功拉起）；False 表示当前环境
        无法使用自绘通知（调用方应回退到其它通道）。
    """
    if os.environ.get("AISENTINEL_NO_TOAST"):
        return False
    try:
        directory = paths.toast_dir()
        directory.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {
            "title": str(title),
            "message": str(message),
            "kind": kind or infer_kind(title),
            "ts": time.time(),
        }
        if approval is not None:
            payload["approval"] = approval
        name = f"{time.time_ns()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        tmp = directory / f"{name}.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        target = directory / f"{name}.json"
        os.replace(tmp, target)
    except OSError:
        return False
    if _host_alive() or _spawn_host():
        return True
    with contextlib.suppress(OSError):
        target.unlink()
    return False


def run_host() -> int:
    """通知宿主入口：单个 Tk 进程内堆叠显示所有通知，空闲后退出。"""
    with contextlib.suppress(Exception):
        enable_dpi_awareness()
    lock = InstanceLock(paths.toast_lock_file())
    if not lock.acquire():
        return 0

    root: tk.Tk | None = None
    released = False
    try:
        root = tk.Tk()
        root.withdraw()
        palette = get_palette()
        state = {"idle": time.monotonic()}

        def tick() -> None:
            nonlocal released
            requests = _read_requests()
            for data in requests:
                with contextlib.suppress(Exception):
                    show_toast(
                        root,
                        title=str(data.get("title") or "AISentinel"),
                        body=str(data.get("message") or ""),
                        kind=data.get("kind"),
                        palette=palette,
                        approval=data.get("approval"),
                    )
            busy = bool(requests) or bool(_ACTIVE.get(id(root)))
            if busy:
                state["idle"] = time.monotonic()
            elif time.monotonic() - state["idle"] >= IDLE_EXIT_SECONDS:
                lock.release()
                released = True
                if _read_requests() and lock.acquire():
                    released = False
                    state["idle"] = time.monotonic()
                else:
                    root.quit()
                    return
            root.after(POLL_MS, tick)

        root.after(POLL_MS, tick)
        root.mainloop()
        return 0
    except Exception:  # noqa: BLE001 - 通知宿主失败静默退出
        return 1
    finally:
        if root is not None:
            with contextlib.suppress(Exception):
                root.destroy()
        if not released:
            lock.release()
