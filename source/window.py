# -*- coding: utf-8 -*-
"""主窗口：组装界面、管理托盘 / 热键 / 后台线程与状态机。"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import os
import subprocess
import threading
import time
import webbrowser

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
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

import autostart
import updater
from display import describe_state, open_nvidia_settings
from icons import app_icon, app_pixmap, tray_pixmap
from theme import MODE_META, MODE_ORDER, TEXT3, font, mode_accent
from widgets import (
    ChangelogDialog,
    ChoiceDialog,
    DisplayPanel,
    EntryCard,
    FanPanel,
    GaugeCard,
    HeroCard,
    LinkButton,
    ModeCard,
    NavButton,
    PillSwitch,
    Surface,
    TextLink,
    UpdateCard,
    UpdatePill,
    WinButton,
)
from worker import BackendWorker

log = logging.getLogger(__name__)

APP_NAME = "G15 性能中心"
WIN_W = 1010
WIN_H = 720
SHADOW_MARGIN = 16

UPDATE_AUTO_INTERVAL_MS = 6 * 60 * 60 * 1000  # 驻留托盘时每 6 小时自动检查一次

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
    sig_update_result = Signal(bool, object, str, bool)  # ok, info, error, manual
    sig_update_progress = Signal(float, str)            # 0..1, text
    sig_update_download_done = Signal(bool, str, str)   # ok, path, error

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
        # 更新模块状态
        self._update_checking = False
        self._update_info: dict | None = None
        self._update_error = ""
        self._update_checked_at = 0.0
        self._update_downloading = False
        self._update_download_path = ""
        self._update_downloaded = False
        self._update_progress = 0.0
        self._update_progress_text = ""
        self._update_status_kind = "idle"
        self._update_status_text = "尚未检查更新"
        self._update_skipped = ""
        self._update_notified = ""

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
        self._refresh_settings_ui()
        if not preview:
            # 启动后自动检查一次更新；长期驻留托盘时每 6 小时再查一次
            QTimer.singleShot(4000, self._auto_check_update)
            self._update_timer = QTimer(self)
            self._update_timer.setInterval(UPDATE_AUTO_INTERVAL_MS)
            self._update_timer.timeout.connect(self._auto_check_update)
            self._update_timer.start()

    # ────────────────────────────── 设置 ──────────────────────────────
    def _load_settings(self) -> None:
        s = self._settings
        mode = str(s.value("mode", "balanced"))
        self._saved_mode = mode if mode in MODE_ORDER else "balanced"
        self._want_hotkey = _to_bool(s.value("hotkey", True), True)
        self._failsafe = _to_bool(s.value("failsafe", True), True)
        self._gpu_fan = _to_int(s.value("gpu_fan", 60), 60, 0, 100)
        self._cpu_fan = _to_int(s.value("cpu_fan", 60), 60, 0, 100)
        self._update_skipped = str(s.value("update_skipped", "") or "")
        self._update_notified = str(s.value("update_notified", "") or "")
        try:
            self._update_checked_at = float(s.value("update_checked_at", 0) or 0)
        except (TypeError, ValueError):
            self._update_checked_at = 0.0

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

        # ── 标题栏 + 顶部导航 ──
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
        self.nav_main = NavButton("控制台", accent="#4E9EFF")
        self.nav_settings = NavButton("设置", accent="#8F7BFF")
        self.nav_main.setChecked(True)
        self.update_pill = UpdatePill("发现新版本")
        self.update_pill.setVisible(False)
        self.btn_min = WinButton("min", "最小化到托盘")
        self.btn_close = WinButton("close", "关闭窗口并继续在托盘运行（退出请在托盘菜单中操作）")
        self.btn_min.clicked.connect(self.hide_to_tray)
        self.btn_close.clicked.connect(self.hide_to_tray)
        header.addWidget(self._logo)
        header.addSpacing(2)
        header.addWidget(self._title)
        header.addSpacing(4)
        header.addWidget(self.badge)
        header.addSpacing(12)
        header.addWidget(self.nav_main)
        header.addWidget(self.nav_settings)
        header.addSpacing(4)
        header.addWidget(self.update_pill)
        header.addStretch(1)
        header.addWidget(self.btn_min)
        header.addWidget(self.btn_close)
        root.addLayout(header)
        root.addSpacing(10)

        # ── 页面容器（控制台 / 设置）──
        self.stack = QStackedWidget()
        self.stack.setStyleSheet("QStackedWidget { background: transparent; border: none; }")
        root.addWidget(self.stack, 1)

        # ── 控制台页 ──
        self.page_main = QWidget()
        self.page_main.setStyleSheet("background: transparent;")
        main = QVBoxLayout(self.page_main)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)

        # 第一行：当前模式 + CPU / GPU 仪表
        hero_row = QHBoxLayout()
        hero_row.setSpacing(16)
        self.hero = HeroCard()
        self.cpu_card = GaugeCard("cpu", "CPU", "处理器")
        self.gpu_card = GaugeCard("gpu", "GPU", "显卡")
        hero_row.addWidget(self.hero, 1)
        hero_row.addWidget(self.cpu_card)
        hero_row.addWidget(self.gpu_card)
        main.addLayout(hero_row)
        main.addSpacing(14)

        # 模式选择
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
        main.addLayout(sec)
        main.addSpacing(8)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(16)
        self.mode_cards: dict[str, ModeCard] = {}
        for key in MODE_ORDER:
            card = ModeCard(key)
            card.clicked.connect(self._on_card_clicked)
            self.mode_cards[key] = card
            cards_row.addWidget(card, 1)
        main.addLayout(cards_row)
        main.addSpacing(14)

        # 风扇面板
        self.fan_panel = FanPanel()
        self.fan_panel.slider_gpu.set_value(self._gpu_fan)
        self.fan_panel.slider_cpu.set_value(self._cpu_fan)
        main.addWidget(self.fan_panel)
        main.addSpacing(10)

        # 显卡直连（只读状态 + 条件显示切换开关）
        self.display_panel = DisplayPanel()
        main.addWidget(self.display_panel)
        main.addSpacing(10)

        # 底部开关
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
        main.addLayout(footer)

        self.stack.addWidget(self.page_main)

        # ── 设置页 ──
        self.page_settings = self._build_settings_page()
        self.stack.addWidget(self.page_settings)
        self.stack.setCurrentIndex(0)

        self._fan_timer = QTimer(self)
        self._fan_timer.setSingleShot(True)
        self._fan_timer.setInterval(140)
        self._fan_timer.timeout.connect(self._emit_fans)

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        page.setStyleSheet("background: transparent;")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(8)
        lbl_title = QLabel("设置")
        lbl_title.setFont(font(18, 600))
        lbl_title.setStyleSheet("color: #F0F5FB;")
        lbl_sub = QLabel("软件更新与版本信息")
        lbl_sub.setFont(font(12))
        lbl_sub.setStyleSheet(f"color: {TEXT3};")
        head.addWidget(lbl_title)
        head.addSpacing(4)
        head.addWidget(lbl_sub, 0, Qt.AlignmentFlag.AlignBottom)
        head.addStretch(1)
        lbl_ver = QLabel(f"v{updater.APP_VERSION}")
        lbl_ver.setFont(font(12, 600, numeric=True))
        lbl_ver.setStyleSheet("color: #B9A8FF;")
        head.addWidget(lbl_ver)
        v.addLayout(head)
        v.addSpacing(14)

        self.update_card = UpdateCard()
        self.update_card.set_version(updater.APP_VERSION, updater.APP_VERSION_DATE)
        v.addWidget(self.update_card)
        v.addSpacing(12)

        self.changelog_card = EntryCard(
            "history",
            "更新记录",
            "查看各版本的新增内容与修复记录（v1.0.0 → v"
            f"{updater.APP_VERSION}）",
            accent=("#8F7BFF", "#5EC8FF"),
        )
        v.addWidget(self.changelog_card)
        v.addStretch(1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        repo = QLabel(f"更新来源：GitHub Releases · {updater.GITHUB_REPO}")
        repo.setFont(font(11))
        repo.setStyleSheet(f"color: {TEXT3};")
        self.btn_repo = TextLink("打开发布页面 →", color="#8C9DB5", hover="#C9BBFF")
        foot.addWidget(repo)
        foot.addStretch(1)
        foot.addWidget(self.btn_repo)
        v.addLayout(foot)
        return page

    def _switch_page(self, name: str) -> None:
        idx = 1 if name == "settings" else 0
        self.stack.setCurrentIndex(idx)
        self.nav_main.setChecked(idx == 0)
        self.nav_settings.setChecked(idx == 1)
        if idx == 1:
            self._refresh_settings_ui()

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
        # 导航与设置页
        self.nav_main.clicked.connect(lambda: self._switch_page("main"))
        self.nav_settings.clicked.connect(lambda: self._switch_page("settings"))
        self.update_pill.clicked.connect(self._on_update_pill_clicked)
        self.changelog_card.clicked.connect(self._show_changelog)
        self.btn_repo.clicked.connect(self._open_releases_page)
        self.update_card.check_requested.connect(self._manual_check_update)
        self.update_card.update_requested.connect(self._start_update_download)
        self.update_card.skip_requested.connect(self._dismiss_update)
        self.sig_update_result.connect(self._on_update_result)
        self.sig_update_progress.connect(self._on_update_progress)
        self.sig_update_download_done.connect(self._on_update_download_done)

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
        self.tray.messageClicked.connect(self._on_tray_message_clicked)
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

    def _on_tray_message_clicked(self) -> None:
        self.bring_to_front()
        if self._update_info is not None:
            self._switch_page("settings")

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
                None,
                "读不到",
                "硬件接口未就绪，无法读取显卡直连状态",
                can_switch=False,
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
        # describe_state 只会返回「已直连 / 混合 / 读不到」之一
        name, hint = describe_state(state)
        effective = state.get("effective")
        known = effective in ("dgpu", "hybrid") and name in ("已直连", "混合")
        can = (self._ready or self._preview) and not self._display_busy and known
        self.display_panel.set_state(
            effective if known else None,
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

    # ────────────────────────────── 设置 / 更新 ──────────────────────────────
    def _set_update_status(self, kind: str, text: str) -> None:
        self._update_status_kind = kind
        self._update_status_text = text

    def _refresh_settings_ui(self) -> None:
        card = getattr(self, "update_card", None)
        if card is None:
            return
        card.set_checking(self._update_checking)
        text = self._update_status_text
        if self._update_checked_at and self._update_status_kind in ("ok", "available", "idle"):
            try:
                when = time.strftime("%m-%d %H:%M", time.localtime(self._update_checked_at))
            except Exception:
                when = ""
            if when and when not in text:
                text = f"{text}  ·  上次检查 {when}"
        card.set_status(self._update_status_kind, text)

        info = self._update_info
        pill = getattr(self, "update_pill", None)
        if pill is not None:
            if info is None or self._update_downloading:
                pill.setVisible(False)
            elif self._update_downloaded:
                pill.set_text("新版本已就绪")
                pill.setVisible(True)
            else:
                ver = str(info.get("version") or "")
                if ver and ver == self._update_skipped:
                    pill.setVisible(False)
                else:
                    pill.set_text(f"发现新版本 v{ver}")
                    pill.setVisible(True)

        if info is None:
            card.hide_update()
            return
        if self._update_downloading:
            card.show_update(info)
            card.set_downloading(True, self._update_progress, self._update_progress_text)
        elif self._update_downloaded:
            card.show_update(info)
            card.set_downloaded()
        else:
            card.show_update(info)

    @Slot()
    def _auto_check_update(self) -> None:
        if self._preview or self._update_checking or self._update_downloading:
            return
        self._run_update_check(manual=False)

    @Slot()
    def _manual_check_update(self) -> None:
        if self._update_checking:
            return
        if self._preview:
            self._update_checked_at = time.time()
            self._set_update_status("ok", f"已是最新版本（v{updater.APP_VERSION}，离线预览）")
            self._refresh_settings_ui()
            return
        self._run_update_check(manual=True)

    def _run_update_check(self, manual: bool) -> None:
        self._update_checking = True
        self._set_update_status("checking", "正在检查更新…")
        self._refresh_settings_ui()

        def work() -> None:
            try:
                info = updater.check_latest()
                self.sig_update_result.emit(True, info, "", manual)
            except updater.UpdateError as exc:
                try:
                    self.sig_update_result.emit(False, None, str(exc), manual)
                except RuntimeError:
                    pass
            except Exception as exc:
                log.exception("检查更新异常")
                try:
                    self.sig_update_result.emit(False, None, f"检查更新失败：{exc}", manual)
                except RuntimeError:
                    pass

        threading.Thread(target=work, name="UpdateCheck", daemon=True).start()

    @Slot(bool, object, str, bool)
    def _on_update_result(self, ok: bool, info, error: str, manual: bool) -> None:
        self._update_checking = False
        self._update_checked_at = time.time()
        try:
            self._settings.setValue("update_checked_at", int(self._update_checked_at))
            self._settings.sync()
        except Exception:
            pass
        if not ok:
            self._update_error = str(error or "")
            self._set_update_status("error", f"检查失败：{error}")
            self._refresh_settings_ui()
            if manual:
                self._notify("检查更新", f"检查更新失败：{str(error)[:80]}")
            return

        self._update_error = ""
        if info is None:
            self._update_info = None
            self._update_downloaded = False
            self._set_update_status(
                "idle", f"尚未发布新版本（当前 v{updater.APP_VERSION}）"
            )
            self._refresh_settings_ui()
            if manual:
                self._notify("检查更新", "开发者尚未发布新版本，当前已是最新。")
            return

        ver = str(info.get("version") or "")
        if updater.is_newer(ver, updater.APP_VERSION):
            self._update_info = dict(info)
            self._update_downloaded = False
            log.info("发现新版本 v%s（当前 v%s）", ver, updater.APP_VERSION)
            self._set_update_status(
                "available", f"发现新版本 v{ver}（当前 v{updater.APP_VERSION}）"
            )
            self._refresh_settings_ui()
            if manual:
                self._prompt_update(info)
            else:
                if ver == self._update_skipped:
                    log.info("已暂缓新版本 v%s 的自动提示", ver)
                    return
                if ver != self._update_notified:
                    self._update_notified = ver
                    try:
                        self._settings.setValue("update_notified", ver)
                        self._settings.sync()
                    except Exception:
                        pass
                    self._notify(
                        "发现新版本",
                        f"v{ver} 已发布，点击查看更新内容。",
                        4200,
                    )
                if self.isVisible() and not self._quitting:
                    self._prompt_update(info)
        else:
            self._update_info = None
            self._update_downloaded = False
            self._set_update_status("ok", f"已是最新版本（v{updater.APP_VERSION}）")
            self._refresh_settings_ui()
            if manual:
                self._notify("检查更新", f"当前已是最新版本 v{updater.APP_VERSION}")

    def _prompt_update(self, info: dict) -> None:
        if self._preview:
            return
        ver = str(info.get("version") or "")
        notes = str(info.get("notes") or "").strip()
        if len(notes) > 460:
            notes = notes[:460].rstrip() + "……"
        date = str(info.get("published_at") or "")
        head = f"当前版本 v{updater.APP_VERSION}，最新版本 v{ver}"
        if date:
            head += f"（{date} 发布）"
        body = (
            f"{head}。\n\n"
            f"{notes or '本次更新包含问题修复与体验改进，建议更新到最新版本。'}\n\n"
            "是否现在更新？"
        )
        if info.get("exe_url"):
            buttons = [("later", "暂不更新", False), ("update", "立即更新", True)]
            accent = "#8F7BFF"
        else:
            buttons = [("later", "暂不更新", False), ("page", "打开发布页面", True)]
            accent = "#4E9EFF"
        dlg = self._make_dialog("发现新版本", body, buttons, accent=accent)
        choice = dlg.exec_choice()
        if choice == "update":
            self._switch_page("settings")
            self._start_update_download()
        elif choice == "page":
            self._open_release_page(info)
        elif choice == "later":
            self._dismiss_update()

    @Slot()
    def _dismiss_update(self) -> None:
        info = self._update_info or {}
        ver = str(info.get("version") or "")
        if ver:
            self._update_skipped = ver
            try:
                self._settings.setValue("update_skipped", ver)
                self._settings.sync()
            except Exception:
                pass
        if self._update_downloaded:
            self._set_update_status("available", f"新版本 v{ver} 已下载，可随时重启安装")
        elif ver:
            self._set_update_status("available", f"已暂缓更新到 v{ver}，可随时在设置中更新")
        self._refresh_settings_ui()

    @Slot()
    def _on_update_pill_clicked(self) -> None:
        self._switch_page("settings")

    @Slot()
    def _start_update_download(self) -> None:
        info = self._update_info
        if info is None or self._update_downloading:
            return
        if self._update_downloaded and self._update_download_path:
            self._install_update()
            return
        if not info.get("exe_url") or not updater.is_frozen():
            # 没有安装包资源（仅标签）或源码运行：改为打开发布页面下载
            self._open_release_page(info)
            return
        if self._preview:
            return
        self._update_downloading = True
        self._update_downloaded = False
        self._update_download_path = ""
        self._update_progress = 0.0
        self._update_progress_text = "准备下载…"
        self._set_update_status("downloading", f"正在下载 v{info.get('version')}…")
        self._refresh_settings_ui()

        def work() -> None:
            try:
                def cb(done: int, total: int, pct: float) -> None:
                    if total:
                        text = f"正在下载 {done / 1048576:.1f} / {total / 1048576:.1f} MB"
                    else:
                        text = f"已下载 {done / 1048576:.1f} MB"
                    try:
                        self.sig_update_progress.emit(float(pct), text)
                    except RuntimeError:
                        pass

                path = updater.download_update(info, progress=cb)
                try:
                    self.sig_update_download_done.emit(True, path, "")
                except RuntimeError:
                    pass
            except updater.UpdateError as exc:
                try:
                    self.sig_update_download_done.emit(False, "", str(exc))
                except RuntimeError:
                    pass
            except Exception as exc:
                log.exception("下载更新异常")
                try:
                    self.sig_update_download_done.emit(False, "", f"下载失败：{exc}")
                except RuntimeError:
                    pass

        threading.Thread(target=work, name="UpdateDownload", daemon=True).start()

    @Slot(float, str)
    def _on_update_progress(self, pct: float, text: str) -> None:
        self._update_progress = float(pct)
        self._update_progress_text = str(text or "")
        if self._update_downloading:
            self.update_card.set_downloading(True, self._update_progress, self._update_progress_text)

    @Slot(bool, str, str)
    def _on_update_download_done(self, ok: bool, path: str, error: str) -> None:
        self._update_downloading = False
        ver = str((self._update_info or {}).get("version") or "")
        if not ok:
            self._update_downloaded = False
            self._update_download_path = ""
            self._set_update_status("error", f"下载失败：{error}")
            self._refresh_settings_ui()
            self.update_card.set_download_failed()
            self._notify("更新失败", f"下载新版本失败：{str(error)[:80]}")
            dlg = self._make_dialog(
                "下载失败",
                f"未能下载新版本 v{ver}：\n\n{error}\n\n可稍后重试，或打开发布页面手动下载。",
                [("ok", "知道了", True)],
                accent="#FF6A3D",
            )
            dlg.exec_choice()
            return
        self._update_download_path = path
        self._update_downloaded = True
        self._set_update_status("downloaded", f"v{ver} 已下载完成，等待安装")
        self._refresh_settings_ui()
        dlg = self._make_dialog(
            "更新已下载",
            f"新版本 v{ver} 已下载完成。\n\n"
            "点击「立即重启并更新」后程序会关闭，自动替换为新版本并重新启动；"
            "正在编辑的内容请先保存。",
            [("later", "稍后安装", False), ("install", "立即重启并更新", True)],
            accent="#8F7BFF",
        )
        if dlg.exec_choice() == "install":
            self._install_update()

    def _install_update(self) -> None:
        if self._preview:
            return
        path = self._update_download_path
        ver = str((self._update_info or {}).get("version") or "")
        if not path or not os.path.isfile(path):
            self._update_downloaded = False
            self._set_update_status("error", "更新文件不存在，请重新下载")
            self._refresh_settings_ui()
            return
        ok, msg = updater.launch_update(path)
        if not ok:
            log.error("启动更新失败: %s", msg)
            self._set_update_status("error", f"无法自动安装：{msg}")
            self._refresh_settings_ui()
            dlg = self._make_dialog(
                "无法自动更新",
                f"未能自动替换程序文件：{msg}\n\n"
                "请点「打开发布页面」手动下载新版本并覆盖当前程序。",
                [("ok", "知道了", True), ("page", "打开发布页面", True)],
                accent="#FF6A3D",
            )
            if dlg.exec_choice() == "page":
                self._open_release_page(self._update_info or {})
            return
        log.info("开始自动更新：替换为 v%s（%s）", ver, path)
        self._notify("正在更新", "程序将关闭，随后自动替换为新版本并重新启动。", 2600)
        QTimer.singleShot(300, self.quit_app)

    def _make_changelog_dialog(self) -> ChangelogDialog:
        dlg = ChangelogDialog(self, updater.changelog_entries(), updater.APP_VERSION)
        dlg.layout().activate()
        dlg.adjustSize()
        geo = self.frameGeometry()
        dlg.move(
            geo.center().x() - dlg.width() // 2,
            geo.center().y() - dlg.height() // 2,
        )
        return dlg

    def _show_changelog(self) -> None:
        self._make_changelog_dialog().exec()

    def _open_releases_page(self) -> None:
        if self._preview:
            return
        self._open_url(updater.RELEASES_PAGE)

    def _open_release_page(self, info: dict | None) -> None:
        if self._preview:
            return
        url = str((info or {}).get("page_url") or updater.RELEASES_PAGE)
        self._open_url(url)

    def _open_url(self, url: str) -> None:
        def work() -> None:
            try:
                os.startfile(url)  # noqa: S606
            except Exception:
                try:
                    webbrowser.open(url)
                except Exception:
                    log.exception("打开链接失败: %s", url)

        threading.Thread(target=work, name="OpenUrl", daemon=True).start()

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

    def preview_switch_page(self, name: str) -> None:
        self._switch_page(name)

    def preview_update_ok(self) -> None:
        self._update_checking = False
        self._update_downloading = False
        self._update_info = None
        self._update_downloaded = False
        self._update_checked_at = time.time()
        self._set_update_status("ok", f"已是最新版本（v{updater.APP_VERSION}）")
        self._refresh_settings_ui()

    def preview_update_available(self, info: dict | None = None) -> None:
        self._update_checking = False
        self._update_downloading = False
        self._update_downloaded = False
        self._update_info = dict(
            info
            or {
                "version": "1.4.0",
                "title": "v1.4.0",
                "published_at": "2026-12-30",
                "notes": (
                    "· 新增游戏模式：启动指定游戏时自动切换到独显直连\n"
                    "· 优化自定义风扇曲线，可保存多套预设\n"
                    "· 修复部分机型温度读取偶发失败的问题"
                ),
                "page_url": updater.RELEASES_PAGE,
                "exe_url": "https://example.com/G15PerformanceCenter.exe",
                "exe_name": "G15性能中心.exe",
                "exe_size": 44 * 1024 * 1024,
            }
        )
        self._update_checked_at = time.time()
        self._set_update_status("available", "发现新版本 v1.4.0（当前 v1.3.0）")
        self._refresh_settings_ui()

    def preview_update_downloading(self, pct: float = 0.42, text: str = "") -> None:
        if self._update_info is None:
            return
        self._update_downloading = True
        self._update_progress = float(pct)
        self._update_progress_text = text or "正在下载 18.5 / 44.0 MB"
        self._set_update_status(
            "downloading", f"正在下载 v{self._update_info.get('version')}…"
        )
        self._refresh_settings_ui()
