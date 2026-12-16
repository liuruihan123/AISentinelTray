"""图形界面测试（需要 tkinter；无 tkinter 的环境自动跳过）。

同一个 pytest 进程只创建一个 Tk 根窗口（与真实运行一致：界面进程只有一个 Tk），
每个用例使用独立的 Toplevel，避免反复初始化/销毁 Tcl 解释器。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")

from aisentinel import activity, ui  # noqa: E402
from aisentinel.config import load_config  # noqa: E402
from aisentinel.guard import check  # noqa: E402
from aisentinel.state import State, read_state  # noqa: E402


@pytest.fixture(scope="module")
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


def _events(home: Path) -> list[dict]:
    out: list[dict] = []
    for f in sorted((home / "logs").glob("events-*.jsonl")):
        out += [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines()]
    return out


def test_settings_window_save_and_status_buttons(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch, tk_root
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(ui.autostart, "status", lambda: (False, "未启用"))
    monkeypatch.setattr(
        ui.autostart, "install", lambda: calls.append("install") or "已注册"
    )
    monkeypatch.setattr(
        ui.autostart, "uninstall", lambda: calls.append("uninstall") or "已移除"
    )
    monkeypatch.setattr(ui, "listener_alive", lambda: False)

    top = tk.Toplevel(tk_root)
    top.withdraw()
    win = ui.SettingsWindow(top)
    try:
        assert "运行中" in win.status_var.get()
        assert "未运行" in win.listener_var.get()

        # 状态按钮
        win.on_toggle()
        assert read_state().state == State.PAUSED
        assert win.toggle_btn.cget("text") == "恢复 AI"
        win.on_toggle()
        assert read_state().state == State.RUNNING
        win.on_lock()
        assert read_state().state == State.LOCKED
        assert str(win.toggle_btn.cget("state")) == "disabled"
        win.on_unlock()
        assert read_state().state == State.RUNNING

        sources = [
            e.get("source")
            for e in _events(isolated_home)
            if e.get("event") == "paused"
        ]
        assert "ui" in sources

        # 保存合法设置
        win.hotkey_var.set("<ctrl>+<alt>+k")
        win.double_lock_var.set(False)
        win.window_var.set("0.5")
        win.record_var.set(False)
        win.rules_var.set(False)
        win.watch_agents_var.set(True)
        win.autostart_var.set(True)
        win.targets_text.delete("1.0", "end")
        win.targets_text.insert("1.0", "claude.exe\nai-agent\nclaude.exe\n")
        win.on_save()

        cfg = load_config()
        assert cfg["hotkey"] == "<ctrl>+<alt>+k"
        assert cfg["double_tap_lock"] is False
        assert cfg["double_tap_window"] == 0.5
        assert cfg["record_actions"] is False
        assert cfg["rules_enabled"] is False
        assert cfg["watch_agents"] is True
        assert cfg["target_processes"] == ["claude.exe", "ai-agent"]
        assert calls == ["install"]
        assert "已保存并应用" in win.msg_var.get()

        # 非法值不落盘
        win.window_var.set("abc")
        win.on_save()
        assert "失败" in win.msg_var.get()
        assert load_config()["double_tap_window"] == 0.5

        win.window_var.set("0.6")
        win.hotkey_var.set("not a combo !!!")
        win.on_save()
        assert "失败" in win.msg_var.get()
        assert load_config()["hotkey"] == "<ctrl>+<alt>+k"

        tk_root.update_idletasks()
    finally:
        win.close()


def test_settings_window_protected_paths_editor(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch, tk_root
) -> None:
    from aisentinel import rules as rules_mod

    monkeypatch.setattr(ui.autostart, "status", lambda: (False, "未启用"))
    monkeypatch.setattr(ui.autostart, "install", lambda: "已注册")
    monkeypatch.setattr(ui.autostart, "uninstall", lambda: "已移除")
    monkeypatch.setattr(ui, "listener_alive", lambda: False)

    top = tk.Toplevel(tk_root)
    top.withdraw()
    win = ui.SettingsWindow(top)
    try:
        assert "何时暂停 AI" in win.how_var.get()
        assert "<ctrl>+<shift>+p" in win.how_var.get()
        assert len(win._path_rows) == len(rules_mod.DEFAULT_PROTECTED_PATHS)

        # 全部移除 → 显示空状态提示
        for row in list(win._path_rows):
            row.remove_btn.invoke()
        tk_root.update_idletasks()
        assert win._path_rows == []
        assert win._paths_empty.winfo_manager() == "pack"

        # 恢复默认列表
        win.restore_default_paths()
        assert len(win._path_rows) == len(rules_mod.DEFAULT_PROTECTED_PATHS)
        assert win._paths_empty.winfo_manager() == ""

        # 添加自定义路径并循环切换范围 / 处理方式
        row = win.add_path_row()
        assert win._paths_empty.winfo_manager() == ""
        row.path_var.set(r" D:\Tax2025 ")
        assert row.ops_btn.cget("text") == "范围：全部操作"
        row.ops_btn.invoke()
        assert row.ops == "delete" and row.ops_btn.cget("text") == "范围：删除"
        for _ in range(3):
            row.ops_btn.invoke()
        assert row.ops == "all"
        assert row.effect_btn.cget("text") == "处理：暂停 AI"
        row.effect_btn.invoke()
        assert row.effect == "block" and row.effect_btn.cget("text") == "处理：拦截"
        assert row.get() == {
            "path": r"D:\Tax2025",
            "ops": "all",
            "effect": "block",
        }

        # 空白行保存时忽略；合法路径落盘并立即生效
        blank = win.add_path_row()
        assert blank.get() is None
        win.on_save()
        assert "已保存并应用" in win.msg_var.get()
        saved = rules_mod.load_protected_paths()
        triples = [f"{p.path}|{p.ops}|{p.effect}" for p in saved]
        assert r"D:\Tax2025|all|block" in triples
        assert all(p.path.strip() for p in saved)
        assert (
            rules_mod.evaluate("file.write", r"写入 D:\Tax2025\a.xlsx").effect
            == "block"
        )

        # 保存后“何时暂停”说明随热键同步
        win.hotkey_var.set("<ctrl>+<alt>+k")
        win.on_save()
        assert "<ctrl>+<alt>+k" in win.how_var.get()
    finally:
        win.close()


def test_settings_window_policy_editor_and_tabs(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch, tk_root
) -> None:
    from aisentinel import policy as policy_mod
    from aisentinel import rules as rules_mod

    monkeypatch.setattr(ui.autostart, "status", lambda: (False, "未启用"))
    monkeypatch.setattr(ui.autostart, "install", lambda: "已注册")
    monkeypatch.setattr(ui.autostart, "uninstall", lambda: "已移除")
    monkeypatch.setattr(ui, "listener_alive", lambda: False)

    top = tk.Toplevel(tk_root)
    top.withdraw()
    win = ui.SettingsWindow(top)
    try:
        # 初始在“基础”页；权限默认全允许，保护项按内置默认
        assert win.current_tab == "basic"
        assert set(win.capability_rows) == {cap.id for cap in policy_mod.CAPABILITIES}
        assert set(win.preset_rows) == {p.id for p in policy_mod.PRESETS}
        assert all(row.effect == "allow" for row in win.capability_rows.values())
        assert win.capability_rows["shell"].btn.cget("text") == "允许"
        assert win.preset_rows["credentials"].effect == "block"
        assert win.preset_rows["wallet"].effect == "lock"
        assert win.preset_rows["personal_docs"].effect == "warn"

        # 切换页签只显示该页卡片
        win.tab_buttons["policy"].invoke()
        assert win.current_tab == "policy"
        assert win.tab_buttons["policy"].cget("variant") == "primary"
        assert win.tab_buttons["basic"].cget("variant") == "ghost"
        tk_root.update_idletasks()
        managers = {
            tab: [card.winfo_manager() for t, card in win._cards if t == tab]
            for tab in ("basic", "policy", "files", "system")
        }
        assert managers["policy"] == ["grid", "grid"]
        assert managers["basic"] == [""] and managers["files"] == [""]
        assert managers["system"] == ["", ""]
        win._show_tab("files")
        assert win.current_tab == "files"
        win._show_tab("policy")
        win._show_tab("no-such-tab")
        assert win.current_tab == "policy"

        # 处理方式循环：允许 → 仅警告 → 询问用户 → 拦截 → 暂停 AI → 锁定 AI → 允许
        row = win.capability_rows["shell"]
        expected = [
            ("warn", "仅警告"),
            ("ask", "询问用户"),
            ("block", "拦截"),
            ("pause", "暂停 AI"),
            ("lock", "锁定 AI"),
            ("allow", "允许"),
        ]
        for effect, label in expected:
            row.btn.invoke()
            assert row.effect == effect and row.btn.cget("text") == label
        for _ in range(4):
            row.btn.invoke()
        assert row.effect == "pause"

        # 保护项：个人文档 仅警告→询问用户→拦截；钱包 锁定→允许
        doc = win.preset_rows["personal_docs"]
        doc.btn.invoke()
        assert doc.effect == "ask" and doc.btn.cget("text") == "询问用户"
        doc.btn.invoke()
        assert doc.effect == "block" and doc.btn.cget("text") == "拦截"
        wallet = win.preset_rows["wallet"]
        wallet.btn.invoke()  # 锁定 AI → 允许
        assert wallet.effect == "allow" and wallet.btn.cget("text") == "允许"

        win.on_save()
        assert "已保存并应用" in win.msg_var.get()
        saved = policy_mod.load_policy()
        assert saved.capabilities["shell"] == "pause"
        assert saved.presets["personal_docs"] == "block"
        assert saved.presets["wallet"] == "allow"
        assert rules_mod.evaluate("shell.exec", "git status").effect == "pause"
        doc_dec = rules_mod.evaluate(
            "file.write", "写入 C:/Users/Alice/Documents/a.txt"
        )
        assert doc_dec.effect == "block"
        assert (
            rules_mod.evaluate("file.read", "读取 D:/Exodus/wallet.dat").effect
            == "allow"
        )

        # 恢复默认只改界面、不落盘，保存后生效
        win.restore_default_capabilities()
        win.restore_default_presets()
        assert all(r.effect == "allow" for r in win.capability_rows.values())
        assert win.preset_rows["wallet"].effect == "lock"
        assert policy_mod.load_policy().capabilities["shell"] == "pause"
        win.on_save()
        assert policy_mod.load_policy().capabilities["shell"] == "allow"
        assert rules_mod.evaluate("shell.exec", "git status").effect == "allow"

        # 非法处理后缀保存失败且不覆盖已保存策略
        win.capability_rows["shell"].effect = "bogus"
        win.on_save()
        assert "失败" in win.msg_var.get()
        assert policy_mod.load_policy().capabilities["shell"] == "allow"
    finally:
        win.close()


def test_log_window_shows_readable_activity(isolated_home: Path, tk_root) -> None:
    activity._last_emit.clear()
    check("mouse.click", detail="点击 (120, 340)")
    top = tk.Toplevel(tk_root)
    top.withdraw()
    window = ui.LogWindow(top, standalone=True)
    try:
        window.refresh()
        content = window.text.get("1.0", "end")
        assert "AI 活动记录" in content
        assert "鼠标点击" in content
        assert "点击 (120, 340)" in content
        assert "系统事件" in content

        # 新动作后刷新能看到更新
        check("file.write", detail="写入 ~/notes.md")
        window.refresh()
        content = window.text.get("1.0", "end")
        assert "写入文件" in content and "~/notes.md" in content

        # 富文本着色标签与首行标题
        tags = set(window.text.tag_names())
        assert {"heading", "ts", "ok", "warn", "danger"} <= tags
        assert "heading" in window.text.tag_names("1.0")
    finally:
        window.close()


# ---------------------------------------------------------------------------
# 自绘控件
# ---------------------------------------------------------------------------
def test_round_button_toggle_and_badge(tk_root) -> None:
    from aisentinel import theme, widgets

    p = theme.get_palette(dark=True)
    frame = tk.Toplevel(tk_root)
    frame.withdraw()
    try:
        calls: list[str] = []
        btn = widgets.RoundButton(
            frame, "暂停 AI", lambda: calls.append("go"), palette=p, variant="primary"
        )
        assert btn.cget("text") == "暂停 AI"
        assert btn.cget("state") == "normal"
        btn.invoke()
        assert calls == ["go"]

        btn.configure(state="disabled")
        assert btn.cget("state") == "disabled"
        btn.invoke()
        assert calls == ["go"]
        btn.configure(text="恢复 AI", state="normal")
        assert btn.cget("text") == "恢复 AI"
        btn.invoke()
        assert calls == ["go", "go"]

        var = tk.BooleanVar(value=False)
        seen: list[bool] = []
        switch = widgets.ToggleSwitch(
            frame, var, p, command=lambda value: seen.append(value)
        )
        switch.toggle()
        assert var.get() is True and seen == [True]
        switch.toggle()
        assert var.get() is False and seen == [True, False]
        var.set(True)  # 外部改变变量时只重绘，不触发 command
        assert seen == [True, False]

        badge = widgets.Badge(frame, "运行中", p, color=p.ok)
        badge.set("已锁定", p.danger)
        assert badge._text == "已锁定"

        scroll = widgets.ThinScrollbar(frame, p, lambda *a: None)
        scroll.set(0.0, 0.5)
        scroll.set(0.0, 1.0)

        card = widgets.Card(frame, p, title="标题", subtitle="说明")
        card.pack(fill="x")
        frame.update_idletasks()
    finally:
        frame.destroy()


def test_log_window_rich_tags(isolated_home: Path, tk_root) -> None:
    activity._last_emit.clear()
    check("file.delete", detail="删除 /tmp/x")
    top = tk.Toplevel(tk_root)
    top.withdraw()
    window = ui.LogWindow(top, standalone=True)
    try:
        assert "heading" in window.text.tag_names("1.0")
        content = window.text.get("1.0", "end")
        assert "删除文件" in content and "/tmp/x" in content
    finally:
        window.close()


# ---------------------------------------------------------------------------
# 托盘自绘面板
# ---------------------------------------------------------------------------
def test_tray_popup_refresh_and_actions(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch, tk_root
) -> None:
    from aisentinel import popup, theme, tray

    status = {"enabled": False}
    lifecycle: list[str] = []

    def fake_status():
        return status["enabled"], "启用" if status["enabled"] else "未启用"

    def fake_install():
        status["enabled"] = True
        lifecycle.append("install")
        return "已注册自启"

    def fake_uninstall():
        status["enabled"] = False
        lifecycle.append("uninstall")
        return "已移除自启"

    monkeypatch.setattr(tray.autostart, "status", fake_status)
    monkeypatch.setattr(tray.autostart, "install", fake_install)
    monkeypatch.setattr(tray.autostart, "uninstall", fake_uninstall)
    monkeypatch.setattr(popup, "listener_alive", lambda: True)
    monkeypatch.setattr(popup, "running_pid", lambda: 4321)

    app = tray.TrayApp(notify_fn=lambda *a, **k: True)
    opened: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        app, "launch_settings", lambda **kw: opened.append(("settings", kw)) or True
    )
    monkeypatch.setattr(
        app, "open_data_dir", lambda: opened.append(("data", {})) or True
    )
    quit_calls: list[bool] = []
    panel = popup.TrayPopup(
        tk_root,
        app,
        theme.get_palette(dark=True),
        on_quit=lambda: quit_calls.append(True),
    )
    try:
        panel.refresh()
        assert panel.toggle_btn.cget("text") == "暂停 AI"
        assert "运行中" in panel._sub_var.get() and "4321" in panel._sub_var.get()
        assert panel._badge._text == "运行中"

        panel.toggle_btn.invoke()
        assert read_state().state == State.PAUSED
        assert panel._visible is False
        panel.refresh()
        assert panel.toggle_btn.cget("text") == "恢复 AI"

        panel.lock_btn.invoke()
        assert read_state().state == State.LOCKED
        panel.refresh()
        assert panel.toggle_btn.cget("text") == "已锁定"
        assert str(panel.toggle_btn.cget("state")) == "disabled"
        assert panel._badge._text == "已锁定"

        panel.unlock_btn.invoke()
        assert read_state().state == State.RUNNING
        panel.refresh()
        assert panel.toggle_btn.cget("text") == "暂停 AI"

        panel._autostart_row.invoke()
        assert lifecycle == ["install"] and panel.autostart_var.get() is True
        panel._autostart_row.invoke()
        assert lifecycle == ["install", "uninstall"]

        panel._settings_row.invoke()
        panel._logs_row.invoke()
        panel._data_row.invoke()
        panel._quit_row.invoke()
        assert opened == [
            ("settings", {}),
            ("settings", {"logs_only": True}),
            ("data", {}),
        ]
        assert quit_calls == [True]
    finally:
        panel.close()


# ---------------------------------------------------------------------------
# 自绘通知卡片
# ---------------------------------------------------------------------------
def test_toast_card_stack_and_brand(isolated_home: Path, tk_root) -> None:
    from aisentinel import theme, toast

    p = theme.get_palette(dark=True)
    first = toast.show_toast(
        tk_root, title="AISentinel：AI 已暂停", body="按热键恢复", palette=p
    )
    try:
        second = toast.show_toast(
            tk_root, title="AISentinel：已解锁", body="AI 恢复运行", palette=p
        )
        try:
            assert first._title.cget("text") == "AI 已暂停"
            assert second._title.cget("text") == "已解锁"
            assert first.kind == "paused" and second.kind == "running"
            assert toast._ACTIVE[id(tk_root)] == [first, second]
            assert first.height >= 72 and second.height >= 72
            # 叠放：后出现的在最下面，前一条被顶到上方
            tk_root.update_idletasks()
            assert first.top.winfo_y() < second.top.winfo_y()

            first.close()
            assert toast._ACTIVE[id(tk_root)] == [second]
        finally:
            second.close()
    finally:
        first.close()
    assert id(tk_root) not in toast._ACTIVE
