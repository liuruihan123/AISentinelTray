"""自绘小部件：让 tkinter 界面拥有统一的圆角卡片、按钮、开关与细滚动条。

全部基于 ``tk.Canvas`` + 主题调色板手绘，不依赖 ttk 平台默认样式
（ttk 在 Windows 上固定是 Win7 风格灰控件，无法做出统一现代观感）。

兼容约定：``RoundButton`` 支持 ``cget("text") / cget("state")`` 与
``configure(text=..., state=...)``，便于和普通控件一样使用和测试。
"""

from __future__ import annotations

import contextlib
import math
import tkinter as tk
from tkinter import font as tkfont
from typing import Any, Callable

from .theme import Palette, font


# ---------------------------------------------------------------------------
# 圆角矩形绘制
# ---------------------------------------------------------------------------
def round_rect_points(
    x1: float, y1: float, x2: float, y2: float, radius: float, steps: int = 6
) -> list[tuple[float, float]]:
    """返回圆角矩形的顶点序列（顺时针，四段圆弧采样）。"""
    radius = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    if radius <= 0.5:
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    corners = (
        (x2 - radius, y1 + radius, -90, 0),
        (x2 - radius, y2 - radius, 0, 90),
        (x1 + radius, y2 - radius, 90, 180),
        (x1 + radius, y1 + radius, 180, 270),
    )
    points: list[tuple[float, float]] = []
    for cx, cy, a0, a1 in corners:
        for i in range(steps + 1):
            angle = math.radians(a0 + (a1 - a0) * i / steps)
            points.append(
                (cx + radius * math.cos(angle), cy + radius * math.sin(angle))
            )
    return points


def _flat(points: list[tuple[float, float]]) -> list[float]:
    return [value for point in points for value in point]


def draw_round_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    **options: Any,
) -> int:
    """在画布上画一个圆角矩形（返回 item id）。"""
    return canvas.create_polygon(
        _flat(round_rect_points(x1, y1, x2, y2, radius)), **options
    )


# ---------------------------------------------------------------------------
# 卡片容器
# ---------------------------------------------------------------------------
class Card(tk.Canvas):
    """圆角卡片：自动随内容调整高度、随父容器调整宽度。

    内容放在 ``card.content``（有标题时位于标题下方），背景色为
    ``palette.surface``，四周留白由 ``padx`` / ``pady`` 控制。
    """

    def __init__(
        self,
        master: tk.Misc,
        palette: Palette,
        *,
        title: str | None = None,
        subtitle: str | None = None,
        radius: int = 14,
        padx: int = 20,
        pady: int = 16,
        bg: str | None = None,
        expand: bool = False,
    ) -> None:
        self.palette = palette
        self._canvas_bg = bg or palette.bg
        self._expand = expand
        super().__init__(
            master,
            bg=self._canvas_bg,
            highlightthickness=0,
            bd=0,
            width=560,
            height=160 if expand else 12,
        )
        self._padx = padx
        self._pady = pady
        self._radius = radius
        self._height_needed = 0
        self._shape: int | None = None

        self.body = tk.Frame(self, bg=palette.surface)
        self._window = self.create_window(padx, pady, window=self.body, anchor="nw")

        if title:
            heading = tk.Frame(self.body, bg=palette.surface)
            heading.pack(fill="x", pady=(0, 10))
            tk.Label(
                heading,
                text=title,
                bg=palette.surface,
                fg=palette.text,
                font=font(11, weight="bold"),
                anchor="w",
            ).pack(fill="x")
            if subtitle:
                tk.Label(
                    heading,
                    text=subtitle,
                    bg=palette.surface,
                    fg=palette.muted,
                    font=font(9),
                    anchor="w",
                    justify="left",
                ).pack(fill="x", pady=(3, 0))
            content = tk.Frame(self.body, bg=palette.surface)
            content.pack(fill="both", expand=True)
        else:
            content = self.body
        self.content = content

        self.bind("<Configure>", self._on_canvas_configure)
        self.body.bind("<Configure>", self._on_body_configure)
        self.after_idle(self._sync_height)

    # -- 布局同步 -----------------------------------------------------------
    def _sync_height(self) -> None:
        if self._expand:
            return
        with contextlib.suppress(tk.TclError):
            need = self.body.winfo_reqheight() + 2 * self._pady
            current = int(float(str(self.cget("height"))))
            if need > 2 * self._pady and current != need:
                self._height_needed = need
                tk.Canvas.configure(self, height=need)
                self._redraw(max(self.winfo_width(), 10), need)

    def _on_body_configure(self, _event: Any = None) -> None:
        self._sync_height()

    def _on_canvas_configure(self, event: Any) -> None:
        width = max(1, int(event.width) - 2 * self._padx)
        if self._expand:
            height = max(1, int(event.height) - 2 * self._pady)
            self.itemconfigure(self._window, width=width, height=height)
            self._redraw(int(event.width), int(event.height))
            return
        self.itemconfigure(self._window, width=width)
        need = self.body.winfo_reqheight() + 2 * self._pady
        self._height_needed = need
        current = int(float(str(self.cget("height"))))
        if need > 2 * self._pady and current != need:
            tk.Canvas.configure(self, height=need)
            self._redraw(int(event.width), need)
            return
        self._redraw(int(event.width), max(int(event.height), need))

    def _redraw(self, width: int, height: int) -> None:
        if width < 4 or height < 4:
            return
        flat = _flat(round_rect_points(1, 1, width - 1, height - 1, self._radius))
        if self._shape is None:
            self._shape = self.create_polygon(
                flat,
                fill=self.palette.surface,
                outline=self.palette.border,
                width=1,
            )
        else:
            self.coords(self._shape, *flat)
        self.tag_lower(self._shape)


# ---------------------------------------------------------------------------
# 圆角按钮
# ---------------------------------------------------------------------------
class RoundButton(tk.Canvas):
    """圆角按钮，支持 primary / secondary / ghost 三种外观与悬停/按压/禁用状态。

    ``tone=(填充色, 描边色, 文字色)`` 可覆盖语义配色（用于权限/保护项的
    警告、拦截、暂停、锁定等状态胶囊），悬停时描边加粗、按压时反色。
    """

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        command: Callable[[], Any] | None = None,
        *,
        palette: Palette,
        variant: str = "secondary",
        size: int = 10,
        padx: int = 18,
        pady: int = 9,
        weight: str = "normal",
        radius: int = 8,
        min_width: int = 0,
        stretch: bool = False,
        bg: str | None = None,
        tone: tuple[str, str, str] | None = None,
    ) -> None:
        self.palette = palette
        self.variant = variant
        self._command = command
        self._text = str(text)
        self._state = "normal"
        self._hover = False
        self._pressed = False
        self._tone = tone
        self._padx = padx
        self._pady = pady
        self._radius = radius
        self._stretch = stretch
        self._min_width = min_width
        self._parent_bg = bg or palette.surface
        self._font = font(size, weight=weight)
        self._font_obj = tkfont.Font(font=self._font)
        self._line_h = int(self._font_obj.metrics("linespace"))
        self._natural_w = self._measure_width()
        self._natural_h = self._line_h + 2 * self._pady
        self._draw_w = self._natural_w
        self._draw_h = self._natural_h

        super().__init__(
            master,
            width=10 if stretch else self._natural_w,
            height=self._natural_h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=1,
        )
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Configure>", self._on_configure)
        self.bind("<Return>", lambda _e: self.invoke())
        self.bind("<space>", lambda _e: self.invoke())
        self._redraw()

    # -- 度量 ---------------------------------------------------------------
    def _measure_width(self) -> int:
        return max(
            self._min_width,
            int(self._font_obj.measure(self._text or " ")) + 2 * self._padx,
        )

    def _recompute(self) -> None:
        self._natural_w = self._measure_width()
        self._natural_h = self._line_h + 2 * self._pady
        if self._stretch:
            self._draw_h = self._natural_h
            if self._draw_w < self._natural_w:
                self._draw_w = self._natural_w
        else:
            self._draw_w = self._natural_w
            self._draw_h = self._natural_h
            tk.Canvas.configure(self, width=self._draw_w, height=self._draw_h)

    # -- 交互 ---------------------------------------------------------------
    def invoke(self) -> None:
        """以编程方式点击（禁用时无效）。"""
        if self._state == "disabled" or self._command is None:
            return
        self._command()

    def _on_enter(self, _event: Any) -> None:
        if self._state != "disabled":
            self._hover = True
            self._redraw()

    def _on_leave(self, _event: Any) -> None:
        if self._hover:
            self._hover = False
            self._pressed = False
            self._redraw()

    def _on_press(self, _event: Any) -> None:
        if self._state == "disabled":
            return
        self._pressed = True
        self._redraw()

    def _on_release(self, event: Any) -> None:
        if self._state == "disabled":
            return
        was_pressed = self._pressed
        self._pressed = False
        self._redraw()
        inside = (
            0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        )
        if was_pressed and inside:
            self.invoke()

    def _on_configure(self, event: Any) -> None:
        if self._stretch and int(event.width) != self._draw_w:
            self._draw_w = max(int(event.width), self._natural_w)
            self._redraw()

    # -- 绘制 ---------------------------------------------------------------
    def _colors(self) -> tuple[str, str, str]:
        """返回 (填充色, 描边色, 文字色)。"""
        p = self.palette
        disabled = self._state == "disabled"
        hover = self._hover and not disabled
        pressed = self._pressed and not disabled
        if disabled:
            if self.variant == "ghost":
                return self._parent_bg, self._parent_bg, p.faint
            if self.variant == "primary":
                return p.surface_alt, p.border, p.faint
            return p.surface_alt, p.border, p.faint
        if self._tone is not None:
            fill, outline, fg = self._tone
            if pressed:
                return outline, outline, p.on_accent
            return fill, outline, fg
        if self.variant == "primary":
            fill = (
                p.accent_pressed if pressed else (p.accent_hover if hover else p.accent)
            )
            return fill, fill, p.on_accent
        if self.variant == "ghost":
            fill = p.hover if (hover or pressed) else self._parent_bg
            return fill, fill, p.text
        fill = p.border if pressed else (p.hover if hover else p.surface)
        outline = p.faint if (hover or pressed) else p.border_strong
        return fill, outline, p.text

    def _redraw(self) -> None:
        self.delete("all")
        w, h = self._draw_w, self._draw_h
        if w < 4 or h < 4:
            return
        fill, outline, fg = self._colors()
        radius = min(self._radius, (h - 2) / 2)
        bold = self._tone is not None and self._hover and self._state != "disabled"
        draw_round_rect(
            self,
            1,
            1,
            w - 1,
            h - 1,
            radius,
            fill=fill,
            outline=outline,
            width=2 if bold else 1,
        )
        self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=self._font)

    # -- 兼容普通控件的 cget / configure -------------------------------------
    def cget(self, key: str) -> Any:
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        if key == "variant":
            return self.variant
        if key == "tone":
            return self._tone
        return super().cget(key)

    __getitem__ = cget

    def configure(self, cnf: Any = None, **kw: Any) -> Any:
        if cnf is not None and not isinstance(cnf, dict):
            return super().configure(cnf)
        options: dict[str, Any] = dict(cnf or {})
        options.update(kw)
        if not options:
            return super().configure()
        relayout = False
        redraw = False
        if "text" in options:
            self._text = str(options.pop("text"))
            relayout = True
            redraw = True
        if "state" in options:
            self._state = str(options.pop("state"))
            tk.Canvas.configure(
                self, cursor="arrow" if self._state == "disabled" else "hand2"
            )
            redraw = True
        if "variant" in options:
            self.variant = str(options.pop("variant"))
            redraw = True
        if "tone" in options:
            self._tone = options.pop("tone")
            redraw = True
        if "command" in options:
            self._command = options.pop("command")
        if options:
            tk.Canvas.configure(self, **options)
        if relayout:
            self._recompute()
        if redraw or relayout:
            self._redraw()
        return None

    config = configure


# ---------------------------------------------------------------------------
# 开关
# ---------------------------------------------------------------------------
class ToggleSwitch(tk.Canvas):
    """iOS/Windows 风格拨动开关，绑定 ``tk.BooleanVar``。"""

    WIDTH = 44
    HEIGHT = 24

    def __init__(
        self,
        master: tk.Misc,
        variable: tk.BooleanVar,
        palette: Palette,
        *,
        command: Callable[[bool], Any] | None = None,
        bg: str | None = None,
    ) -> None:
        self.palette = palette
        self._var = variable
        self._command = command
        self._bg = bg or palette.surface
        super().__init__(
            master,
            width=self.WIDTH,
            height=self.HEIGHT,
            bg=self._bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=1,
        )
        self._trace = variable.trace_add("write", self._on_var_change)
        self.bind("<ButtonRelease-1>", self._on_click)
        self.bind("<Return>", self._on_click)
        self.bind("<space>", self._on_click)
        self._redraw()

    def _on_var_change(self, *_args: Any) -> None:
        self._redraw()

    def _on_click(self, _event: Any = None) -> None:
        self.toggle()

    def toggle(self) -> None:
        """翻转开关并通知回调。"""
        value = not bool(self._var.get())
        self._var.set(value)
        if self._command is not None:
            self._command(value)

    def _redraw(self) -> None:
        with contextlib.suppress(tk.TclError):
            self.delete("all")
            p = self.palette
            on = bool(self._var.get())
            track = p.accent if on else p.border_strong
            draw_round_rect(
                self,
                1,
                2,
                self.WIDTH - 1,
                self.HEIGHT - 2,
                (self.HEIGHT - 4) / 2,
                fill=track,
                outline=track,
            )
            cx = self.WIDTH - 13 if on else 13
            cy = self.HEIGHT / 2
            self.create_oval(
                cx - 8,
                cy - 8,
                cx + 8,
                cy + 8,
                fill=p.knob,
                outline="#000000" if not p.dark else "#0F1115",
                width=1,
            )

    def destroy(self) -> None:
        with contextlib.suppress(Exception):
            self._var.trace_remove("write", self._trace)
        super().destroy()


# ---------------------------------------------------------------------------
# 徽标（状态胶囊）
# ---------------------------------------------------------------------------
class Badge(tk.Canvas):
    """实心胶囊徽标：状态文字（运行中 / 已暂停 / 已锁定）。"""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        palette: Palette,
        *,
        color: str | None = None,
        bg: str | None = None,
        size: int = 9,
        height: int = 24,
        padx: int = 11,
    ) -> None:
        self.palette = palette
        self._text = str(text)
        self._color = color or palette.accent
        self._parent_bg = bg or palette.surface
        self._font = font(size, weight="bold")
        self._font_obj = tkfont.Font(font=self._font)
        self._height = height
        self._padx = padx
        self._width = self._width_for(self._text)
        super().__init__(
            master,
            width=self._width,
            height=height,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
        )
        self._redraw()

    def _width_for(self, text: str) -> int:
        return int(self._font_obj.measure(text or " ")) + 2 * self._padx

    def set(self, text: str, color: str | None = None) -> None:
        """更新文字/颜色（用于状态刷新）。"""
        self._text = str(text)
        if color is not None:
            self._color = color
        self._width = self._width_for(self._text)
        tk.Canvas.configure(self, width=self._width)
        self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        w, h = self._width, self._height
        draw_round_rect(self, 0, 0, w, h, h / 2, fill=self._color, outline=self._color)
        self.create_text(w / 2, h / 2, text=self._text, fill="#FFFFFF", font=self._font)


# ---------------------------------------------------------------------------
# 细滚动条
# ---------------------------------------------------------------------------
class ThinScrollbar(tk.Canvas):
    """现代细滚动条：内容完全可见时自动隐藏，可点击轨道翻页、拖动滑块。"""

    def __init__(
        self,
        master: tk.Misc,
        palette: Palette,
        command: Callable[..., Any],
        *,
        width: int = 12,
        bg: str | None = None,
    ) -> None:
        self.palette = palette
        self._command = command
        self._lo = 0.0
        self._hi = 1.0
        self._hover = False
        self._drag_offset: float | None = None
        super().__init__(
            master,
            width=width,
            bg=bg or palette.bg,
            highlightthickness=0,
            bd=0,
        )
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)

    # -- 外部接口（与 ttk.Scrollbar 一致）------------------------------------
    def set(self, first: Any, last: Any) -> None:
        with contextlib.suppress(TypeError, ValueError):
            self._lo, self._hi = float(first), float(last)
            self._redraw()

    # -- 交互 ---------------------------------------------------------------
    def _on_enter(self, _e: Any) -> None:
        self._hover = True
        self._redraw()

    def _on_leave(self, _e: Any) -> None:
        self._hover = False
        self._redraw()

    def _thumb_span(self) -> tuple[float, float]:
        height = max(self.winfo_height(), 1)
        pad = 4.0
        usable = max(height - 2 * pad, 1.0)
        span = max(self._hi - self._lo, 0.0001)
        top = pad + usable * self._lo
        length = max(usable * span, 28.0)
        if top + length > height - pad:
            top = max(pad, height - pad - length)
        return top, top + length

    def _on_press(self, event: Any) -> None:
        if self._hi - self._lo >= 0.999:
            return
        top, bottom = self._thumb_span()
        if top <= event.y <= bottom:
            self._drag_offset = event.y - top
        else:
            self._command("scroll", 1 if event.y > bottom else -1, "pages")

    def _on_drag(self, event: Any) -> None:
        if self._drag_offset is None:
            return
        height = max(self.winfo_height(), 1)
        usable = max(height - 8.0 - 28.0, 1.0)
        top = event.y - self._drag_offset
        first = (top - 4.0) / usable
        first = max(0.0, min(first, max(1.0 - (self._hi - self._lo), 0.0)))
        self._command("moveto", first)

    def _on_release(self, _event: Any) -> None:
        self._drag_offset = None

    def _redraw(self) -> None:
        with contextlib.suppress(tk.TclError):
            self.delete("all")
            height = self.winfo_height()
            if height <= 1 or self._hi - self._lo >= 0.999:
                return
            top, bottom = self._thumb_span()
            color = self.palette.muted if self._hover else self.palette.border_strong
            draw_round_rect(
                self,
                3,
                top,
                max(4, self.winfo_width() - 3),
                bottom,
                max(1.5, (self.winfo_width() - 6) / 2),
                fill=color,
                outline=color,
            )


# ---------------------------------------------------------------------------
# 输入框
# ---------------------------------------------------------------------------
def make_entry(
    master: tk.Misc,
    palette: Palette,
    variable: tk.Variable,
    *,
    width: int | None = None,
    size: int = 10,
    bg: str | None = None,
    mono: bool = False,
) -> tk.Entry:
    """主题化单行输入框（聚焦时边框变强调色）。"""
    options: dict[str, Any] = {
        "textvariable": variable,
        "bg": bg or palette.surface_alt,
        "fg": palette.text,
        "insertbackground": palette.text,
        "relief": "flat",
        "bd": 0,
        "highlightthickness": 1,
        "highlightbackground": palette.border,
        "highlightcolor": palette.accent,
        "font": font(size, mono=mono),
        "selectbackground": palette.accent,
        "selectforeground": palette.on_accent,
    }
    if width is not None:
        options["width"] = width
    return tk.Entry(master, **options)


def make_text(
    master: tk.Misc,
    palette: Palette,
    *,
    size: int = 10,
    mono: bool = True,
    bg: str | None = None,
    wrap: str = "word",
) -> tk.Text:
    """主题化多行文本框。"""
    return tk.Text(
        master,
        wrap=wrap,
        bg=bg or palette.surface_alt,
        fg=palette.text,
        insertbackground=palette.text,
        relief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=palette.border,
        highlightcolor=palette.accent,
        font=font(size, mono=mono),
        selectbackground=palette.accent,
        selectforeground=palette.on_accent,
        padx=10,
        pady=8,
    )
