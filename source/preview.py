# -*- coding: utf-8 -*-
"""离线界面预览：不访问硬件，渲染各状态截图后退出（开发/验收用）。"""
from __future__ import annotations

import os

from PySide6.QtCore import QTimer


def run_preview(app, outdir: str) -> int:
    os.makedirs(outdir, exist_ok=True)
    from window import MainWindow

    win = MainWindow(preview=True)
    win.move(80, 60)
    win.show()

    steps: list[tuple] = []

    def add(fn, delay_ms: int) -> None:
        steps.append((fn, delay_ms))

    def snap(name: str):
        def _snap() -> None:
            app.processEvents()
            path = os.path.join(outdir, name)
            win.grab().save(path)
            print("saved", path)

        return _snap

    add(lambda: win.preview_apply("balanced", 58, 46, 2460, 2280), 60)
    add(snap("01_balanced.png"), 520)

    add(lambda: win.preview_apply("gmode", 81, 69, 5130, 4980), 60)
    add(snap("02_gmode.png"), 560)

    add(lambda: win.preview_apply("custom", 74, 66, 3920, 3680), 60)
    add(lambda: win.preview_set_fans(72, 58), 60)
    add(snap("03_custom.png"), 560)

    add(lambda: win.preview_apply("balanced", 96, 88, 5310, 5120), 60)
    add(snap("04_hot.png"), 560)

    # 显卡直连：混合（NVIDIA DDS 热切换可用）
    add(
        lambda: win.preview_set_display(
            {
                "effective": "hybrid",
                "source": "dds",
                "model": "Dell Inc. G15 5520",
                "profile": "Dell G15 系列",
                "bios": "Enabled",
                "igpu": True,
                "hot": True,
                "pending": None,
                "dds": {"supported": True, "auto": True, "mux": 1, "kmd": 0, "sr": 0},
            }
        ),
        380,
    )
    add(snap("07_display_hybrid.png"), 520)

    # 显卡直连：读不到（只显示「读不到」，不显示切换开关）
    add(
        lambda: win.preview_set_display(
            {
                "effective": "unknown",
                "source": "none",
                "model": "Dell Inc. G15 5520",
                "profile": "Dell G15 系列",
                "bios": None,
                "igpu": None,
            }
        ),
        60,
    )
    add(snap("08_display_unreadable.png"), 380)

    add(lambda: win.preview_apply("gmode", None, None, None, None), 60)
    add(snap("05_nodata.png"), 520)

    # 设置页：已是最新版本
    add(lambda: win.preview_switch_page("settings"), 60)
    add(lambda: win.preview_update_ok(), 60)
    add(snap("09_settings_latest.png"), 420)

    # 设置页：发现新版本
    add(lambda: win.preview_update_available(), 60)
    add(snap("10_settings_update.png"), 420)

    # 设置页：下载中
    add(lambda: win.preview_update_downloading(), 120)
    add(snap("11_settings_downloading.png"), 420)

    # 更新记录弹窗
    def open_changelog() -> None:
        dlg = win._make_changelog_dialog()
        dlg.show()
        win._preview_dialog = dlg

    def snap_dialog() -> None:
        dlg = getattr(win, "_preview_dialog", None)
        if dlg is None:
            return
        app.processEvents()
        path = os.path.join(outdir, "12_changelog.png")
        dlg.grab().save(path)
        print("saved", path)
        dlg.close()
        win._preview_dialog = None

    add(open_changelog, 300)
    add(snap_dialog, 420)

    def show_error() -> None:
        win.preview_switch_page("main")
        win._on_backend_ready(False, "模拟错误", "Dell G15 5520")

    add(show_error, 60)
    add(snap("06_error.png"), 260)

    def run_next(i: int = 0) -> None:
        if i >= len(steps):
            app.quit()
            return
        fn, delay = steps[i]
        fn()
        QTimer.singleShot(delay, lambda: run_next(i + 1))

    QTimer.singleShot(250, lambda: run_next(0))
    return app.exec()
