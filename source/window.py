# -*- coding: utf-8 -*-
"""主窗口：组装界面、管理托盘 / 热键 / 后台线程与状态机。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import subprocess
import threading

from PySide6.QtCore import (
    QAbstractNativeEventFilter,
    QCoreApplication,
    QMetaObject,
    QRectF,
    QSettings,
    Qt,
    QThread,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

import autostart
from display import describe_state, open_nvidia_settings
from icons import app_icon, app_pixmap, tray_pixmap
from theme import MODE_META, MODE_ORDER, TEXT3, font, mode_accent
from widgets import (
    ChoiceDialog,
    DisplayPanel,
    FanPanel,
    GaugeCard,
    HeroCard,
    LinkButton,
    ModeCard,
    PillSwitch,
    Surface,
    WinButton,
)
from worker import BackendWorker

log = logging.getLogger(__name__)

APP_NAME = "G15 性能中心"
WIN_W = 1010
WIN_H = 720
SHADOW_MARGIN = 16

HOTKEY_ID = 0x4715
VK_GKEY = 0x80
WM_HOTKEY = 0x0312

TRAY_QSS = """
QMenu {
    background-color: #131A25;
    color: #DCE6F3;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 10px;
    padding: 6px;
    font-family: "Microsoft YaHei UI";
    font-size: 12px;
}
QMenu::item {
    padding: 7px 22px 7px 10px;
    border-radius: 6px;
    background: transparent;
}
QMenu::item:selected {
    background-color: rgba(255, 255, 255, 0.09);
}
QMenu::separator {
    height: 1px;
    background: rgba(255, 255, 255, 0.08);
    margin: 5px 8px;
}
"""


def _to_bool(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    return default


def _to_int(value, default: int, lo: int, hi: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, number))


class _HotkeyFilter(QAbstractNativeEventFilter):
    """捕获 WM_HOTKEY 消息。"""

    def __init__(self, callback) -> None:
        super().__init__()
        self._callback = callback

    def nativeEventFilter(self, eventType, message):  # noqa: N802
        try:
            try:
                et = bytes(eventType)
            except TypeError:
                et = str(eventType).encode("ascii", "ignore")
            if et in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY and int(msg.wParam) == HOTKEY_ID:
                    self._callback()
                    return True, 0
        except Exception:
            log.exception("处理热键消息失败")
        return False, 0


class MainWindow(QWidget):
    sig_request_mode = Signal(str, str)
    sig_request_fans = Signal(int, int)
    sig_set_failsafe = Signal(bool)
    sig_request_display = Signal(str)
    sig_autostart_result = Signal(bool, str, bool)  # ok, detail, want_enabled

    def __init__(self, preview: bool = False) -> None:
        super().__init__(None)
        self._preview = preview
        self._ready = False
        self._failed = False
        self._quitting = False
        self._mode = "balanced"            # 界面当前展示的模式
        self._committed_mode = "balanced"  # 硬件已确认的模式
        self._pending_mode: str | None = None
        self._pending_prev = "balanced"
        self._pending_via_hotkey = False
        self._last_non_g_mode = "balanced"
        self._hotkey_ok = False
        self._hotkey_failed = False
        self._hotkey_filter: _HotkeyFilter | None = None
        self._tray_hint_shown = False
        self._last_tel: dict = {}
        self._tray_icon_key = None
        self._fan_warned = False
        self._autostart_busy = False
        self._display_state: dict = {}
        self._display_busy = False
        self._worker: BackendWorker | None = None
        self._thread: QThread | None = None

        self._settings = QSettings(
            QSettings.Format.IniFormat,
            QSettings.Scope.UserScope,
            "G15PerformanceCenter",
            "settings",
        )
        self._load_settings()

        self.tray = None
        self._build_window()
        self._build_ui()
        if not preview and QSystemTrayIcon.isSystemTrayAvailable():
            self._build_tray()
        self._apply_mode_ui(self._saved_mode, animate=False)
        self._bind_signals()
        if preview:
            self.preview_set_display(
                {
                    "effective": "dgpu",
                    "source": "bios",
                    "bios": "Disabled",
                    "igpu": False,
                    "hot": False,
                    "pending": None,
                }
            )
        else:
            self._refresh_display_ui()

        # 热键消息过滤器（始终安装，是否生效由 _hotkey_ok 控制）
        if not self._preview:
            self._native_filter = _HotkeyFilter(self._on_hotkey_pressed)
            app = QCoreApplication.instance()
            if app is not None:
                app.installNativeEventFilter(self._native_filter)
            self.sw_hotkey.set_checked(self._want_hotkey, emit=False)
            self._update_hotkey_ui()
        else:
            self.hero.set_status("ok", "硬件已连接")

        self.sw_failsafe.set_checked(self._failsafe, emit=False)
        if not preview:
            self.sw_autostart.set_checked(autostart.is_enabled(), emit=False)
        self._refresh_tray()

    # ────────────────────────────── 设置 ──────────────────────────────
    def _load_settings(self) -> None:
        s = self._settings
        mode = str(s.value("mode", "balanced"))
        self._saved_mode = mode if mode in MODE_ORDER else "balanced"
        self._want_hotkey = _to_bool(s.value("hotkey", True), True)
        self._failsafe = _to_bool(s.value("failsafe", True), True)
        self._gpu_fan = _to_int(s.value("gpu_fan", 60), 60, 0, 100)
        self._cpu_fan = _to_int(s.value("cpu_fan", 60), 60, 0, 100)

    def _save_settings(self) -> None:
        s = self._settings
        s.setValue("mode", self._committed_mode)
        s.setValue("gpu_fan", self.fan_panel.slider_gpu.value())
        s.setValue("cpu_fan", self.fan_panel.slider_cpu.value())
        s.setValue("failsafe", self.sw_failsafe.is_checked())
        s.setValue("hotkey", self.sw_hotkey.is_checked())
        s.sync()

    # ────────────────────────────── 构建界面 ──────────────────────────────
    def _build_window(self) -> None:
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.setFixedSize(WIN_W + SHADOW_MARGIN * 2, WIN_H + SHADOW_MARGIN * 2)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN)
        outer.setSpacing(0)
        self.surface = Surface(self)
        outer.addWidget(self.surface)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self.surface)
        root.setContentsMargins(30, 16, 30, 16)
        root.setSpacing(0)

        # ── 标题栏 ──
        header = QHBoxLayout()
        header.setSpacing(10)
        self._logo = QLabel()
        self._logo.setFixedSize(30, 30)
        self._logo.setPixmap(app_pixmap(30))
        self._title = QLabel(APP_NAME)
        self._title.setFont(font(16, 600))
        self._title.setStyleSheet("color: #F0F5FB;")
        self.badge = QLabel("Dell G 系列")
        self.badge.setFont(font(11, 500))
        self.badge.setStyleSheet(
            f"color: {TEXT3}; background: rgba(255, 255, 255, 0.055);"
            " border: 1px solid rgba(255, 255, 255, 0.07); border-radius: 10px;"
            " padding: 3px 10px;"
        )
        self.btn_min = WinButton("min", "最小化到托盘")
        self.btn_close = WinButton("close", "关闭窗口并继续在托盘运行（退出请在托盘菜单中操作）")
        self.btn_min.clicked.connect(self.hide_to_tray)
        self.btn_close.clicked.connect(self.hide_to_tray)
        header.addWidget(self._logo)
        header.addSpacing(2)
        header.addWidget(self._title)
        header.addSpacing(4)
        header.addWidget(self.badge)
        header.addStretch(1)
        header.addWidget(self.btn_min)
        header.addWidget(self.btn_close)
        root.addLayout(header)
        root.addSpacing(10)

        # ── 第一行：当前模式 + CPU / GPU 仪表 ──
        hero_row = QHBoxLayout()
        hero_row.setSpacing(16)
        self.hero = HeroCard()
        self.cpu_card = GaugeCard("cpu", "CPU", "处理器")
        self.gpu_card = GaugeCard("gpu", "GPU", "显卡")
        hero_row.addWidget(self.hero, 1)
        hero_row.addWidget(self.cpu_card)
        hero_row.addWidget(self.gpu_card)
        root.addLayout(hero_row)
        root.addSpacing(14)

        # ── 模式选择 ──
        sec = QHBoxLayout()
        sec.setSpacing(8)
        lbl_sec = QLabel("性能模式")
        lbl_sec.setFont(font(13, 600, spacing=1.6))
        lbl_sec.setStyleSheet("color: #BAC9DC;")
        lbl_tip = QLabel("点击卡片即可切换")
        lbl_tip.setFont(font(11))
        lbl_tip.setStyleSheet(f"color: {TEXT3};")
        sec.addWidget(lbl_sec)
        sec.addStretch(1)
        sec.addWidget(lbl_tip)
        root.addLayout(sec)
        root.addSpacing(8)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(16)
        self.mode_cards: dict[str, ModeCard] = {}
        for key in MODE_ORDER:
            card = ModeCard(key)
            card.clicked.connect(self._on_card_clicked)
            self.mode_cards[key] = card
            cards_row.addWidget(card, 1)
        root.addLayout(cards_row)
        root.addSpacing(14)

        # ── 风扇面板 ──
        self.fan_panel = FanPanel()
        self.fan_panel.slider_gpu.set_value(self._gpu_fan)
        self.fan_panel.slider_cpu.set_value(self._cpu_fan)
        root.addWidget(self.fan_panel)
        root.addSpacing(10)

        # ── 显示输出（独显直连 / 混合输出） ──
        self.display_panel = DisplayPanel()
        root.addWidget(self.display_panel)
        root.addSpacing(10)

        # ── 底部开关 ──
        footer = QHBoxLayout()
        footer.setSpacing(22)
        self.sw_hotkey = PillSwitch(
            "G 键热键",
            accent="#4E9EFF",
            tooltip="开启后，按键盘上的 G 键即可在 G 模式与其他模式之间切换。\n请保持本程序在托盘运行。",
        )
        self.sw_failsafe = PillSwitch(
            "高温保护",
            accent="#FF9A3D",
            tooltip="温度过高时自动启用 G 模式保护硬件：\nCPU ≥ 95°C 或 GPU ≥ 85°C 持续 8 秒触发；\n温度恢复正常并持续 60 秒后自动切回原模式。",
        )
        self.sw_autostart = PillSwitch(
            "开机自启",
            accent="#8F7BFF",
            tooltip="登录 Windows 后自动在系统托盘启动，让 G 键随时可用。\n优先使用计划任务（完全静默）；若被系统策略或安全软件拦截，\n会自动改用「启动文件夹」兼容方式（登录时需点一次“是”）。",
        )
        self.btn_quit = LinkButton("退出程序")
        footer.addWidget(self.sw_hotkey)
        footer.addWidget(self.sw_failsafe)
        footer.addWidget(self.sw_autostart)
        footer.addStretch(1)
        footer.addWidget(self.btn_quit)
        root.addLayout(footer)

        self._fan_timer = QTimer(self)
        self._fan_timer.setSingleShot(True)
        self._fan_timer.setInterval(140)
        self._fan_timer.timeout.connect(self._emit_fans)

    def _bind_signals(self) -> None:
        self.sw_hotkey.toggled.connect(self._on_hotkey_toggled)
        self.sw_failsafe.toggled.connect(self._on_failsafe_toggled)
        self.sw_autostart.toggled.connect(self._on_autostart_toggled)
        self.btn_quit.clicked.connect(self.quit_app)
        self.display_panel.chosen.connect(self._on_display_chosen)
        self.display_panel.link.clicked.connect(self._open_nvidia_settings)
        self.fan_panel.slider_gpu.valueChanged.connect(self._on_slider_changed)
        self.fan_panel.slider_cpu.valueChanged.connect(self._on_slider_changed)
        self.fan_panel.slider_gpu.committed.connect(self._on_slider_committed)
        self.fan_panel.slider_cpu.committed.connect(self._on_slider_committed)
        self.sig_autostart_result.connect(self._on_autostart_result)

    # ────────────────────────────── 托盘 ──────────────────────────────
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self)
        menu = QMenu(self)
        menu.setStyleSheet(TRAY_QSS)
        self._act_modes: dict = {}
        for key in MODE_ORDER:
            act = menu.addAction(MODE_META[key]["name"])
            act.triggered.connect(lambda _checked=False, k=key: self._on_tray_mode(k))
            self._act_modes[key] = act
        menu.addSeparator()
        self._act_show = menu.addAction("显示主界面")
        self._act_show.triggered.connect(self.bring_to_front)
        self._act_failsafe = menu.addAction("高温保护")
        self._act_failsafe.triggered.connect(lambda: self._tray_toggle(self.sw_failsafe))
        self._act_autostart = menu.addAction("开机自启")
        self._act_autostart.triggered.connect(lambda: self._tray_toggle(self.sw_autostart))
        menu.addSeparator()
        self._act_quit = menu.addAction("退出程序")
        self._act_quit.triggered.connect(self.quit_app)
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.setIcon(QIcon(tray_pixmap(None, None, self._mode)))
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _refresh_tray(self) -> None:
        tray = getattr(self, "tray", None)
        if tray is None:
            return
        for key in MODE_ORDER:
            prefix = "●  " if key == self._mode else "      "
            self._act_modes[key].setText(prefix + MODE_META[key]["name"])
        self._act_failsafe.setText(
            ("✓  " if self.sw_failsafe.is_checked() else "      ") + "高温保护"
        )
        self._act_autostart.setText(
            ("✓  " if self.sw_autostart.is_checked() else "      ") + "开机自启"
        )

    def _tray_toggle(self, switch: PillSwitch) -> None:
        switch.set_checked(not switch.is_checked(), emit=True)

    def _on_tray_activated(self, reason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.bring_to_front()

    def _on_tray_mode(self, key: str) -> None:
        self.bring_to_front()
        self._on_card_clicked(key)

    def _refresh_tray_icon(self, cpu, gpu) -> None:
        tray = getattr(self, "tray", None)
        if tray is None:
            return
        hot = (cpu is not None and cpu >= 95) or (gpu is not None and gpu >= 85)
        key = (self._mode, bool(hot))
        if key != self._tray_icon_key:
            self._tray_icon_key = key
            tray.setIcon(QIcon(tray_pixmap(cpu, gpu, self._mode)))

    def _notify(self, title: str, message: str, msec: int = 2600) -> None:
        tray = getattr(self, "tray", None)
        if tray is None:
            return
        try:
            tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, msec)
        except Exception:
            log.exception("发送托盘通知失败")

    # ────────────────────────────── 后台线程 ──────────────────────────────
    def start_backend(self) -> None:
        self._thread = QThread(self)
        self._thread.setObjectName("G15Backend")
        self._worker = BackendWorker()
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.start)
        self._worker.ready.connect(self._on_backend_ready)
        self._worker.telemetry.connect(self._on_telemetry)
        self._worker.modeApplied.connect(self._on_mode_applied)
        self._worker.fansApplied.connect(self._on_fans_applied)
        self.sig_request_mode.connect(self._worker.request_mode)
        self.sig_request_fans.connect(self._worker.request_fans)
        self.sig_set_failsafe.connect(self._worker.set_failsafe)
        self.sig_request_display.connect(self._worker.request_display_mode)
        self._worker.displayState.connect(self._on_display_state)
        self._worker.displayApplied.connect(self._on_display_applied)
        self._thread.start()

    @Slot(bool, str, str)
    def _on_backend_ready(self, ok: bool, message: str, device_label: str) -> None:
        if device_label:
            self.badge.setText(device_label)
        if not ok:
            log.error("后端连接失败: %s", message)
            self._failed = True
            self._ready = False
            self.hero.set_status("err", "硬件连接失败")
            self.hero.lbl_mode.setText("未连接")
            self.hero.lbl_desc.setText(
                "无法与 BIOS 散热接口通信。请确认以管理员身份运行本程序，"
                "且当前设备为戴尔 G 系列 / Alienware 笔记本。"
            )
            for card in self.mode_cards.values():
                card.set_available(False)
            self.fan_panel.slider_gpu.set_active(False)
            self.fan_panel.slider_cpu.set_active(False)
            self.sw_failsafe.setEnabled(False)
            self._display_state = {}
            self.display_panel.set_state(
                None, "未连接", "硬件接口未就绪，无法读取显示输出", can_switch=False
            )
            self._refresh_hint()
            self._notify("G15 性能中心", "未能连接硬件散热接口，请查看程序日志。")
            return

        self._ready = True
        self._failed = False
        self.hero.set_status("ok", "硬件已连接")
        log.info("后端就绪: %s", message)
        # 应用上次保存的模式
        target = self._saved_mode
        self._pending_mode = target
        self._pending_prev = "balanced"
        self._pending_via_hotkey = False
        self._apply_mode_ui(target)
        self.sig_request_mode.emit(target, "startup")
        self.sig_set_failsafe.emit(self.sw_failsafe.is_checked())

    @Slot(dict)
    def _on_telemetry(self, data: dict) -> None:
        self._last_tel = data
        cpu_t = data.get("cpu_temp")
        gpu_t = data.get("gpu_temp")
        self.cpu_card.set_values(cpu_t, data.get("cpu_rpm"))
        self.gpu_card.set_values(gpu_t, data.get("gpu_rpm"))
        self._refresh_tray_icon(cpu_t, gpu_t)
        tray = getattr(self, "tray", None)
        if tray is not None:
            def fmt(v, unit):
                return "—" if v is None else f"{v}{unit}"
            tray.setToolTip(
                f"{APP_NAME} · {MODE_META[self._mode]['name']}\n"
                f"CPU {fmt(cpu_t, '°C')} · {fmt(data.get('cpu_rpm'), ' RPM')}\n"
                f"GPU {fmt(gpu_t, '°C')} · {fmt(data.get('gpu_rpm'), ' RPM')}\n"
                "按 G 键可快速切换 G 模式"
            )

    # ────────────────────────────── 模式切换 ──────────────────────────────
    def _on_card_clicked(self, key: str) -> None:
        if self._preview:
            self.preview_apply(key)
            return
        if not self._ready:
            return
        if key == self._pending_mode:
            return
        if self._pending_mode is None and key == self._mode and key == self._committed_mode:
            return
        self._request_mode(key, via_hotkey=False)

    def _request_mode(self, key: str, via_hotkey: bool = False, reason: str = "user") -> None:
        self._pending_mode = key
        self._pending_prev = self._committed_mode
        self._pending_via_hotkey = via_hotkey
        self._apply_mode_ui(key)
        self.sig_request_mode.emit(key, reason)

    def _apply_mode_ui(self, key: str, animate: bool = True) -> None:
        self._mode = key
        meta = MODE_META[key]
        for k, card in self.mode_cards.items():
            card.set_selected(k == key)
        a1, a2 = mode_accent(key)
        self.surface.set_accent(a1, a2, animate=animate and not self._preview)
        self.hero.set_mode(key)
        self.hero.set_accent(a1)
        self.fan_panel.set_mode(key)
        self.fan_panel.slider_gpu.set_accent(a1, a2)
        self.fan_panel.slider_cpu.set_accent(a1, a2)
        self.display_panel.set_accent(a1, a2)
        self._refresh_tray()
        cpu = self._last_tel.get("cpu_temp")
        gpu = self._last_tel.get("gpu_temp")
        self._refresh_tray_icon(cpu, gpu)

    @Slot(str, bool, str)
    def _on_mode_applied(self, key: str, ok: bool, reason: str) -> None:
        name = MODE_META.get(key, {}).get("name", key)
        if reason in ("failsafe", "failsafe-restore"):
            if not ok:
                log.warning("高温保护切换 %s 失败", key)
                return
            self._pending_mode = None
            self._apply_mode_ui(key)
            self._committed_mode = key
            if key != "gmode":
                self._last_non_g_mode = key
            else:
                self._last_non_g_mode = self._last_non_g_mode or "balanced"
            self._save_settings()
            if key == "custom":
                self._apply_fans_now()
            if reason == "failsafe":
                self._notify("高温保护已触发", "温度过高，已自动切换到 G 模式全速散热。")
            else:
                self._notify("高温保护", f"温度已恢复正常，已切回「{name}」。")
            return

        if key != self._pending_mode:
            return  # 过期响应
        self._pending_mode = None
        via_hotkey = self._pending_via_hotkey
        if ok:
            self._committed_mode = key
            if key != "gmode":
                self._last_non_g_mode = key
            self._save_settings()
            if key == "custom":
                self._fan_warned = False
                self._apply_fans_now()
            if via_hotkey:
                if key == "gmode":
                    self._notify("G 模式 已开启", "性能全开 · 风扇全速运转")
                else:
                    self._notify(APP_NAME, f"已切换到「{name}」")
        else:
            log.error("切换模式 %s 失败", key)
            revert = self._committed_mode
            self._pending_mode = None
            self._apply_mode_ui(revert)
            self._notify("切换失败", f"未能切换到「{name}」，已保持「{MODE_META[revert]['name']}」。")

    # ────────────────────────────── 风扇 ──────────────────────────────
    def _on_slider_changed(self, _value: int) -> None:
        if self._mode == "custom":
            self._fan_timer.start()

    def _on_slider_committed(self, _value: int) -> None:
        self._fan_timer.stop()
        if self._mode == "custom":
            self._emit_fans()
        self._save_settings()

    def _emit_fans(self) -> None:
        if not self._ready:
            return
        if self._mode != "custom" and self._committed_mode != "custom":
            return
        self.sig_request_fans.emit(
            self.fan_panel.slider_gpu.value(), self.fan_panel.slider_cpu.value()
        )

    def _apply_fans_now(self) -> None:
        self.sig_request_fans.emit(
            self.fan_panel.slider_gpu.value(), self.fan_panel.slider_cpu.value()
        )

    @Slot(bool)
    def _on_fans_applied(self, ok: bool) -> None:
        if not ok and not self._fan_warned:
            self._fan_warned = True
            log.warning("写入风扇转速失败")
            self._notify("风扇调速", "BIOS 未接受本次调速请求，请稍后重试。")

    # ────────────────────────────── G 键热键 ──────────────────────────────
    def _update_hotkey_ui(self) -> None:
        self._refresh_hint()
        self._refresh_tray()

    def _ensure_hotkey(self) -> None:
        if self._preview:
            return
        if self._hotkey_ok:
            return
        try:
            hwnd = int(self.winId())
            ok = bool(
                ctypes.windll.user32.RegisterHotKey(
                    ctypes.c_void_p(hwnd), HOTKEY_ID, 0, VK_GKEY
                )
            )
        except Exception:
            log.exception("注册热键异常")
            ok = False
        self._hotkey_ok = ok
        if ok:
            log.info("G 键热键注册成功")
        else:
            log.warning("G 键热键注册失败: %s", ctypes.GetLastError())

    def _unregister_hotkey(self) -> None:
        if self._preview or not self._hotkey_ok:
            return
        try:
            ctypes.windll.user32.UnregisterHotKey(
                ctypes.c_void_p(int(self.winId())), HOTKEY_ID
            )
        except Exception:
            log.exception("注销热键异常")
        self._hotkey_ok = False

    def _on_hotkey_pressed(self) -> None:
        if not self._hotkey_ok:
            return
        if not self._ready:
            return
        if self._pending_mode is not None:
            return
        if self._mode == "gmode":
            target = self._last_non_g_mode or "balanced"
            if target == "gmode":
                target = "balanced"
        else:
            target = "gmode"
        log.info("G 键按下 -> %s", target)
        self._request_mode(target, via_hotkey=True)

    def _on_hotkey_toggled(self, checked: bool) -> None:
        if checked:
            self._ensure_hotkey()
            if not self._hotkey_ok and not self._preview:
                self._hotkey_failed = True
                self.sw_hotkey.set_checked(False, emit=False)
                self._notify("G 键热键", "注册失败：G 键可能已被其他程序占用。")
            else:
                self._hotkey_failed = False
        else:
            self._unregister_hotkey()
            self._hotkey_failed = False
        self._update_hotkey_ui()
        self._save_settings()

    def _refresh_hint(self) -> None:
        if self._failed:
            self.hero.set_hint("请以管理员身份运行，并确认设备为戴尔 G 系列笔记本")
        elif self._hotkey_ok:
            self.hero.set_hint("按 G 键，可在 G 模式与当前模式之间快速切换")
        elif self._hotkey_failed:
            self.hero.set_hint("G 键热键注册失败，可能被其他程序占用")
        else:
            self.hero.set_hint("G 键热键已关闭，可在下方开关重新开启")

    # ────────────────────────────── 其它开关 ──────────────────────────────
    def _on_failsafe_toggled(self, checked: bool) -> None:
        if self._ready:
            self.sig_set_failsafe.emit(checked)
        self._refresh_tray()
        self._save_settings()

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._preview:
            self.sw_autostart.set_checked(False, emit=False)
            return
        if self._autostart_busy:
            # 上一次设置还在进行中：把开关拨回原状，忽略本次点击
            self.sw_autostart.set_checked(not checked, emit=False)
            return
        self._autostart_busy = True
        want = bool(checked)

        def work() -> None:
            if want:
                ok, detail = autostart.enable()
            else:
                ok, msg = autostart.disable()
                detail = "" if ok else msg
            try:
                self.sig_autostart_result.emit(bool(ok), str(detail), want)
            except RuntimeError:
                pass  # 窗口已销毁

        threading.Thread(target=work, name="AutostartWorker", daemon=True).start()

    @Slot(bool, str, bool)
    def _on_autostart_result(self, ok: bool, detail: str, want: bool) -> None:
        self._autostart_busy = False
        if want:
            if ok:
                if detail == "shortcut":
                    self._notify(
                        "开机自启（兼容方式）",
                        "已开启：登录 Windows 时会出现一次权限确认，点“是”后自动驻留托盘运行。",
                        4500,
                    )
                else:
                    self._notify("开机自启", "已开启：登录 Windows 后将自动在托盘启动。")
            else:
                self.sw_autostart.set_checked(False, emit=False)
                self._notify("开机自启", f"设置失败：{detail[:90]}")
        else:
            if ok:
                self._notify("开机自启", "已关闭开机自启。")
            else:
                self.sw_autostart.set_checked(True, emit=False)
                self._notify("开机自启", f"取消失败：{detail[:90]}")
        self._refresh_tray()

    # ────────────────────────────── 显示输出 ──────────────────────────────
    @Slot(dict)
    def _on_display_state(self, state: dict) -> None:
        self._display_state = dict(state or {})
        self._refresh_display_ui()

    def _refresh_display_ui(self) -> None:
        state = self._display_state or {}
        name, hint = describe_state(state)
        effective = state.get("effective")
        can = (
            (self._ready or self._preview)
            and not self._display_busy
            and effective in ("dgpu", "hybrid")
        )
        self.display_panel.set_state(
            effective if effective in ("dgpu", "hybrid") else None,
            name,
            hint,
            can_switch=can,
            busy=self._display_busy,
        )

    def _make_dialog(self, title: str, body: str, buttons, accent: str = "#4E9EFF"):
        dlg = ChoiceDialog(self, title, body, buttons, accent=accent)
        dlg.layout().activate()
        dlg.adjustSize()
        geo = self.frameGeometry()
        dlg.move(
            geo.center().x() - dlg.width() // 2,
            geo.center().y() - dlg.height() // 2,
        )
        return dlg

    @Slot(str)
    def _on_display_chosen(self, target: str) -> None:
        if self._preview or self._display_busy:
            return
        if not self._ready:
            return
        state = self._display_state or {}
        current = state.get("effective")
        if current not in ("dgpu", "hybrid") or target == current:
            return
        hot = bool(state.get("hot"))
        if hot:
            if target == "dgpu":
                body = (
                    "将切换到「独显直连」：内屏改由 NVIDIA 显卡直接输出，"
                    "游戏与高负载场景延迟更低、帧数更稳。\n\n"
                    "切换时屏幕会黑屏闪烁约 1~2 秒，正在运行的 3D 游戏或程序可能闪退；"
                    "无需重启，随时可以切回混合输出。"
                )
            else:
                body = (
                    "将切换到「混合输出」：内屏改由核显输出，独显按需渲染，"
                    "日常使用更省电。\n\n"
                    "切换时屏幕会黑屏闪烁约 1~2 秒，正在运行的 3D 程序可能闪退；无需重启。"
                )
            dlg = self._make_dialog(
                "切换显示输出",
                body,
                [("cancel", "取消", False), ("ok", "立即切换", True)],
                accent="#4E9EFF",
            )
        else:
            if target == "hybrid":
                body = (
                    "当前为独显直连（由 BIOS 锁定）。改为混合输出需要修改 BIOS 设置：\n"
                    "Enable Hybrid Graphics / Advanced Optimus → Enabled，重启电脑后生效。\n\n"
                    "重启后系统会回到混合输出，并可由 NVIDIA 驱动接管更灵活的切换。"
                )
            else:
                body = (
                    "当前为混合输出。改为独显直连需要修改 BIOS 设置：\n"
                    "Enable Hybrid Graphics / Advanced Optimus → Disabled，重启电脑后生效。\n\n"
                    "独显直连性能更强，但整机功耗与温度会略高。"
                )
            dlg = self._make_dialog(
                "切换显示输出（需重启）",
                body,
                [("cancel", "取消", False), ("ok", "修改 BIOS 设置", True)],
                accent="#FF9A3D",
            )
        if dlg.exec_choice() != "ok":
            return
        self._display_busy = True
        self._refresh_display_ui()
        self.display_panel.set_busy(True)
        self.sig_request_display.emit(target)

    @Slot(str, bool, str, bool)
    def _on_display_applied(
        self, target: str, ok: bool, msg: str, needs_reboot: bool
    ) -> None:
        self._display_busy = False
        name = "独显直连" if target == "dgpu" else "混合输出"
        if ok:
            if needs_reboot and not self._preview:
                dlg = self._make_dialog(
                    "BIOS 设置已修改",
                    f"显示输出已设置为「{name}」，重启电脑后生效。\n\n"
                    "重启前会自动把散热模式恢复为平衡模式；请先保存正在编辑的文档与游戏进度。",
                    [("later", "稍后手动重启", False), ("reboot", "立即重启", True)],
                    accent="#FF9A3D",
                )
                if dlg.exec_choice() == "reboot":
                    self._reboot_now()
                    return
            elif not needs_reboot:
                self._notify("显示输出", f"已切换到「{name}」（无需重启）")
        else:
            log.error("切换显示输出失败: %s", msg)
            state = self._display_state or {}
            manual_value = "Enabled" if target == "hybrid" else "Disabled"
            extra = (
                "也可以先点「NVIDIA 显示设置」，在 3D 设置 → 管理显示模式 里切换。\n\n"
                if state.get("hot")
                else ""
            )
            dlg = self._make_dialog(
                "切换失败",
                f"未能自动切换显示输出：{msg or '未知错误'}\n\n"
                f"{extra}手动设置方法：重启后连续按 F2 进入 BIOS → 左侧选 Display → "
                f"将 Enable Hybrid Graphics / Advanced Optimus 改为 {manual_value} → "
                "Apply Changes → Exit。",
                [("ok", "知道了", True)],
                accent="#FF6A3D",
            )
            dlg.exec_choice()
        self._refresh_display_ui()

    def _reboot_now(self) -> None:
        if self._preview:
            return
        log.info("用户确认：立即重启以应用显示输出设置")
        try:
            if (
                self._worker is not None
                and self._thread is not None
                and self._thread.isRunning()
            ):
                QMetaObject.invokeMethod(
                    self._worker,
                    "prepare_reboot",
                    Qt.ConnectionType.BlockingQueuedConnection,
                )
        except Exception:
            log.exception("重启前恢复平衡模式失败")
        try:
            subprocess.Popen(
                ["shutdown", "/r", "/t", "3"], creationflags=0x08000000
            )
        except Exception:
            log.exception("调用重启命令失败")
            self._notify("重启失败", "请手动重启电脑以应用显示输出设置。")
            return
        self.quit_app()

    def _open_nvidia_settings(self) -> None:
        if self._preview:
            return

        def work() -> None:
            ok, msg = open_nvidia_settings()
            if not ok:
                log.warning("打开 NVIDIA 显示设置失败: %s", msg)
                self._notify("NVIDIA 显示设置", msg)

        threading.Thread(target=work, name="OpenNvSettings", daemon=True).start()

    # ────────────────────────────── 窗口行为 ──────────────────────────────
    def show_main(self) -> None:
        self.show()
        if not self._preview:
            self._ensure_hotkey()
        self._update_hotkey_ui()

    def start_minimized(self) -> None:
        """只创建隐藏窗口（用于注册热键）并驻留托盘。"""
        self.winId()
        if not self._preview:
            self._ensure_hotkey()
        self._update_hotkey_ui()

    def bring_to_front(self) -> None:
        self.show()
        self.setWindowState(
            (self.windowState() & ~Qt.WindowState.WindowMinimized)
            | Qt.WindowState.WindowActive
        )
        self.raise_()
        self.activateWindow()

    def hide_to_tray(self) -> None:
        tray = getattr(self, "tray", None)
        if tray is None:
            self.quit_app()
            return
        self.hide()
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self._notify(
                "G15 性能中心仍在运行",
                "已最小化到系统托盘，按 G 键依然可以切换性能模式。右键托盘图标可退出。",
                3200,
            )

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._quitting or getattr(self, "tray", None) is None:
            event.accept()
            return
        event.ignore()
        self.hide_to_tray()

    def quit_app(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        log.info("用户退出程序")
        self._unregister_hotkey()
        try:
            self._save_settings()
        except Exception:
            pass
        try:
            if self._worker is not None and self._thread is not None and self._thread.isRunning():
                QMetaObject.invokeMethod(
                    self._worker,
                    "shutdown",
                    Qt.ConnectionType.BlockingQueuedConnection,
                )
                self._thread.quit()
                self._thread.wait(3000)
        except Exception:
            log.exception("关闭后台线程失败")
        tray = getattr(self, "tray", None)
        if tray is not None:
            tray.hide()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def paintEvent(self, event) -> None:  # noqa: N802
        """在主体四周绘制柔和投影。"""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        r = QRectF(self.surface.geometry())
        m = SHADOW_MARGIN
        for i in range(m, 0, -1):
            t = i / float(m)
            alpha = int(58 * (1.0 - t) ** 2.4)
            if alpha <= 0:
                continue
            p.setBrush(QColor(0, 0, 0, alpha))
            p.drawRoundedRect(
                r.adjusted(-i, -i + 4.0, i, i + 4.0),
                22.0 + i * 0.8,
                22.0 + i * 0.8,
            )
        p.end()

    # ────────────────────────────── 预览用 ──────────────────────────────
    def preview_apply(self, key: str, cpu=62, gpu=54, cpu_rpm=2480, gpu_rpm=2320) -> None:
        """仅用于离线截图：直接刷新界面状态，不触碰硬件。"""
        self._apply_mode_ui(key, animate=False)
        self._committed_mode = key
        self._pending_mode = None
        self.hero.set_status("ok", "硬件已连接")
        self._hotkey_ok = True
        self._refresh_hint()
        self._on_telemetry(
            {
                "cpu_temp": cpu,
                "gpu_temp": gpu,
                "cpu_rpm": cpu_rpm,
                "gpu_rpm": gpu_rpm,
            }
        )

    def preview_set_fans(self, gpu: int, cpu: int) -> None:
        self.fan_panel.slider_gpu.set_value(gpu)
        self.fan_panel.slider_cpu.set_value(cpu)
        self._on_telemetry(
            {
                "cpu_temp": 74,
                "gpu_temp": 66,
                "cpu_rpm": 3900,
                "gpu_rpm": 3600,
            }
        )

    def preview_set_display(self, state: dict) -> None:
        """仅用于离线截图：直接设置显示输出状态。"""
        self._display_state = dict(state or {})
        self._refresh_display_ui()
