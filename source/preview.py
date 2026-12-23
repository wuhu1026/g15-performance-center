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

    # 显示输出：热切换可用时的混合输出状态（详情见面板右侧拨动开关）
    add(
        lambda: win.preview_set_display(
            {
                "effective": "hybrid",
                "source": "dds",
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

    add(lambda: win.preview_apply("gmode", None, None, None, None), 60)
    add(snap("05_nodata.png"), 520)

    def show_error() -> None:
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
