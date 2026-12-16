"""图形界面：设置窗口 + AI 活动记录窗口（tkinter，按需导入）。

视觉上使用 ``theme`` 的深浅色调色板 + ``widgets`` 的自绘圆角卡片 / 按钮 /
开关 / 细滚动条，跟随系统深色模式；界面进程是独立进程，不参与监听；
保存设置后若后台监听正在运行会自动重启它。

缺少 tkinter 时（例如某些精简版 Python）给出提示并退回命令行
``aisentinel config``。
"""

from __future__ import annotations

import base64
import contextlib
import io
import re
import sys
from typing import Any

from . import theme
from .backends import autostart
from .backends.filelock import InstanceLock
from .config import ConfigError, load_config, save_config
from .controller import Controller, LockedStateError
from .paths import home, settings_lock_file
from .policy import (
    CAPABILITIES,
    PRESETS,
    PolicyError,
    default_capability_values,
    default_preset_values,
    load_policy,
    normalize_policy,
    save_policy,
)
from .policy import EFFECT_LABELS as POLICY_EFFECT_LABELS
from .rendering import render_log_text
from .rules import (
    EFFECT_LABELS,
    OPS_LABELS,
    RulesError,
    default_protected_config,
    load_protected_paths,
    normalize_protected_paths,
    save_protected_paths,
)
from .service import listener_alive, running_pid, start_background, stop_listener
from .state import STATE_LABEL, State, read_state
from .theme import Palette, apply_dwm, enable_dpi_awareness, font, state_color

# 兼容旧引用（颜色实际来自调色板）
UI_MSG_OK = "#15803d"
UI_MSG_ERR = "#b91c1c"

_LOG_LINE_RE = re.compile(r"^(\s+)(\d{2}-\d{2} \d{2}:\d{2}:\d{2})(\s+)(.*)$")
_ACTIVITY_TAGS = {
    "已执行": "ok",
    "已执行·警告": "warn",
    "已拦截·暂停": "warn",
    "已拦截·锁定": "danger",
    "已拦截·规则": "danger",
}


class UiUnavailable(ImportError):
    """运行环境缺少 tkinter。"""


def _load_tk() -> tuple[Any, Any, Any]:
    """延迟导入 tkinter（字面 import 让 PyInstaller 能收集 Tk 运行库）。"""
    try:
        import tkinter as tk
        from tkinter import font as tkfont
        from tkinter import messagebox, ttk
    except ImportError as exc:  # pragma: no cover - 取决于运行环境
        raise UiUnavailable(
            "当前 Python 未包含 tkinter，无法打开图形界面。"
            "请使用官方 Python，或改用命令行：aisentinel config show / set"
        ) from exc
    return tk, ttk, (messagebox, tkfont)


def _set_window_icon(root: Any, tk: Any) -> None:
    """用当前状态的图标做窗口/任务栏图标。"""
    try:
        from .icons import icon_png

        data = base64.b64encode(icon_png(read_state().state)).decode("ascii")
        image = tk.PhotoImage(data=data)
        root.iconphoto(True, image)
        root._aisentinel_icon = image  # type: ignore[attr-defined]  # 防止被 GC
    except Exception:  # noqa: BLE001 - 图标失败不影响窗口
        pass


def _photo_for(tk: Any, cache: dict[str, Any], state: str, size: int = 64) -> Any:
    """按状态取（并缓存）指定尺寸的 Tk PhotoImage。"""
    key = f"{state}:{size}"
    photo = cache.get(key)
    if photo is None:
        from .icons import icon_png

        data = base64.b64encode(icon_png(state, size)).decode("ascii")
        photo = tk.PhotoImage(data=data)
        cache[key] = photo
    return photo


# ---------------------------------------------------------------------------
# AI 活动记录窗口
# ---------------------------------------------------------------------------
class LogWindow:
    """活动记录 + 系统事件的可视化窗口：彩色标签、细滚动条、每 2 秒刷新。"""

    def __init__(self, master: Any, *, standalone: bool = False) -> None:
        self.tk, self.ttk, (self._messagebox, self._tkfont) = _load_tk()
        from . import widgets

        tk = self.tk
        p = theme.get_palette()
        self.palette: Palette = p
        self.top = master if standalone else tk.Toplevel(master)
        self.top.title("AISentinel — AI 活动记录")
        self.top.configure(bg=p.bg)
        self.top.geometry("920x640")
        self.top.minsize(680, 440)

        root = self.top
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        header = tk.Frame(root, bg=p.bg)
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(18, 12))
        header.columnconfigure(0, weight=1)
        tk.Label(
            header,
            text="AI 活动记录",
            bg=p.bg,
            fg=p.text,
            font=font(16, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            header,
            text="最近 200 条 · 每 2 秒自动刷新",
            bg=p.bg,
            fg=p.muted,
            font=font(9),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(3, 0))
        widgets.RoundButton(
            header,
            "立即刷新",
            self.refresh,
            palette=p,
            size=9,
            padx=14,
            pady=7,
            bg=p.bg,
        ).grid(row=0, column=1, rowspan=2, sticky="e")

        card = widgets.Card(root, p, padx=8, pady=8, radius=14, expand=True)
        card.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 22))
        body = card.content
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        self.text = tk.Text(
            body,
            wrap="word",
            bg=p.surface,
            fg=p.text,
            insertbackground=p.text,
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=10,
            pady=8,
            spacing1=2,
            spacing3=3,
            font=font(10, mono=True),
            selectbackground=p.accent_soft,
            selectforeground=p.text,
            state="disabled",
        )
        self.text.grid(row=0, column=0, sticky="nsew")
        scroll = widgets.ThinScrollbar(body, p, self.text.yview, bg=p.surface)
        scroll.grid(row=0, column=1, sticky="ns", padx=(2, 0))
        self.text.configure(yscrollcommand=scroll.set)
        self._configure_tags()

        self._content = ""
        self._after_id: str | None = None
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()
        self._schedule()

    def _configure_tags(self) -> None:
        p = self.palette
        t = self.text
        t.tag_configure(
            "heading", foreground=p.text, font=font(11, weight="bold"), spacing1=8
        )
        t.tag_configure("ts", foreground=p.faint)
        t.tag_configure("ok", foreground=p.ok)
        t.tag_configure("warn", foreground=p.warn)
        t.tag_configure("danger", foreground=p.danger)
        t.tag_configure("accent", foreground=p.accent)
        t.tag_configure("muted", foreground=p.muted)

    def _insert_content(self, content: str) -> None:
        """按行插入并着色：时间戳灰、状态彩色、详情正常色。"""
        t = self.text
        t.configure(state="normal")
        t.delete("1.0", "end")
        for line in content.splitlines():
            if not line.strip():
                t.insert("end", "\n")
                continue
            if not line.startswith("  "):
                t.insert("end", line + "\n", "heading")
                continue
            match = _LOG_LINE_RE.match(line)
            if not match:
                t.insert("end", line + "\n")
                continue
            indent, ts, gap, rest = match.groups()
            t.insert("end", indent)
            t.insert("end", ts, "ts")
            t.insert("end", gap)
            if rest.startswith("["):
                end = rest.find("]")
                if end > 0:
                    badge = rest[1:end]
                    tail = rest[end + 1 :]
                    t.insert("end", rest[: end + 1], _ACTIVITY_TAGS.get(badge, "muted"))
                    t.insert("end", tail)
                else:
                    t.insert("end", rest)
            else:
                tag = "accent"
                if rest.startswith("AI 已暂停"):
                    tag = "warn"
                elif rest.startswith(("AI 已锁定", "错误")):
                    tag = "danger"
                elif rest.startswith(("AI 已恢复", "AI 已解锁", "监听启动")):
                    tag = "ok"
                cut = rest.find(" (")
                label = rest if cut < 0 else rest[:cut]
                tail = "" if cut < 0 else rest[cut:]
                t.insert("end", label, tag)
                if tail:
                    t.insert("end", tail, "muted")
            t.insert("end", "\n")
        t.configure(state="disabled")

    def refresh(self) -> None:
        """重新读取日志；内容变化才替换文本（尽量保持滚动位置）。"""
        try:
            content = render_log_text(200)
        except Exception as exc:  # noqa: BLE001 - 日志读取异常不能拖垮窗口
            content = f"读取日志失败：{exc}"
        if content == self._content:
            return
        self._content = content
        keep = 0.0
        with contextlib.suppress(Exception):
            if self.text.get("1.0", "end").strip():
                keep = self.text.yview()[0]
        self._insert_content(content)
        with contextlib.suppress(Exception):
            self.text.yview_moveto(keep)

    def _schedule(self) -> None:
        with contextlib.suppress(Exception):
            self._after_id = self.top.after(2000, self._tick)

    def _tick(self) -> None:
        self.refresh()
        self._schedule()

    def close(self) -> None:
        if self._after_id is not None:
            with contextlib.suppress(Exception):
                self.top.after_cancel(self._after_id)
            self._after_id = None
        with contextlib.suppress(Exception):
            self.top.destroy()


_OPS_CYCLE: list[tuple[str, str]] = [(key, OPS_LABELS[key]) for key in OPS_LABELS]
_EFFECT_CYCLE: list[tuple[str, str]] = [
    (key, EFFECT_LABELS[key]) for key in ("pause", "block", "lock", "warn")
]

# 设置窗口页签：(键, 标题)
TABS: tuple[tuple[str, str], ...] = (
    ("basic", "基础"),
    ("policy", "权限与拦截"),
    ("files", "文件保护"),
    ("system", "后台与高级"),
)


# ---------------------------------------------------------------------------
# 权限 / 保护项的一行（处理方式循环按钮）
# ---------------------------------------------------------------------------
_POLICY_CYCLE: tuple[str, ...] = ("allow", "warn", "ask", "block", "pause", "lock")


def _effect_tone(palette: Palette, effect: str) -> tuple[str, str, str] | None:
    """处理方式对应的按钮语义配色；allow 返回 None（普通次按钮）。"""
    if effect == "warn":
        return (palette.accent_soft, palette.accent, palette.accent)
    if effect == "ask":
        return (palette.accent, palette.accent, palette.on_accent)
    if effect == "pause":
        return (palette.warn_soft, palette.warn, palette.warn)
    if effect == "block":
        return (palette.danger_soft, palette.danger, palette.danger)
    if effect == "lock":
        return (palette.danger, palette.danger, palette.on_accent)
    return None


class _EffectRow:
    """权限或保护项的一行：标题 + 说明 + 处理方式按钮（点击循环切换）。"""

    def __init__(
        self,
        master: Any,
        palette: Palette,
        tk: Any,
        widgets: Any,
        *,
        title: str,
        desc: str,
        effect: str = "allow",
        wrap: int = 220,
    ) -> None:
        self.palette = palette
        self.effect = effect if effect in _POLICY_CYCLE else "allow"
        self.frame = tk.Frame(master, bg=palette.surface)
        self.frame.columnconfigure(0, weight=1)
        self.title_label = tk.Label(
            self.frame,
            text=title,
            bg=palette.surface,
            fg=palette.text,
            font=font(10, weight="bold"),
            anchor="w",
        )
        self.title_label.grid(row=0, column=0, sticky="w")
        self.btn = widgets.RoundButton(
            self.frame,
            self._label(),
            self._cycle,
            palette=palette,
            variant="secondary",
            size=9,
            padx=10,
            pady=5,
            min_width=76,
            tone=_effect_tone(palette, self.effect),
        )
        self.btn.grid(row=0, column=1, sticky="e", padx=(8, 0))
        self.desc_label = tk.Label(
            self.frame,
            text=desc,
            bg=palette.surface,
            fg=palette.muted,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=wrap,
        )
        self.desc_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))

    def _label(self) -> str:
        return POLICY_EFFECT_LABELS.get(self.effect, self.effect)

    def _cycle(self) -> None:
        idx = _POLICY_CYCLE.index(self.effect)
        self.set(_POLICY_CYCLE[(idx + 1) % len(_POLICY_CYCLE)])

    def set(self, effect: str) -> None:
        """设置处理方式并同步按钮文字与配色。"""
        if effect not in _POLICY_CYCLE:
            return
        self.effect = effect
        self.btn.configure(text=self._label(), tone=_effect_tone(self.palette, effect))


# ---------------------------------------------------------------------------
# 设置窗口
# ---------------------------------------------------------------------------
class _ProtectedRow:
    """「文件保护」中的一行：路径输入 + 操作范围 + 处理方式 + 移除。"""

    def __init__(
        self,
        master: Any,
        palette: Palette,
        tk: Any,
        widgets: Any,
        *,
        path: str = "",
        ops: str = "all",
        effect: str = "pause",
        on_remove: Any = None,
    ) -> None:
        self._palette = palette
        self._tk = tk
        self._on_remove = on_remove
        self._ops_keys = [key for key, _ in _OPS_CYCLE]
        self._effect_keys = [key for key, _ in _EFFECT_CYCLE]
        self.ops = ops if ops in OPS_LABELS else "all"
        self.effect = effect if effect in EFFECT_LABELS else "pause"
        self.path_var = tk.StringVar(value=path)

        self.frame = tk.Frame(master, bg=palette.surface)
        self.entry = widgets.make_entry(self.frame, palette, self.path_var, size=9)
        self.entry.pack(side="left", fill="x", expand=True, ipady=3)

        self.ops_btn = widgets.RoundButton(
            self.frame,
            self._ops_text(),
            self._cycle_ops,
            palette=palette,
            size=9,
            padx=10,
            pady=5,
        )
        self.ops_btn.pack(side="left", padx=(8, 0))

        self.effect_btn = widgets.RoundButton(
            self.frame,
            self._effect_text(),
            self._cycle_effect,
            palette=palette,
            size=9,
            padx=10,
            pady=5,
        )
        self.effect_btn.pack(side="left", padx=(6, 0))

        self.remove_btn = widgets.RoundButton(
            self.frame,
            "移除",
            self._remove,
            palette=palette,
            variant="ghost",
            size=9,
            padx=8,
            pady=5,
        )
        self.remove_btn.pack(side="left", padx=(4, 0))

    def _ops_text(self) -> str:
        return f"范围：{OPS_LABELS[self.ops]}"

    def _effect_text(self) -> str:
        return f"处理：{EFFECT_LABELS[self.effect]}"

    def _cycle_ops(self) -> None:
        idx = self._ops_keys.index(self.ops)
        self.ops = self._ops_keys[(idx + 1) % len(self._ops_keys)]
        self.ops_btn.configure(text=self._ops_text())

    def _cycle_effect(self) -> None:
        idx = self._effect_keys.index(self.effect)
        self.effect = self._effect_keys[(idx + 1) % len(self._effect_keys)]
        self.effect_btn.configure(text=self._effect_text())

    def _remove(self) -> None:
        if self._on_remove is not None:
            self._on_remove(self)

    def get(self) -> dict[str, Any] | None:
        """返回规范化前的保护项；路径为空返回 None。"""
        path = self.path_var.get().strip()
        if not path:
            return None
        return {"path": path, "ops": self.ops, "effect": self.effect}

    def destroy(self) -> None:
        with contextlib.suppress(Exception):
            self.frame.destroy()


class SettingsWindow:
    """主设置窗口：状态卡 + 热键/保护/自启/高级设置 + 保存并应用。"""

    def __init__(self, root: Any) -> None:
        self.tk, self.ttk, (self._messagebox, self._tkfont) = _load_tk()
        from . import widgets

        self._widgets = widgets
        tk = self.tk
        p = theme.get_palette()
        self.palette: Palette = p
        self.root = root
        self.root.title("AISentinel 设置")
        self.root.configure(bg=p.bg)
        self.root.geometry("780x840")
        self.root.minsize(700, 520)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self.cfg = load_config()
        self._after_id: str | None = None
        self._log_window: LogWindow | None = None
        self._icons: dict[str, Any] = {}
        self._path_rows: list[_ProtectedRow] = []
        self.current_tab = "basic"
        self.tab_buttons: dict[str, Any] = {}
        self._tab_buttons = self.tab_buttons
        self._cards: list[tuple[str, Any]] = []
        self.capability_rows: dict[str, _EffectRow] = {}
        self.preset_rows: dict[str, _EffectRow] = {}

        self.hotkey_var = tk.StringVar(value=str(self.cfg.get("hotkey", "")))
        self.double_lock_var = tk.BooleanVar(
            value=bool(self.cfg.get("double_tap_lock", True))
        )
        self.window_var = tk.StringVar(
            value=f"{float(self.cfg.get('double_tap_window', 0.35)):g}"
        )
        self.record_var = tk.BooleanVar(
            value=bool(self.cfg.get("record_actions", True))
        )
        self.rules_var = tk.BooleanVar(value=bool(self.cfg.get("rules_enabled", True)))
        self.watch_agents_var = tk.BooleanVar(
            value=bool(self.cfg.get("watch_agents", False))
        )
        self.autostart_var = tk.BooleanVar(value=self._autostart_enabled())
        self.status_var = tk.StringVar()
        self.listener_var = tk.StringVar()
        self.how_var = tk.StringVar()
        self.msg_var = tk.StringVar(value="")

        self._build()
        self._fit_window()
        self.refresh_status()
        self._schedule_status()
        self._apply_window_style()

    def _apply_window_style(self) -> None:
        with contextlib.suppress(Exception):
            self.root.update_idletasks()
            apply_dwm(self.root, dark=self.palette.dark)

    # ---- 构建界面 -----------------------------------------------------
    def _build(self) -> None:
        tk = self.tk
        widgets = self._widgets
        p = self.palette
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        # ---- 头部：图标 + 品牌 --------------------------------------------
        self.header = tk.Frame(root, bg=p.bg)
        self.header.grid(row=0, column=0, sticky="ew", padx=26, pady=(20, 12))
        self.header.columnconfigure(1, weight=1)
        self.header_icon = tk.Label(self.header, bg=p.bg)
        self.header_icon.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 14))
        tk.Label(
            self.header,
            text="AISentinel",
            bg=p.bg,
            fg=p.text,
            font=font(18, weight="bold"),
            anchor="w",
        ).grid(row=0, column=1, sticky="w")
        tk.Label(
            self.header,
            text="AI 桌面代理的本地急停开关 · 设置与后台管理",
            bg=p.bg,
            fg=p.muted,
            font=font(9),
            anchor="w",
        ).grid(row=1, column=1, sticky="w", pady=(2, 0))

        # ---- 状态卡（固定在顶部，任何页签都能一键暂停/锁定）-------------------
        status_card = widgets.Card(root, p, padx=20, pady=18)
        status_card.grid(row=1, column=0, sticky="ew", padx=26, pady=(0, 12))
        self._status_card = status_card
        content = status_card.content
        self.status_label = tk.Label(
            content,
            textvariable=self.status_var,
            bg=p.surface,
            fg=p.ok,
            font=font(16, weight="bold"),
            anchor="w",
        )
        self.status_label.pack(fill="x")
        tk.Label(
            content,
            textvariable=self.listener_var,
            bg=p.surface,
            fg=p.muted,
            font=font(9),
            anchor="w",
        ).pack(fill="x", pady=(3, 14))

        buttons = tk.Frame(content, bg=p.surface)
        buttons.pack(fill="x")
        self.toggle_btn = widgets.RoundButton(
            buttons,
            "暂停 AI",
            self.on_toggle,
            palette=p,
            variant="primary",
            min_width=104,
        )
        self.toggle_btn.pack(side="left")
        self.lock_btn = widgets.RoundButton(
            buttons, "锁定 AI", self.on_lock, palette=p, min_width=92
        )
        self.lock_btn.pack(side="left", padx=(8, 0))
        self.unlock_btn = widgets.RoundButton(
            buttons, "解锁 AI", self.on_unlock, palette=p, min_width=92
        )
        self.unlock_btn.pack(side="left", padx=(8, 0))
        tk.Label(
            content,
            textvariable=self.how_var,
            bg=p.surface,
            fg=p.muted,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=560,
        ).pack(fill="x", pady=(12, 0))
        tk.Label(
            content,
            text="改完下面的设置点“保存并应用”；热键、规则等改动会自动重启后台监听生效。",
            bg=p.surface,
            fg=p.faint,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x", pady=(6, 0))

        # ---- 页签栏 ---------------------------------------------------------
        self.tabbar = tk.Frame(root, bg=p.bg)
        self.tabbar.grid(row=2, column=0, sticky="ew", padx=26, pady=(0, 12))
        for key, label in TABS:
            btn = widgets.RoundButton(
                self.tabbar,
                label,
                lambda k=key: self._show_tab(k),
                palette=p,
                variant="primary" if key == self.current_tab else "ghost",
                size=10,
                padx=14,
                pady=7,
            )
            btn.pack(side="left", padx=(0 if not self._tab_buttons else 6, 0))
            self._tab_buttons[key] = btn

        # ---- 可滚动内容区 ---------------------------------------------------
        body = tk.Frame(root, bg=p.bg)
        body.grid(row=3, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        self.canvas = tk.Canvas(body, bg=p.bg, highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar = widgets.ThinScrollbar(body, p, self.canvas.yview, bg=p.bg)
        self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 6), pady=6)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        inner = tk.Frame(self.canvas, bg=p.bg)
        self.inner = inner
        inner.columnconfigure(0, weight=1)
        self._canvas_window = self.canvas.create_window(
            (0, 0), window=inner, anchor="nw"
        )

        def on_inner_configure(_event: Any = None) -> None:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))

        def on_canvas_configure(event: Any) -> None:
            self.canvas.itemconfigure(self._canvas_window, width=event.width)

        inner.bind("<Configure>", on_inner_configure)
        self.canvas.bind("<Configure>", on_canvas_configure)
        root.bind_all("<MouseWheel>", self._on_mousewheel, add="+")
        if sys.platform.startswith("linux"):
            root.bind_all("<Button-4>", lambda _e: self._scroll_units(-1), add="+")
            root.bind_all("<Button-5>", lambda _e: self._scroll_units(1), add="+")

        row = 0

        # ---- 保护设置 -------------------------------------------------------
        protect = widgets.Card(inner, p, title="保护设置")
        protect.grid(row=row, column=0, sticky="ew", padx=26, pady=(0, 14))
        self._cards.append(("basic", protect))
        row += 1
        content = protect.content

        hotkey_row = tk.Frame(content, bg=p.surface)
        hotkey_row.pack(fill="x")
        tk.Label(
            hotkey_row,
            text="全局热键",
            bg=p.surface,
            fg=p.text,
            font=font(10),
            anchor="w",
        ).pack(side="left")
        self.hotkey_entry = widgets.make_entry(hotkey_row, p, self.hotkey_var, width=30)
        self.hotkey_entry.pack(side="left", padx=(14, 0), ipady=4)
        tk.Label(
            content,
            text="pynput 语法，例如 <ctrl>+<shift>+p 或 <cmd>+<shift>+esc",
            bg=p.surface,
            fg=p.faint,
            font=font(9),
            anchor="w",
        ).pack(fill="x", pady=(5, 0))

        self._divider(content)

        self._switch_row(
            content,
            "连按两次热键进入锁定",
            "锁定后热键暂时失效，需要在这里或命令行解锁",
            self.double_lock_var,
        )

        window_row = tk.Frame(content, bg=p.surface)
        window_row.pack(fill="x", pady=(10, 2))
        tk.Label(
            window_row,
            text="双击判定窗口",
            bg=p.surface,
            fg=p.text,
            font=font(10),
            anchor="w",
        ).pack(side="left")
        self.window_entry = widgets.make_entry(window_row, p, self.window_var, width=6)
        self.window_entry.pack(side="left", padx=(14, 6), ipady=3)
        tk.Label(
            window_row,
            text="秒",
            bg=p.surface,
            fg=p.muted,
            font=font(10),
        ).pack(side="left")
        tk.Label(
            window_row,
            text="（0.05–5）",
            bg=p.surface,
            fg=p.faint,
            font=font(9),
        ).pack(side="left", padx=(6, 0))

        self._divider(content)

        self._switch_row(
            content,
            "记录 AI 的每个动作到活动日志",
            "关闭后只记录被拦截与警告的动作",
            self.record_var,
        )
        self._switch_row(
            content,
            "启用规则引擎与文件保护",
            "总开关：关闭后不再按下方文件保护、权限与规则拦截或暂停 AI",
            self.rules_var,
        )

        # ---- 权限与拦截：AI 权限 ---------------------------------------------
        policy_values = load_policy()
        capabilities_card = widgets.Card(
            inner, p, title="AI 权限控制 · 允许 AI 使用哪些能力"
        )
        capabilities_card.grid(row=row, column=0, sticky="ew", padx=26, pady=(0, 14))
        self._cards.append(("policy", capabilities_card))
        row += 1
        content = capabilities_card.content
        tk.Label(
            content,
            text=(
                "默认保护项按风险预设（密钥拦截、钱包锁定，其它重要操作弹卡片问你）。"
                "点右侧按钮切换：允许 → 仅警告 → 询问用户 → 拦截 → 暂停 AI → 锁定 AI；"
                "「询问用户」= 拦截后弹确认卡片，你点「允许继续」则 AI 继续执行本次操作，"
                "点「拦截」或超时则阻止；「暂停/锁定」会立刻让 AI 停下来，需要你恢复/解锁后才能继续。"
            ),
            bg=p.surface,
            fg=p.muted,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x", pady=(0, 6))
        cap_grid = tk.Frame(content, bg=p.surface)
        cap_grid.pack(fill="x", pady=(2, 0))
        cap_grid.columnconfigure(0, weight=1, uniform="cap")
        cap_grid.columnconfigure(1, weight=1, uniform="cap")
        cap_cols = [tk.Frame(cap_grid, bg=p.surface), tk.Frame(cap_grid, bg=p.surface)]
        cap_cols[0].grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        cap_cols[1].grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        half = (len(CAPABILITIES) + 1) // 2
        for idx, cap in enumerate(CAPABILITIES):
            col = cap_cols[0 if idx < half else 1]
            row_widget = _EffectRow(
                col,
                p,
                tk,
                widgets,
                title=cap.title,
                desc=cap.desc,
                effect=policy_values.capabilities.get(cap.id, cap.default),
                wrap=214,
            )
            row_widget.frame.pack(fill="x", pady=6)
            self.capability_rows[cap.id] = row_widget
        cap_actions = tk.Frame(content, bg=p.surface)
        cap_actions.pack(fill="x", pady=(8, 0))
        widgets.RoundButton(
            cap_actions,
            "恢复默认（全部允许）",
            self.restore_default_capabilities,
            palette=p,
            variant="ghost",
            size=9,
            padx=10,
            pady=6,
        ).pack(side="left")

        # ---- 权限与拦截：敏感信息与危险操作 -----------------------------------
        presets_card = widgets.Card(inner, p, title="敏感信息与危险操作 · 具体拦截什么")
        presets_card.grid(row=row, column=0, sticky="ew", padx=26, pady=(0, 14))
        self._cards.append(("policy", presets_card))
        row += 1
        content = presets_card.content
        tk.Label(
            content,
            text=(
                "内置保护项默认开启：AI 上报的动作触及这些文件、数据或命令时，"
                "按右侧处理方式拦截（涉及密钥/隐私/危险系统命令会自动暂停或锁定 AI）。"
            ),
            bg=p.surface,
            fg=p.muted,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x", pady=(0, 6))
        preset_grid = tk.Frame(content, bg=p.surface)
        preset_grid.pack(fill="x", pady=(2, 0))
        preset_grid.columnconfigure(0, weight=1, uniform="preset")
        preset_grid.columnconfigure(1, weight=1, uniform="preset")
        preset_cols = [
            tk.Frame(preset_grid, bg=p.surface),
            tk.Frame(preset_grid, bg=p.surface),
        ]
        preset_cols[0].grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        preset_cols[1].grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        half = (len(PRESETS) + 1) // 2
        for idx, preset in enumerate(PRESETS):
            col = preset_cols[0 if idx < half else 1]
            row_widget = _EffectRow(
                col,
                p,
                tk,
                widgets,
                title=preset.title,
                desc=preset.desc,
                effect=policy_values.presets.get(preset.id, preset.default),
                wrap=202,
            )
            row_widget.frame.pack(fill="x", pady=6)
            self.preset_rows[preset.id] = row_widget
        preset_actions = tk.Frame(content, bg=p.surface)
        preset_actions.pack(fill="x", pady=(8, 0))
        widgets.RoundButton(
            preset_actions,
            "恢复默认保护项",
            self.restore_default_presets,
            palette=p,
            variant="ghost",
            size=9,
            padx=10,
            pady=6,
        ).pack(side="left")
        tk.Label(
            content,
            text=(
                "说明：保护项与权限策略仅对调用 check()/guarded()/@guard 上报的动作生效；"
                "匹配动作标识（如 file.read）与动作详情文本里的路径/命令。"
            ),
            bg=p.surface,
            fg=p.faint,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x", pady=(8, 0))

        # ---- 文件保护 -------------------------------------------------------
        protect_files = widgets.Card(inner, p, title="文件保护 · AI 操作哪些文件时制止")
        protect_files.grid(row=row, column=0, sticky="ew", padx=26, pady=(0, 14))
        self._cards.append(("files", protect_files))
        row += 1
        content = protect_files.content
        tk.Label(
            content,
            text=(
                "添加要保护的文件夹或文件；AI 通过 check()/guarded() 上报的动作详情里"
                "出现该路径时，按右侧选择的处理方式执行。"
            ),
            bg=p.surface,
            fg=p.muted,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x", pady=(0, 8))

        self._paths_box = tk.Frame(content, bg=p.surface)
        self._paths_box.pack(fill="x")
        self._paths_empty = tk.Label(
            self._paths_box,
            text="暂无保护路径：AI 操作任何文件都不会按路径拦截。",
            bg=p.surface,
            fg=p.muted,
            font=font(9),
            anchor="w",
        )
        self._paths_empty.pack(fill="x", pady=2)
        path_actions = tk.Frame(content, bg=p.surface)
        path_actions.pack(fill="x", pady=(8, 0))
        widgets.RoundButton(
            path_actions,
            "+ 添加保护路径",
            self.add_path_row,
            palette=p,
            size=9,
            padx=12,
            pady=6,
        ).pack(side="left")
        widgets.RoundButton(
            path_actions,
            "恢复默认列表",
            self.restore_default_paths,
            palette=p,
            variant="ghost",
            size=9,
            padx=10,
            pady=6,
        ).pack(side="left", padx=(6, 0))
        tk.Label(
            content,
            text=(
                "范围：全部操作 = 任何动作详情里出现该路径（含 shell 命令）；"
                "删除/写入/读取 = 只对相应的 file.* 动作生效。\n"
                "处理：暂停 AI = 暂停并拦截本次动作（需手动恢复）；拦截 = 只拦截本次；"
                "询问用户 = 弹确认卡片，点「允许继续」放行本次；"
                "锁定 AI = 锁定并拦截（需解锁）；仅警告 = 放行但在日志中标记。\n"
                "支持 ~ 与环境变量（如 $HOME、%USERPROFILE%）；"
                "路径匹配不区分大小写与 / \\。"
            ),
            bg=p.surface,
            fg=p.faint,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x", pady=(10, 0))

        self._set_path_rows(
            [
                {"path": item.path, "ops": item.ops, "effect": item.effect}
                for item in load_protected_paths()
            ]
        )

        # ---- 后台与开机自启 --------------------------------------------------
        background = widgets.Card(inner, p, title="后台与开机自启")
        background.grid(row=row, column=0, sticky="ew", padx=26, pady=(0, 14))
        self._cards.append(("system", background))
        row += 1
        content = background.content
        self._switch_row(
            content,
            "登录系统后自动在后台启动监听",
            "监听常驻后台，不需要打开任何窗口；关闭托盘或设置窗不会停止保护",
            self.autostart_var,
        )
        tk.Label(
            content,
            text="托盘菜单「退出托盘」只关界面、后台继续；「彻底退出」会停止后台并恢复 AI。数据目录可用下方“打开数据目录”查看。",
            bg=p.surface,
            fg=p.faint,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x", pady=(8, 0))

        # ---- 高级 -----------------------------------------------------------
        advanced = widgets.Card(inner, p, title="高级 · L1 强制挂起（默认关闭）")
        advanced.grid(row=row, column=0, sticky="ew", padx=26, pady=(0, 10))
        self._cards.append(("system", advanced))
        row += 1
        content = advanced.content
        self._switch_row(
            content,
            "自动冻结 AI 代理进程",
            "暂停/锁定时连带冻结检测到的 WorkBuddy、OpenAI Skydive / ChatGPT、"
            "Claude、Cursor 等代理；不会冻结本工具及承载它的上层进程",
            self.watch_agents_var,
        )
        self._divider(content)
        tk.Label(
            content,
            text="也可以手动追加目标进程（每行一个进程名或命令行片段，留空 = 不追加）；"
            "暂停/锁定时冻结命中的进程，恢复时解冻。",
            bg=p.surface,
            fg=p.muted,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x", pady=(0, 2))

        text_frame = tk.Frame(content, bg=p.surface)
        text_frame.pack(fill="x", pady=(8, 6))
        text_frame.columnconfigure(0, weight=1)
        self.targets_text = widgets.make_text(text_frame, p, mono=True)
        self.targets_text.configure(height=4, wrap="none")
        self.targets_text.grid(row=0, column=0, sticky="ew")
        self._targets_scroll = widgets.ThinScrollbar(
            text_frame, p, self.targets_text.yview, bg=p.surface
        )
        self._targets_scroll.grid(row=0, column=1, sticky="ns", padx=(2, 0))
        self.targets_text.configure(yscrollcommand=self._targets_scroll.set)
        targets = self.cfg.get("target_processes") or []
        self.targets_text.insert("1.0", "\n".join(str(t) for t in targets))
        tk.Label(
            content,
            text="示例：claude.exe、ai-agent、python.exe --run-agent（注意不要填系统进程）",
            bg=p.surface,
            fg=p.faint,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=600,
        ).pack(fill="x", pady=(2, 0))

        # ---- 底部操作栏（固定，不随内容滚动）-----------------------------------
        self.footer = tk.Frame(root, bg=p.surface)
        self.footer.grid(row=4, column=0, sticky="ew")
        tk.Frame(self.footer, bg=p.border, height=1).pack(fill="x")
        bar = tk.Frame(self.footer, bg=p.surface)
        bar.pack(fill="x", padx=26, pady=14)
        bar.columnconfigure(0, weight=1)
        self.msg_label = tk.Label(
            bar,
            textvariable=self.msg_var,
            bg=p.surface,
            fg=p.ok,
            font=font(9),
            anchor="w",
            justify="left",
            wraplength=300,
        )
        self.msg_label.grid(row=0, column=0, sticky="w")
        actions = tk.Frame(bar, bg=p.surface)
        actions.grid(row=0, column=1, sticky="e")
        widgets.RoundButton(
            actions,
            "查看活动记录",
            self.open_logs,
            palette=p,
            variant="ghost",
            size=9,
            padx=12,
            pady=7,
        ).pack(side="left")
        widgets.RoundButton(
            actions,
            "打开数据目录",
            self.open_data_dir,
            palette=p,
            variant="ghost",
            size=9,
            padx=12,
            pady=7,
        ).pack(side="left", padx=(2, 0))
        widgets.RoundButton(
            actions,
            "取消",
            self.close,
            palette=p,
            size=9,
            padx=16,
            pady=7,
        ).pack(side="left", padx=(12, 0))
        widgets.RoundButton(
            actions,
            "保存并应用",
            self.on_save,
            palette=p,
            variant="primary",
            size=9,
            weight="bold",
            padx=18,
            pady=7,
        ).pack(side="left", padx=(8, 0))
        self._show_tab(self.current_tab)

    def _divider(self, parent: Any) -> None:
        self.tk.Frame(parent, bg=self.palette.border, height=1).pack(fill="x", pady=12)

    def _switch_row(
        self,
        parent: Any,
        title: str,
        desc: str,
        variable: Any,
    ) -> Any:
        """一行开关设置：左侧标题+说明，右侧拨动开关。"""
        p = self.palette
        tk = self.tk
        row = tk.Frame(parent, bg=p.surface)
        row.pack(fill="x", pady=5)
        text = tk.Frame(row, bg=p.surface)
        text.pack(side="left", fill="x", expand=True)
        tk.Label(
            text,
            text=title,
            bg=p.surface,
            fg=p.text,
            font=font(10, weight="bold"),
            anchor="w",
        ).pack(fill="x")
        if desc:
            tk.Label(
                text,
                text=desc,
                bg=p.surface,
                fg=p.muted,
                font=font(9),
                anchor="w",
                justify="left",
                wraplength=520,
            ).pack(fill="x", pady=(1, 0))
        switch = self._widgets.ToggleSwitch(row, variable, p, bg=p.surface)
        switch.pack(side="right", padx=(12, 0))
        return switch

    # ---- 文件保护列表 ---------------------------------------------------
    def _set_path_rows(self, entries: list[dict[str, Any]]) -> None:
        """用给定保护项重建列表（替换前销毁旧行）。"""
        for row in self._path_rows:
            row.destroy()
        self._path_rows = []
        for item in entries:
            self._append_path_row(
                str(item.get("path", "")),
                str(item.get("ops", "all")),
                str(item.get("effect", "pause")),
            )
        self._refresh_paths_empty()

    def _append_path_row(
        self, path: str = "", ops: str = "all", effect: str = "pause"
    ) -> _ProtectedRow:
        row = _ProtectedRow(
            self._paths_box,
            self.palette,
            self.tk,
            self._widgets,
            path=path,
            ops=ops,
            effect=effect,
            on_remove=self._remove_path_row,
        )
        row.frame.pack(fill="x", pady=3)
        self._path_rows.append(row)
        self._refresh_paths_empty()
        return row

    def add_path_row(self) -> _ProtectedRow:
        """新增一条空白保护路径并聚焦输入框。"""
        row = self._append_path_row("", "all", "pause")
        with contextlib.suppress(Exception):
            row.entry.focus_set()
        return row

    def _remove_path_row(self, row: _ProtectedRow) -> None:
        with contextlib.suppress(ValueError):
            self._path_rows.remove(row)
        row.destroy()
        self._refresh_paths_empty()

    def _refresh_paths_empty(self) -> None:
        with contextlib.suppress(Exception):
            if self._path_rows:
                self._paths_empty.pack_forget()
            else:
                self._paths_empty.pack(fill="x", pady=2)

    def restore_default_paths(self) -> None:
        """把保护列表恢复为内置默认（仍需点“保存并应用”才落盘）。"""
        self._set_path_rows(default_protected_config())
        self._set_msg("已载入默认文件保护列表，点“保存并应用”后生效", error=False)

    # ---- 权限与保护项编辑 ------------------------------------------------
    def _set_capability_values(self, values: dict[str, str]) -> None:
        for cid, row in self.capability_rows.items():
            row.set(values.get(cid, "allow"))

    def _set_preset_values(self, values: dict[str, str]) -> None:
        for pid, row in self.preset_rows.items():
            row.set(values.get(pid, "allow"))

    def restore_default_capabilities(self) -> None:
        """把 AI 权限恢复为默认（全部允许），仍需点“保存并应用”才落盘。"""
        self._set_capability_values(default_capability_values())
        self._set_msg(
            "已恢复默认权限策略（全部允许），点“保存并应用”后生效", error=False
        )

    def restore_default_presets(self) -> None:
        """把敏感信息与危险操作保护项恢复为内置默认，仍需保存才落盘。"""
        self._set_preset_values(default_preset_values())
        self._set_msg("已恢复默认保护项，点“保存并应用”后生效", error=False)

    # ---- 页签切换 -------------------------------------------------------
    def _show_tab(self, name: str) -> None:
        """切换设置页签：只显示该页的卡片，其它卡片隐藏。"""
        if name not in self._tab_buttons:
            return
        self.current_tab = name
        for key, btn in self._tab_buttons.items():
            btn.configure(variant="primary" if key == name else "ghost")
        for tab, card in self._cards:
            if tab == name:
                card.grid()
            else:
                card.grid_remove()
        with contextlib.suppress(Exception):
            self.canvas.yview_moveto(0)
        with contextlib.suppress(Exception):
            self.root.after_idle(self._refresh_scroll)

    def _refresh_scroll(self) -> None:
        """内容区变化后重算滚动范围。"""
        with contextlib.suppress(Exception):
            self.inner.update_idletasks()
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _fit_window(self) -> None:
        """按内容需求设置窗口大小，并居中限制在可用桌面内。"""
        with contextlib.suppress(Exception):
            for _ in range(3):
                self.root.update_idletasks()
            need_h = (
                self.header.winfo_reqheight()
                + self._status_card.winfo_reqheight()
                + self.tabbar.winfo_reqheight()
                + self.inner.winfo_reqheight()
                + self.footer.winfo_reqheight()
                + 70
            )
            left, top, right, bottom = theme.work_area(self.root)
            avail_w = max(right - left, 400)
            avail_h = max(bottom - top, 320)
            width = min(820, max(720, avail_w - 140))
            height = min(max(need_h, 680), avail_h - 70)
            x = left + (avail_w - width) // 2
            y = top + max((avail_h - height) // 3, 16)
            self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _scroll_units(self, steps: int) -> None:
        """按“单位”滚动内容区；steps 为正向下。"""
        if steps:
            with contextlib.suppress(Exception):
                self.canvas.yview_scroll(steps, "units")

    def _on_mousewheel(self, event: Any) -> None:
        """内容区滚轮滚动（macOS 的 delta 是小整数，Windows 是 120 的倍数）。

        只响应事件源属于设置窗口自身的滚轮事件，避免滚动活动记录子窗口时
        把背后的设置窗口也带着滚。
        """
        widget = getattr(event, "widget", None)
        if widget is not None:
            with contextlib.suppress(Exception):
                if widget.winfo_toplevel() is not self.root:
                    return
        delta = getattr(event, "delta", 0)
        if not delta:
            return
        if sys.platform == "darwin":
            self._scroll_units(-int(delta))
            return
        steps = int(-delta / 120)
        if steps == 0:
            steps = -1 if delta > 0 else 1
        self._scroll_units(steps)

    # ---- 状态刷新 -----------------------------------------------------
    def _autostart_enabled(self) -> bool:
        try:
            return bool(autostart.status()[0])
        except OSError:
            return False

    def _set_header_icon(self, state: str) -> None:
        with contextlib.suppress(Exception):
            photo = _photo_for(self.tk, self._icons, state, 48)
            self.header_icon.configure(image=photo)
            self.header_icon._aisentinel_icon = photo  # type: ignore[attr-defined]

    def refresh_status(self) -> None:
        snap = read_state()
        self.status_var.set(f"AI 状态：{STATE_LABEL[snap.state]}")
        self._set_header_icon(snap.state)
        with contextlib.suppress(Exception):
            self.status_label.configure(fg=state_color(self.palette, snap.state))
        pid = running_pid()
        self.listener_var.set(
            f"后台监听：运行中 (PID {pid})" if pid else "后台监听：未运行"
        )
        self._refresh_how_hint()
        if snap.state == State.RUNNING:
            self.toggle_btn.configure(text="暂停 AI", state="normal")
            self.lock_btn.configure(state="normal")
            self.unlock_btn.configure(state="disabled")
        elif snap.state == State.PAUSED:
            self.toggle_btn.configure(text="恢复 AI", state="normal")
            self.lock_btn.configure(state="normal")
            self.unlock_btn.configure(state="disabled")
        else:
            self.toggle_btn.configure(text="暂停 AI", state="disabled")
            self.lock_btn.configure(state="disabled")
            self.unlock_btn.configure(state="normal")

    def _refresh_how_hint(self) -> None:
        """状态卡里的“何时暂停 AI”说明（随热键设置变化）。"""
        with contextlib.suppress(Exception):
            cfg = load_config()
            hotkey = str(cfg.get("hotkey") or "<ctrl>+<shift>+p")
            ways = [f"热键 {hotkey} 单击暂停/恢复"]
            if cfg.get("double_tap_lock", True):
                ways.append("连按两次锁定")
            ways.append("托盘面板或本窗口按钮")
            ways.append("命中“权限与拦截”“文件保护”里设为暂停/锁定的项")
            self.how_var.set("何时暂停 AI：" + "；".join(ways) + "。")

    def _schedule_status(self) -> None:
        with contextlib.suppress(Exception):
            self._after_id = self.root.after(800, self._tick_status)

    def _tick_status(self) -> None:
        with contextlib.suppress(Exception):
            self.refresh_status()
            self._schedule_status()

    # ---- 按钮动作 -----------------------------------------------------
    def _controller(self) -> Controller:
        return Controller(sound=load_config().get("sound"))

    def _set_msg(self, text: str, *, error: bool = False) -> None:
        self.msg_var.set(text)
        self.msg_label.configure(fg=self.palette.danger if error else self.palette.ok)

    def on_toggle(self) -> None:
        snap = read_state()
        try:
            if snap.state == State.RUNNING:
                self._controller().pause("ui")
            elif snap.state == State.PAUSED:
                self._controller().resume("ui")
        except LockedStateError:
            self._set_msg("当前为锁定状态，请先点“解锁 AI”", error=True)
        self.refresh_status()

    def on_lock(self) -> None:
        with contextlib.suppress(LockedStateError):
            self._controller().lock("ui")
        self.refresh_status()

    def on_unlock(self) -> None:
        with contextlib.suppress(LockedStateError):
            self._controller().unlock("ui")
        self.refresh_status()

    def on_save(self) -> None:
        """校验并保存设置；必要时切换开机自启并重启后台监听。"""
        try:
            window = float(self.window_var.get().strip())
        except ValueError:
            self._set_msg("保存失败：双击判定窗口必须是数字（例如 0.35）", error=True)
            return

        targets = [
            line.strip()
            for line in self.targets_text.get("1.0", "end").splitlines()
            if line.strip()
        ]
        # 先校验文件保护列表：路径为空的行忽略，其它非法值直接报错不落盘
        entries: list[dict[str, Any]] = []
        for row in self._path_rows:
            item = row.get()
            if item is not None:
                entries.append(item)
        try:
            entries = normalize_protected_paths(entries)
        except RulesError as exc:
            self._set_msg(f"保存失败：{exc}", error=True)
            return
        try:
            policy_update = normalize_policy(
                capabilities={
                    cid: row.effect for cid, row in self.capability_rows.items()
                },
                presets={pid: row.effect for pid, row in self.preset_rows.items()},
            )
        except PolicyError as exc:
            self._set_msg(f"保存失败：{exc}", error=True)
            return
        updates: dict[str, Any] = {
            "hotkey": self.hotkey_var.get(),
            "double_tap_lock": bool(self.double_lock_var.get()),
            "double_tap_window": window,
            "record_actions": bool(self.record_var.get()),
            "rules_enabled": bool(self.rules_var.get()),
            "target_processes": targets,
            "watch_agents": bool(self.watch_agents_var.get()),
        }
        try:
            self.cfg = save_config(updates)
        except ConfigError as exc:
            self._set_msg(f"保存失败：{exc}", error=True)
            return
        except OSError as exc:
            self._set_msg(f"保存失败：{exc}", error=True)
            return

        try:
            save_protected_paths(entries)
        except (RulesError, OSError) as exc:
            self._set_msg(f"设置已保存，但文件保护保存失败：{exc}", error=True)
            return

        try:
            save_policy(
                capabilities=policy_update.capabilities,
                presets=policy_update.presets,
            )
        except (PolicyError, OSError) as exc:
            self._set_msg(f"设置已保存，但权限与拦截策略保存失败：{exc}", error=True)
            return

        # 同步规范化后的值回界面
        self.hotkey_var.set(str(self.cfg.get("hotkey", "")))
        self.window_var.set(f"{float(self.cfg.get('double_tap_window', 0.35)):g}")

        autostart_note = ""
        try:
            want = bool(self.autostart_var.get())
            enabled = self._autostart_enabled()
            if want != enabled:
                autostart.install() if want else autostart.uninstall()
                autostart_note = "；开机自启已开启" if want else "；开机自启已关闭"
        except OSError as exc:
            autostart_note = f"；开机自启设置失败：{exc}"

        restarted = False
        listener_note = ""
        if listener_alive():
            with contextlib.redirect_stdout(io.StringIO()):
                stop_listener()
            restarted = start_background(quiet=True) == 0
            listener_note = "，后台监听已重启" if restarted else "，但后台监听重启失败"
        else:
            listener_note = "（后台监听当前未运行，下次启动生效）"

        self._set_msg(f"已保存并应用{autostart_note}{listener_note}", error=False)
        self.refresh_status()

    def open_logs(self) -> None:
        if self._log_window is not None:
            with contextlib.suppress(Exception):
                if self._log_window.top.winfo_exists():
                    self._log_window.top.lift()
                    self._log_window.refresh()
                    return
        self._log_window = LogWindow(self.root)

    def open_data_dir(self) -> None:
        import os
        import subprocess

        path = home()
        path.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except (OSError, AttributeError) as exc:
            self._set_msg(f"无法打开数据目录：{exc}", error=True)

    def close(self) -> None:
        if self._after_id is not None:
            with contextlib.suppress(Exception):
                self.root.after_cancel(self._after_id)
            self._after_id = None
        if self._log_window is not None:
            self._log_window.close()
        with contextlib.suppress(Exception):
            self.root.unbind_all("<MouseWheel>")
        if sys.platform.startswith("linux"):
            for seq in ("<Button-4>", "<Button-5>"):
                with contextlib.suppress(Exception):
                    self.root.unbind_all(seq)
        with contextlib.suppress(Exception):
            self.root.destroy()


def run_settings(*, logs_only: bool = False) -> int:
    """启动设置窗口（或只启动活动记录窗口）；返回进程退出码。"""
    try:
        tk, _ttk, _extras = _load_tk()
    except UiUnavailable as exc:
        print(str(exc), file=sys.stderr)
        return 1

    lock = InstanceLock(settings_lock_file())
    if not lock.acquire():
        return 0  # 已有设置窗口在打开

    root = None
    try:
        enable_dpi_awareness()
        root = tk.Tk()
        root.withdraw()
        _set_window_icon(root, tk)
        if logs_only:
            LogWindow(root, standalone=True)
        else:
            SettingsWindow(root)
        root.deiconify()
        if sys.platform == "darwin":
            # macOS 下新进程的 Tk 窗口容易开在终端/其它应用后面：短暂置顶并抢焦点
            with contextlib.suppress(Exception):

                def _drop_topmost() -> None:
                    if root is not None:
                        with contextlib.suppress(Exception):
                            root.attributes("-topmost", False)

                root.attributes("-topmost", True)
                root.lift()
                root.focus_force()
                root.after(350, _drop_topmost)
        with contextlib.suppress(Exception):
            root.update_idletasks()
            apply_dwm(root, dark=theme.get_palette().dark)
        root.mainloop()
        return 0
    except Exception as exc:  # noqa: BLE001 - GUI 启动失败给出可读信息
        print(f"设置窗口启动失败：{exc}", file=sys.stderr)
        return 1
    finally:
        if root is not None:
            with contextlib.suppress(Exception):
                root.destroy()
        lock.release()
