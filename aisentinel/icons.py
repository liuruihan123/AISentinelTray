"""托盘/窗口/通知图标：用 Pillow 现画，不依赖外部图片资源。

四种颜色对应四种语义：绿=运行中、黄=已暂停、红=已锁定、靛蓝=信息。
先按 4 倍尺寸绘制再 LANCZOS 缩回 64×64，边缘更平滑。
"""

from __future__ import annotations

from functools import lru_cache
from io import BytesIO
from typing import Any

STATE_COLORS: dict[str, tuple[int, int, int, int]] = {
    "running": (22, 163, 74, 255),
    "paused": (245, 158, 11, 255),
    "locked": (220, 38, 38, 255),
    "info": (99, 102, 241, 255),
}


def make_icon_image(state: str, size: int = 64) -> Any:
    """为指定状态生成 ``size×size`` RGBA 图标（Pillow Image）。"""
    from PIL import Image, ImageDraw

    color = STATE_COLORS.get(state, STATE_COLORS["running"])
    scale = 4
    canvas = 64 * scale
    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)

    def s(value: float) -> int:
        return int(round(value * scale))

    draw.ellipse((s(3), s(3), s(61), s(61)), fill=color, outline=white, width=s(3))

    if state == "paused":
        draw.rounded_rectangle((s(21), s(19), s(28), s(45)), radius=s(2), fill=white)
        draw.rounded_rectangle((s(36), s(19), s(43), s(45)), radius=s(2), fill=white)
    elif state == "locked":
        draw.arc(
            (s(22), s(13), s(42), s(37)), start=180, end=360, fill=white, width=s(5)
        )
        draw.line((s(22), s(25), s(22), s(33)), fill=white, width=s(5))
        draw.line((s(42), s(25), s(42), s(33)), fill=white, width=s(5))
        draw.rounded_rectangle((s(17), s(28), s(47), s(50)), radius=s(4), fill=white)
        draw.ellipse((s(29), s(33), s(35), s(39)), fill=color)
        draw.rectangle((s(31), s(37), s(33), s(44)), fill=color)
    elif state == "info":
        draw.ellipse((s(29), s(16), s(35), s(22)), fill=white)
        draw.rounded_rectangle((s(29), s(27), s(35), s(48)), radius=s(3), fill=white)
    else:  # running：播放三角
        draw.polygon([(s(25), s(19)), (s(47), s(32)), (s(25), s(45))], fill=white)

    return img.resize((size, size), Image.LANCZOS)


@lru_cache(maxsize=32)
def icon_png(state: str, size: int = 64) -> bytes:
    """生成供 Tk PhotoImage 使用的 PNG 字节。"""
    buf = BytesIO()
    make_icon_image(state, size).save(buf, format="PNG")
    return buf.getvalue()
