"""主题与配色测试（纯逻辑，不需要 tkinter）。"""

from __future__ import annotations

import pytest

from aisentinel import theme
from aisentinel.theme import DARK, LIGHT


def test_env_override_selects_palette(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AISENTINEL_THEME", "dark")
    assert theme.detect_dark_mode() is True
    chosen = theme.get_palette()
    assert chosen is DARK and chosen.dark is True

    monkeypatch.setenv("AISENTINEL_THEME", "light")
    chosen = theme.get_palette()
    assert chosen is LIGHT and chosen.dark is False

    # 非法的环境变量值不生效，显式参数优先
    monkeypatch.setenv("AISENTINEL_THEME", "neon")
    assert theme.theme_override() == ""
    assert theme.get_palette(dark=True) is DARK
    assert theme.get_palette(dark=False) is LIGHT


def test_palettes_define_all_fields() -> None:
    for palette in (DARK, LIGHT):
        for field in (
            "bg",
            "surface",
            "surface_alt",
            "border",
            "border_strong",
            "text",
            "muted",
            "faint",
            "accent",
            "hover",
            "ok",
            "warn",
            "danger",
        ):
            value = getattr(palette, field)
            assert value.startswith("#") and len(value) == 7, (field, value)
        assert palette.bg.lower() != palette.text.lower()
    assert DARK.dark is True and LIGHT.dark is False


def test_state_colors_map_to_semantic_tokens() -> None:
    for palette in (DARK, LIGHT):
        assert theme.state_color(palette, "running") == palette.ok
        assert theme.state_color(palette, "paused") == palette.warn
        assert theme.state_color(palette, "locked") == palette.danger
        assert theme.state_color(palette, "unknown") == palette.ok
        assert theme.state_soft(palette, "paused") == palette.warn_soft


def test_font_helpers_are_platform_specific() -> None:
    assert theme.ui_family("win32") == "Microsoft YaHei UI"
    assert theme.ui_family("darwin") == "PingFang SC"
    assert theme.mono_family("win32") == "Consolas"
    assert theme.font(11, weight="bold")[0] == theme.ui_family()
    assert theme.font(11, weight="bold")[1:] == (11, "bold")
    assert theme.font(9, mono=True)[0] == theme.mono_family()
