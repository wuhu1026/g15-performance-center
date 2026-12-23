# -*- coding: utf-8 -*-
"""后台线程工作对象：独占 WMI 后端，所有 WMI 调用都在该线程内完成。"""
from __future__ import annotations

import logging
import time

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from backend import BackendError, DeviceInfo, Mode, ThermalBackend, read_device_info
from display import DisplayManager

log = logging.getLogger(__name__)

# 高温保护参数
FAILSAFE_CPU_TEMP = 95
FAILSAFE_GPU_TEMP = 85
FAILSAFE_TRIGGER_DELAY = 8.0     # 连续高温超过该秒数才触发
FAILSAFE_RESTORE_DELAY = 60.0    # 温度恢复正常并持续该秒数后切回原模式
POLL_INTERVAL_MS = 1000
DISPLAY_REFRESH_POLLS = 6        # 每 6 次轮询刷新一次显示输出状态（约 6 秒）


class BackendWorker(QObject):
    """运行在子线程中的控制器。

    信号（发往界面线程）::

        ready(ok, message, device_label)   后端初始化结果
        telemetry(dict)                    每秒一次的传感器数据
        modeApplied(key, ok, reason)       模式切换结果；reason: user/startup/failsafe/failsafe-restore
        fansApplied(ok)                    自定义风扇转速写入结果
        displayState(dict)                 显示输出状态（独显直连 / 混合输出）
        displayApplied(target, ok, msg, needs_reboot)  显示输出切换结果
    """

    ready = Signal(bool, str, str)
    telemetry = Signal(dict)
    modeApplied = Signal(str, bool, str)
    fansApplied = Signal(bool)
    displayState = Signal(dict)
    displayApplied = Signal(str, bool, str, bool)

    def __init__(self) -> None:
        super().__init__()
        self.backend: ThermalBackend | None = None
        self._timer: QTimer | None = None
        self._failsafe_enabled = True
        self._tripped_prev: Mode | None = None
        self._high_since: float | None = None
        self._last_high_ts = 0.0
        self._display: DisplayManager | None = None
        self._display_tick = 0
        self._display_busy = False

    # ------------------------------------------------------------------
    @Slot()
    def start(self) -> None:
        try:
            info = read_device_info()
            try:
                self.backend = ThermalBackend()
            except BackendError:
                raise
            except Exception as exc:  # pragma: no cover - 兜底
                log.exception("后端初始化异常")
                raise BackendError(str(exc)) from exc
        except BackendError as exc:
            log.error("后端初始化失败: %s", exc)
            self.ready.emit(False, str(exc), DeviceInfo().label)
            return
        except Exception as exc:  # pragma: no cover
            log.exception("后端初始化未知异常")
            self.ready.emit(False, f"初始化失败：{exc}", DeviceInfo().label)
            return

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        try:
            self._display = DisplayManager()
        except Exception:
            log.exception("显示输出模块初始化失败")
            self._display = None
        log.info("后端就绪，机型=%s，风扇=%s", info.label, self.backend.fans)
        self.ready.emit(True, f"{len(self.backend.fans)} 路风扇已接管", info.label)
        self._poll()

    # ------------------------------------------------------------------
    @Slot(str, str)
    def request_mode(self, key: str, reason: str = "user") -> None:
        if self.backend is None:
            self.modeApplied.emit(key, False, reason)
            return
        try:
            mode = Mode(key)
        except ValueError:
            self.modeApplied.emit(key, False, reason)
            return
        ok = False
        try:
            ok = self.backend.set_mode(mode)
        except Exception:
            log.exception("切换模式异常")
        if ok:
            if reason in ("user", "startup") and mode is not Mode.GMODE:
                # 用户手动切走 G 模式，清除高温保护的待恢复状态
                self._tripped_prev = None
            if reason == "user":
                self._high_since = None
        self.modeApplied.emit(key, ok, reason)

    @Slot(int, int)
    def request_fans(self, gpu_pct: int, cpu_pct: int) -> None:
        if self.backend is None or self.backend.mode is not Mode.CUSTOM:
            return
        ok_gpu = True
        ok_cpu = True
        try:
            if self.backend.fan_id("gpu") is not None:
                ok_gpu = self.backend.set_fan_percent("gpu", gpu_pct)
            if self.backend.fan_id("cpu") is not None:
                ok_cpu = self.backend.set_fan_percent("cpu", cpu_pct)
        except Exception:
            log.exception("设置风扇转速异常")
            ok_gpu = ok_cpu = False
        self.fansApplied.emit(bool(ok_gpu and ok_cpu))

    @Slot(bool)
    def set_failsafe(self, enabled: bool) -> None:
        self._failsafe_enabled = bool(enabled)
        if not enabled:
            self._high_since = None
            self._tripped_prev = None
            return
        # 刚开启时重新计时，避免把开启前的高温立即当作触发条件
        self._high_since = None
        self._last_high_ts = 0.0

    @Slot()
    def shutdown(self) -> None:
        if self._timer is not None:
            self._timer.stop()
        if self.backend is not None and self.backend.mode is not Mode.BALANCED:
            try:
                self.backend.set_mode(Mode.BALANCED)
            except Exception:
                log.exception("退出时恢复平衡模式失败")

    # ────────────────────────── 显示输出（独显直连 / 混合输出） ──────────────────────────
    @Slot()
    def refresh_display(self) -> None:
        if self._display_busy or self._display is None:
            return
        self._emit_display_state()

    def _emit_display_state(self) -> dict | None:
        try:
            state = self._display.read_state()
        except Exception:
            log.exception("读取显示输出状态失败")
            return None
        self.displayState.emit(state)
        return state

    @Slot(str)
    def request_display_mode(self, target: str) -> None:
        if self._display is None:
            self.displayApplied.emit(target, False, "显示输出模块未初始化", False)
            return
        if target not in ("dgpu", "hybrid"):
            self.displayApplied.emit(target, False, "未知的显示目标", False)
            return
        self._display_busy = True
        try:
            state = self._display.read_state()
            current = state.get("effective")
            hot = bool(state.get("hot"))
            if target == current:
                self.displayState.emit(state)
                self.displayApplied.emit(target, True, "", False)
                return
            if hot:
                log.info("热切换显示输出 -> %s", target)
                ok, msg = self._display.set_dds(target)
                needs_reboot = False
            else:
                want_dgpu = target == "dgpu"
                log.info(
                    "修改 BIOS HybridGraphics -> %s（重启生效）",
                    "Disabled" if want_dgpu else "Enabled",
                )
                ok, msg = self._display.set_bios_hybrid(not want_dgpu)
                needs_reboot = True
            new_state = self._display.read_state()
            self.displayState.emit(new_state)
            self.displayApplied.emit(target, ok, msg, needs_reboot if ok else False)
        except Exception as exc:
            log.exception("切换显示输出异常")
            self.displayApplied.emit(target, False, f"{exc}", False)
        finally:
            self._display_busy = False

    @Slot()
    def prepare_reboot(self) -> None:
        """重启前把散热模式恢复为平衡，避免重启过程停留在 G 模式。"""
        if self.backend is None:
            return
        try:
            if self.backend.mode is not Mode.BALANCED:
                self.backend.set_mode(Mode.BALANCED)
        except Exception:
            log.exception("重启前恢复平衡模式失败")

    # ------------------------------------------------------------------
    def _poll(self) -> None:
        if self.backend is None:
            return
        try:
            data = self.backend.read_telemetry()
        except Exception:
            log.exception("读取遥测失败")
            return
        data["mode"] = self.backend.mode.value
        self.telemetry.emit(data)
        try:
            self._failsafe_step(data)
        except Exception:
            log.exception("高温保护逻辑异常")
        self._display_tick += 1
        if (
            self._display is not None
            and not self._display_busy
            and self._display_tick % DISPLAY_REFRESH_POLLS == 1
        ):
            self._emit_display_state()

    def _failsafe_step(self, data: dict) -> None:
        if self.backend is None or not self._failsafe_enabled:
            return
        now = time.monotonic()
        cpu = data.get("cpu_temp")
        gpu = data.get("gpu_temp")
        has_cpu = self.backend.sensor_id("cpu") is not None
        has_gpu = self.backend.sensor_id("gpu") is not None

        high = (has_cpu and (cpu is None or cpu >= FAILSAFE_CPU_TEMP)) or (
            has_gpu and (gpu is None or gpu >= FAILSAFE_GPU_TEMP)
        )
        if high:
            self._last_high_ts = now
            if self._high_since is None:
                self._high_since = now
        else:
            self._high_since = None

        current = self.backend.mode
        if (
            current is not Mode.GMODE
            and high
            and self._high_since is not None
            and now - self._high_since > FAILSAFE_TRIGGER_DELAY
        ):
            prev = current
            log.warning("高温保护触发: cpu=%s gpu=%s", cpu, gpu)
            if self.backend.set_mode(Mode.GMODE):
                self._tripped_prev = prev
                self.modeApplied.emit(Mode.GMODE.value, True, "failsafe")
        elif (
            self._tripped_prev is not None
            and not high
            and now - self._last_high_ts > FAILSAFE_RESTORE_DELAY
        ):
            target = self._tripped_prev
            self._tripped_prev = None
            log.info("高温已恢复，切回模式 %s", target.value)
            if self.backend.set_mode(target):
                self.modeApplied.emit(target.value, True, "failsafe-restore")
