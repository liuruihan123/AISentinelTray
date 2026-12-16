"""托盘弹出面板：自绘卡片（状态徽标 + 主操作 + 开关 + 导航 + 退出）。

托盘进程的主线程跑 Tk 事件循环，pystray 图标收到左右键后调用 ``show()``。
面板是独立顶层窗口（无边框、圆角、置顶、不随托盘菜单样式走），
关闭面板只是 ``withdraw``；退出面板不会停止后台监听。
"""

from __future__ import annotations

import base64
import contextlib
import tkinter as tk
from typing import Any, Callable

from .service import listener_alive, running_pid
from .state import STATE_LABEL, State, read_state
from .theme import Palette, apply_dwm, font, state_color, work_area
from .widgets import Badge, RoundButton, ToggleSwitch

POPUP_WIDTH = 336


class _MenuRow(tk.Frame):
    """可悬停高亮的菜单行：文字（可带说明）+ 可选右侧控件。"""

    def __init__(
        self,
        master: tk.Misc,
        palette: Palette,
        text: str,
        command: Callable[[], Any] | None = None,
        *,
        hint: str | None = None,
        muted: bool = False,
    ) -> None:
        super().__init__(master, bg=palette.surface, cursor="hand2")
        self.palette = palette
        self._command = command
        self._hover = False
        self._text_widgets: list[tk.Widget] = [self]
        self._extra: list[tk.Widget] = []
        self.columnconfigure(0, weight=1)

        self._label = tk.Label(
            self,
            text=text,
            bg=palette.surface,
            fg=palette.muted if muted else palette.text,
            font=font(10),
            anchor="w",
        )
        self._label.grid(row=0, column=0, sticky="w", padx=(8, 0), pady=3)
        self._text_widgets.append(self._label)

        self._hint_widget: tk.Label | None = None
        if hint:
            self._hint_widget = tk.Label(
                self,
                text=hint,
                bg=palette.surface,
                fg=palette.faint,
                font=font(9),
                anchor="e",
            )
            self._hint_widget.grid(row=0, column=1, sticky="e", padx=(8, 8), pady=3)
            self._text_widgets.append(self._hint_widget)

        self._bind_hover(self._text_widgets)
        if command is not None:
            for widget in self._text_widgets:
                widget.configure(cursor="hand2")
                widget.bind("<ButtonRelease-1>", self._on_click, add="+")

    def set_trailing(self, widget: tk.Widget) -> None:
        """在行尾放一个控件（例如开关），并把它纳入悬停变色。"""
        widget.grid(row=0, column=2, sticky="e", padx=(10, 8), pady=3)
        self._extra.append(widget)
        if not isinstance(widget, ToggleSwitch):
            widget.configure(cursor="hand2")
            widget.bind("<ButtonRelease-1>", self._on_click, add="+")
        self._bind_hover([widget])

    def _bind_hover(self, widgets: list[tk.Widget]) -> None:
        for widget in widgets:
            widget.bind("<Enter>", self._on_enter, add="+")
            widget.bind("<Leave>", self._on_leave, add="+")

    def _paint(self, color: str) -> None:
        for widget in [*self._text_widgets, *self._extra]:
            with contextlib.suppress(tk.TclError):
                widget.configure(bg=color)

    def _on_enter(self, _event: Any = None) -> None:
        self._hover = True
        self._paint(self.palette.hover)

    def _on_leave(self, _event: Any = None) -> None:
        self._hover = False
        self._paint(self.palette.surface)

    def _on_click(self, _event: Any = None) -> None:
        self.invoke()

    def invoke(self) -> None:
        if self._command is not None:
            self._command()


class TrayPopup:
    """托盘面板（一次构建、每次 ``show`` 前刷新内容）。"""

    def __init__(
        self,
        master: tk.Misc,
        app: Any,
        palette: Palette,
        *,
        on_quit: Callable[[], Any] | None = None,
        on_quit_all: Callable[[], Any] | None = None,
    ) -> None:
        self.app = app
        self.palette = palette
        self.on_quit = on_quit
        self.on_quit_all = on_quit_all
        self._visible = False
        self._icons: dict[str, tk.PhotoImage] = {}
        self._autostart_row: _MenuRow | None = None

        top = tk.Toplevel(master)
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

        body = tk.Frame(frame, bg=palette.surface)
        body.pack(fill="both", expand=True, padx=14, pady=14)
        body.columnconfigure(0, weight=1)
        self._body = body

        # ---- 头部：图标 + 品牌 + 监听信息 + 状态徽标 ------------------------
        header = tk.Frame(body, bg=palette.surface)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)

        self._icon_label = tk.Label(header, bg=palette.surface)
        self._icon_label.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 10))

        tk.Label(
            header,
            text="AISentinel",
            bg=palette.surface,
            fg=palette.text,
            font=font(12, weight="bold"),
            anchor="w",
        ).grid(row=0, column=1, sticky="w")

        self._sub_var = tk.StringVar(value="")
        tk.Label(
            header,
            textvariable=self._sub_var,
            bg=palette.surface,
            fg=palette.muted,
            font=font(9),
            anchor="w",
        ).grid(row=1, column=1, sticky="w", pady=(1, 0))

        self._badge = Badge(header, "运行中", palette, color=palette.ok)
        self._badge.grid(row=0, column=2, rowspan=2, sticky="e", padx=(8, 0))

        # ---- 主操作按钮 -------------------------------------------------------
        actions = tk.Frame(body, bg=palette.surface)
        actions.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)

        self.toggle_btn = RoundButton(
            actions,
            "暂停 AI",
            self._on_toggle,
            palette=palette,
            variant="primary",
            size=10,
            weight="bold",
            stretch=True,
        )
        self.toggle_btn.grid(row=0, column=0, columnspan=2, sticky="ew")

        self.lock_btn = RoundButton(
            actions,
            "锁定 AI",
            self._on_lock,
            palette=palette,
            size=9,
            padx=12,
            pady=7,
            stretch=True,
        )
        self.lock_btn.grid(row=1, column=0, sticky="ew", pady=(8, 0), padx=(0, 4))

        self.unlock_btn = RoundButton(
            actions,
            "解锁 AI",
            self._on_unlock,
            palette=palette,
            size=9,
            padx=12,
            pady=7,
            stretch=True,
        )
        self.unlock_btn.grid(row=1, column=1, sticky="ew", pady=(8, 0), padx=(4, 0))

        tk.Frame(body, bg=palette.border, height=1).grid(
            row=2, column=0, sticky="ew", pady=10
        )

        # ---- 导航行 -----------------------------------------------------------
        rows = tk.Frame(body, bg=palette.surface)
        rows.grid(row=3, column=0, sticky="ew")
        rows.columnconfigure(0, weight=1)

        self.autostart_var = tk.BooleanVar(value=False)
        self._autostart_row = _MenuRow(
            rows, palette, "开机自启", self._on_autostart_row
        )
        self._autostart_row.grid(row=0, column=0, sticky="ew", pady=1)
        self._autostart_switch = ToggleSwitch(
            self._autostart_row,
            self.autostart_var,
            palette,
            command=self._on_autostart_switch,
            bg=palette.surface,
        )
        self._autostart_row.set_trailing(self._autostart_switch)

        self._settings_row = _MenuRow(rows, palette, "设置…", self._on_settings)
        self._settings_row.grid(row=1, column=0, sticky="ew", pady=1)

        self._logs_row = _MenuRow(rows, palette, "查看 AI 活动记录", self._on_logs)
        self._logs_row.grid(row=2, column=0, sticky="ew", pady=1)

        self._data_row = _MenuRow(rows, palette, "打开数据目录", self._on_data_dir)
        self._data_row.grid(row=3, column=0, sticky="ew", pady=1)

        tk.Frame(body, bg=palette.border, height=1).grid(
            row=4, column=0, sticky="ew", pady=10
        )

        self._quit_all_row = _MenuRow(
            body,
            palette,
            "彻底退出",
            self._on_quit_all,
            hint="关闭界面 + 停止后台",
            muted=True,
        )
        self._quit_all_row.grid(row=5, column=0, sticky="ew")

        self._quit_row = _MenuRow(
            body,
            palette,
            "退出托盘",
            self._on_quit,
            hint="仅关界面，后台继续",
            muted=True,
        )
        self._quit_row.grid(row=6, column=0, sticky="ew")

        top.bind("<Escape>", lambda _e: self.hide())
        top.bind("<FocusOut>", self._on_focus_out)
        self.refresh()

    # ---- 状态刷新 -------------------------------------------------------------
    def _icon_for(self, state: str) -> tk.PhotoImage:
        photo = self._icons.get(state)
        if photo is None:
            from .icons import icon_png

            data = base64.b64encode(icon_png(state, 40)).decode("ascii")
            photo = tk.PhotoImage(data=data)
            self._icons[state] = photo
        return photo

    def refresh(self) -> None:
        """按当前状态文件 / 监听 / 自启状态刷新面板内容。"""
        with contextlib.suppress(tk.TclError):
            state = read_state().state
            p = self.palette
            self._icon_label.configure(image=self._icon_for(state))
            self._badge.set(STATE_LABEL[state], state_color(p, state))
            if listener_alive():
                pid = running_pid()
                self._sub_var.set(
                    f"后台监听运行中 · PID {pid}" if pid else "后台监听运行中"
                )
            else:
                self._sub_var.set("后台监听未运行")

            if state == State.RUNNING:
                self.toggle_btn.configure(text="暂停 AI", state="normal")
                self.lock_btn.configure(state="normal")
                self.unlock_btn.configure(state="disabled")
            elif state == State.PAUSED:
                self.toggle_btn.configure(text="恢复 AI", state="normal")
                self.lock_btn.configure(state="normal")
                self.unlock_btn.configure(state="disabled")
            else:
                self.toggle_btn.configure(text="已锁定", state="disabled")
                self.lock_btn.configure(state="disabled")
                self.unlock_btn.configure(state="normal")
            self.autostart_var.set(bool(self.app.autostart_enabled()))

    # ---- 显示与隐藏 -----------------------------------------------------------
    def show(self, cursor_x: int = 0, cursor_y: int = 0) -> None:
        """在鼠标光标附近弹出面板（任务栏在底部时向上弹）。"""
        self.refresh()
        top = self.top
        with contextlib.suppress(tk.TclError):
            top.deiconify()
            top.update_idletasks()
            width = max(POPUP_WIDTH, int(top.winfo_reqwidth()))
            height = int(top.winfo_reqheight())
            left, top_edge, right, bottom_edge = work_area(top)
            margin = 8
            x = cursor_x - width + 24
            y = cursor_y - height - 12
            if y < top_edge + margin:
                y = cursor_y + 14
            x = max(left + margin, min(x, right - width - margin))
            y = max(top_edge + margin, min(y, bottom_edge - height - margin))
            top.geometry(f"{width}x{height}+{x}+{y}")
            apply_dwm(top, dark=self.palette.dark, rounded=True)
            top.lift()
            with contextlib.suppress(tk.TclError):
                top.focus_force()
            self._visible = True

    def hide(self) -> None:
        """收起面板（不关闭窗口，不停止任何保护）。"""
        self._visible = False
        with contextlib.suppress(tk.TclError):
            self.top.withdraw()

    def _on_focus_out(self, event: Any = None) -> None:
        if not self._visible or event is None:
            return
        if event.widget is not self.top:
            return
        if getattr(event, "detail", "") == "NotifyInferior":
            return
        self.hide()

    # ---- 动作 -----------------------------------------------------------------
    def _on_toggle(self) -> None:
        self.hide()
        self.app.toggle()

    def _on_lock(self) -> None:
        self.hide()
        self.app.lock()

    def _on_unlock(self) -> None:
        self.hide()
        self.app.unlock()

    def _on_autostart_row(self) -> None:
        self.autostart_var.set(not self.autostart_var.get())
        self._apply_autostart()

    def _on_autostart_switch(self, _value: bool) -> None:
        self._apply_autostart()

    def _apply_autostart(self) -> None:
        self.app.toggle_autostart()
        self.refresh()

    def _on_settings(self) -> None:
        self.hide()
        self.app.launch_settings()

    def _on_logs(self) -> None:
        self.hide()
        self.app.launch_settings(logs_only=True)

    def _on_data_dir(self) -> None:
        self.hide()
        self.app.open_data_dir()

    def _on_quit(self) -> None:
        self.hide()
        if self.on_quit is not None:
            self.on_quit()

    def _on_quit_all(self) -> None:
        self.hide()
        if self.on_quit_all is not None:
            self.on_quit_all()

    def close(self) -> None:
        """销毁面板窗口（托盘进程退出时调用）。"""
        self._visible = False
        with contextlib.suppress(tk.TclError):
            self.top.destroy()
