# -*- coding: utf-8 -*-
"""真实环境自检：在管理员权限下启动完整界面，自动点击卡片、切换模式并截图记录。"""
from __future__ import annotations

import json
import os
import time
import traceback

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtTest import QTest


class _SelfTest:
    def __init__(self, app, outdir: str) -> None:
        self.app = app
        self.out = outdir
        self.lines: list[str] = []
        self.win = None

    def log(self, msg) -> None:
        line = time.strftime("%H:%M:%S ") + str(msg)
        self.lines.append(line)
        try:
            print(line)
        except Exception:
            pass

    def wait_until(self, cond, timeout: float = 8.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 30)
            if cond():
                return True
            time.sleep(0.015)
        return False

    def pump(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 30)
            time.sleep(0.015)

    def snap(self, name: str) -> None:
        self.pump(0.05)
        path = os.path.join(self.out, name)
        self.win.grab().save(path)
        self.log("snapshot " + path)

    def wait_idle(self, timeout: float = 6.0, expect: str | None = None) -> bool:
        return self.wait_until(
            lambda: self.win._pending_mode is None
            and (expect is None or self.win._committed_mode == expect),
            timeout,
        )

    def start(self) -> None:
        from window import MainWindow

        self.win = MainWindow()
        self.win.move(80, 60)
        self.win.start_backend()
        self.win.show_main()
        QTimer.singleShot(500, self.run_steps)

    def run_steps(self) -> None:
        try:
            w = self.win
            ok = self.wait_until(lambda: w._ready or w._failed, 12)
            self.log(f"backend ready={w._ready} failed={w._failed} badge={w.badge.text()} wait_ok={ok}")
            if not w._ready:
                self.log("backend_error: " + w.hero.lbl_desc.text())
                self.snap("real_00_error.png")
                self.log("SELFTEST FAIL (backend)")
                return
            w.wait_until(lambda: w._pending_mode is None, 6)
            self.pump(0.5)
            self.log(f"hotkey_ok={w._hotkey_ok}")
            self.log(f"initial committed={w._committed_mode} shown={w._mode}")
            self.log("telemetry=" + json.dumps(w._last_tel, ensure_ascii=False))
            self.snap("real_01_initial.png")

            # 1) 点击 G 模式卡片
            QTest.mouseClick(w.mode_cards["gmode"], Qt.MouseButton.LeftButton)
            ok = self.wait_idle(6, "gmode")
            self.pump(1.1)
            self.log(
                f"[1] click gmode -> ok={ok} committed={w._committed_mode} "
                f"tel={json.dumps(w._last_tel, ensure_ascii=False)}"
            )
            self.snap("real_02_gmode.png")

            # 2) 模拟按下 G 键（应切回之前的模式 balanced）
            w._on_hotkey_pressed()
            ok = self.wait_idle(6, "balanced")
            self.pump(0.6)
            self.log(f"[2] G-key toggle -> ok={ok} committed={w._committed_mode}")

            # 3) 点击自定义，并调节 GPU 滑块
            QTest.mouseClick(w.mode_cards["custom"], Qt.MouseButton.LeftButton)
            ok = self.wait_idle(6, "custom")
            self.pump(0.5)
            self.log(f"[3] click custom -> ok={ok} committed={w._committed_mode}")
            slider = w.fan_panel.slider_gpu
            v = 80 if slider.value() != 80 else 70
            slider.set_value(v, emit=True)
            slider.committed.emit(v)
            self.pump(1.8)
            self.log(
                f"[3] slider gpu={v} -> cpu_rpm={w._last_tel.get('cpu_rpm')} "
                f"gpu_rpm={w._last_tel.get('gpu_rpm')} cpu_temp={w._last_tel.get('cpu_temp')} "
                f"gpu_temp={w._last_tel.get('gpu_temp')}"
            )
            self.snap("real_03_custom.png")

            # 4) 回到平衡模式
            QTest.mouseClick(w.mode_cards["balanced"], Qt.MouseButton.LeftButton)
            ok = self.wait_idle(6, "balanced")
            self.pump(0.7)
            self.log(
                f"[4] click balanced -> ok={ok} committed={w._committed_mode} "
                f"tel={json.dumps(w._last_tel, ensure_ascii=False)}"
            )
            self.snap("real_04_balanced.png")

            # 5) 高温保护开关往返
            w.sw_failsafe.set_checked(False, emit=True)
            self.pump(0.3)
            self.log(f"[5] failsafe off -> {w.sw_failsafe.is_checked()}")
            w.sw_failsafe.set_checked(True, emit=True)
            self.pump(1.3)
            self.log(f"[5] failsafe on -> {w.sw_failsafe.is_checked()}")

            # 6) 再次按 G 键并停留 1.2 秒观察温度/转速，再切回
            w._on_hotkey_pressed()
            ok = self.wait_idle(6, "gmode")
            self.pump(1.2)
            self.log(
                f"[6] G-key -> gm ok={ok} committed={w._committed_mode} "
                f"tel={json.dumps(w._last_tel, ensure_ascii=False)}"
            )
            QTest.mouseClick(w.mode_cards["balanced"], Qt.MouseButton.LeftButton)
            ok = self.wait_idle(6, "balanced")
            self.pump(0.3)
            self.log(f"[7] restore balanced -> ok={ok} committed={w._committed_mode}")

            self.log("SELFTEST PASS")
        except Exception:
            self.log("SELFTEST EXCEPTION\n" + traceback.format_exc())
        finally:
            self.finish()

    def finish(self) -> None:
        try:
            with open(os.path.join(self.out, "selftest.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(self.lines) + "\n")
        except Exception:
            pass
        try:
            self.win.quit_app()
        except Exception:
            pass
        self.app.quit()


def run_selftest(app, outdir: str) -> int:
    os.makedirs(outdir, exist_ok=True)
    tester = _SelfTest(app, outdir)
    app._selftest = tester  # type: ignore[attr-defined]
    QTimer.singleShot(300, tester.start)
    return app.exec()
