# -*- coding: utf-8 -*-
"""界面基础组件：全部使用 QPainter 自绘，保证一致的深色玻璃质感。"""
from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QDialog,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from icons import paint_bolt, paint_display_glyph, paint_mode_glyph
from theme import (
    COLOR_BAD,
    COLOR_OK,
    COLOR_WARN,
    MODE_META,
    TEXT,
    TEXT2,
    TEXT3,
    TEXT_SOFT,
    font,
    qcolor,
    temp_color,
)

RADIUS_CARD = 18
RADIUS_WINDOW = 22


def _lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    c = _lerp_color(a, b, t)
    c.setAlpha(255)
    return c


def draw_card(p: QPainter, rect: QRectF, radius: float = RADIUS_CARD) -> None:
    """半透明玻璃卡片底：上亮下暗的白色叠加 + 细描边。"""
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    g.setColorAt(0.0, QColor(255, 255, 255, 17))
    g.setColorAt(1.0, QColor(255, 255, 255, 6))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawPath(path)
    pen = QPen(QColor(255, 255, 255, 22), 1.0)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)


# ────────────────────────────────────────────────────────────────────────
class Surface(QWidget):
    """窗口主体：深色渐变底 + 随模式流动的氛围光。支持拖动窗口。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._a1 = QColor("#3E9BFF")
        self._a2 = QColor("#5FD0FF")
        self._from = (QColor(self._a1), QColor(self._a2))
        self._to = (QColor(self._a1), QColor(self._a2))
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(320)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)

    def set_accent(self, c1: QColor, c2: QColor, animate: bool = True) -> None:
        if not animate:
            self._a1, self._a2 = QColor(c1), QColor(c2)
            self.update()
            return
        self._from = (QColor(self._a1), QColor(self._a2))
        self._to = (QColor(c1), QColor(c2))
        self._anim.stop()
        self._anim.start()

    def _on_anim(self, value) -> None:
        t = float(value)
        self._a1 = _lerp_color(self._from[0], self._to[0], t)
        self._a2 = _lerp_color(self._from[1], self._to[1], t)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r, RADIUS_WINDOW, RADIUS_WINDOW)

        base = QLinearGradient(r.topLeft(), r.bottomRight())
        base.setColorAt(0.0, QColor("#0F141F"))
        base.setColorAt(0.5, QColor("#0B1018"))
        base.setColorAt(1.0, QColor("#090C12"))
        p.fillPath(path, base)

        p.save()
        p.setClipPath(path)
        # 右上主光
        rg = QRadialGradient(QPointF(r.width() - 40, -70), 560)
        c = QColor(self._a1)
        c.setAlpha(72)
        rg.setColorAt(0.0, c)
        c0 = QColor(self._a1)
        c0.setAlpha(0)
        rg.setColorAt(1.0, c0)
        p.fillRect(r, rg)
        # 左下辅光
        rg2 = QRadialGradient(QPointF(60, r.height() + 80), 520)
        c = QColor(self._a2)
        c.setAlpha(30)
        rg2.setColorAt(0.0, c)
        c0 = QColor(self._a2)
        c0.setAlpha(0)
        rg2.setColorAt(1.0, c0)
        p.fillRect(r, rg2)
        p.restore()

        pen = QPen(QColor(255, 255, 255, 24), 1.0)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS_WINDOW, RADIUS_WINDOW)
        p.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)


# ────────────────────────────────────────────────────────────────────────
class Card(QWidget):
    """带玻璃底板的卡片基类。"""

    def __init__(self, parent: QWidget | None = None, radius: float = RADIUS_CARD) -> None:
        super().__init__(parent)
        self._radius = radius

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        draw_card(p, QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self._radius)
        p.end()


# ────────────────────────────────────────────────────────────────────────
class HeroCard(Card):
    """左侧主卡片：当前模式 + 描述 + G 键提示 + 连接状态。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(230)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(0)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.lbl_cap = QLabel("当前模式")
        self.lbl_cap.setFont(font(12, 600, spacing=2.0))
        self.lbl_cap.setStyleSheet(f"color: {TEXT3};")
        self.lbl_status = QLabel("")
        self.lbl_status.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.lbl_cap)
        top.addStretch(1)
        top.addWidget(self.lbl_status)
        v.addLayout(top)
        v.addSpacing(12)

        self.lbl_mode = QLabel("平衡模式")
        self.lbl_mode.setFont(font(40, 700))
        self.lbl_mode.setStyleSheet(f"color: {TEXT};")
        v.addWidget(self.lbl_mode)
        v.addSpacing(4)

        self.lbl_desc = QLabel("")
        self.lbl_desc.setFont(font(13))
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setStyleSheet(f"color: {TEXT2};")
        self.lbl_desc.setMinimumHeight(42)
        self.lbl_desc.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        v.addWidget(self.lbl_desc)
        v.addStretch(1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.keycap = QLabel("G")
        self.keycap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.keycap.setFixedSize(24, 24)
        self.keycap.setFont(font(12, 700, numeric=True))
        self.keycap.setStyleSheet(
            "color: #EAF1FB;"
            " background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #303E56, stop:1 #1D2738);"
            " border: 1px solid #41526F; border-bottom: 2px solid #2A3650; border-radius: 6px;"
        )
        self.lbl_hint = QLabel("")
        self.lbl_hint.setFont(font(12))
        self.lbl_hint.setStyleSheet(f"color: {TEXT3};")
        bottom.addWidget(self.keycap)
        bottom.addWidget(self.lbl_hint)
        bottom.addStretch(1)
        v.addLayout(bottom)

        self._accent = QColor("#3E9BFF")
        self.set_status("busy", "正在连接硬件…")

    def set_accent(self, color: QColor) -> None:
        self._accent = QColor(color)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        draw_card(p, QRectF(0.5, 0.5, w - 1.0, h - 1.0), RADIUS_CARD)
        # 右下角的大号闪电水印，增强模式氛围
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), RADIUS_CARD - 1.0, RADIUS_CARD - 1.0)
        p.save()
        p.setClipPath(clip)
        p.translate(w - 66.0, h - 64.0)
        p.rotate(-14.0)
        col = QColor(self._accent)
        col.setAlpha(26)
        paint_bolt(p, QRectF(-58.0, -72.0, 116.0, 144.0), col)
        p.restore()
        p.end()

    def set_status(self, kind: str, text: str) -> None:
        color = {"ok": COLOR_OK, "busy": COLOR_WARN, "err": COLOR_BAD}.get(kind, TEXT3)
        self.lbl_status.setText(
            f'<span style="color:{color}; font-size:12px;">●</span>'
            f'&nbsp;<span style="color:{TEXT2}; font-size:11px;">{text}</span>'
        )

    def set_mode(self, key: str) -> None:
        meta = MODE_META[key]
        self.lbl_mode.setText(meta["name"])
        self.lbl_desc.setText(meta["desc"])

    def set_hint(self, text: str) -> None:
        self.lbl_hint.setText(text)


# ────────────────────────────────────────────────────────────────────────
class GaugeCard(Card):
    """CPU / GPU 温度环形仪表 + 风扇转速。"""

    def __init__(
        self,
        role: str,
        title: str,
        subtitle: str,
        parent: QWidget | None = None,
        width: int = 236,
        min_height: int = 230,
    ) -> None:
        super().__init__(parent)
        self._role = role
        self._title = title
        self._subtitle = subtitle
        self._cur: float | None = None      # 动画显示中的温度
        self._target: int | None = None     # 真实温度（用于取色）
        self._rpm: int | None = None
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(300)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.setFixedWidth(width)
        self.setMinimumHeight(min_height)
        self.setToolTip("实时温度与风扇转速（数据来自 BIOS 散热接口）")

    def set_values(self, temp, rpm) -> None:
        self._rpm = rpm
        if temp is None:
            self._anim.stop()
            self._cur = None
            self._target = None
            self.update()
            return
        temp = float(temp)
        start = self._cur if self._cur is not None else temp
        self._target = int(round(temp))
        if self._cur is not None and abs(self._cur - temp) < 0.05:
            self._cur = temp
            self.update()
            return
        self._anim.stop()
        self._anim.setStartValue(float(start))
        self._anim.setEndValue(float(temp))
        self._anim.start()

    def _on_anim(self, value) -> None:
        self._cur = float(value)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        draw_card(p, QRectF(0.5, 0.5, w - 1.0, h - 1.0), RADIUS_CARD)

        # 标题行
        p.setFont(font(13, 700, numeric=True, spacing=1.6))
        p.setPen(QColor("#DCE7F5"))
        p.drawText(
            QRectF(20, 14, 100, 22),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._title,
        )
        p.setFont(font(11, 500))
        p.setPen(QColor(TEXT3))
        p.drawText(
            QRectF(w - 130, 14, 110, 22),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            self._subtitle,
        )

        # 环形仪表
        cx = w / 2.0
        cy = 104.0
        radius = 50.0
        thickness = 9.0
        arc_rect = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
        start_deg = 225
        sweep_deg = -270

        track_pen = QPen(QColor(255, 255, 255, 20), thickness)
        track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(track_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(arc_rect, start_deg * 16, sweep_deg * 16)

        temp = self._cur
        if temp is not None:
            frac = max(0.0, min(1.0, temp / 100.0))
            if frac > 0.0:
                col = temp_color(self._role, self._target)
                glow = QColor(col)
                glow.setAlpha(44)
                glow_pen = QPen(glow, thickness + 9)
                glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(glow_pen)
                p.drawArc(arc_rect, start_deg * 16, int(sweep_deg * 16 * frac))
                pen = QPen(col, thickness)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawArc(arc_rect, start_deg * 16, int(sweep_deg * 16 * frac))

            num = str(int(round(temp)))
            f_num = font(40, 700, numeric=True)
            f_unit = font(13, 600, numeric=True)
            fmn = QFontMetricsF(f_num)
            fmu = QFontMetricsF(f_unit)
            w_num = fmn.horizontalAdvance(num)
            w_unit = fmu.horizontalAdvance("°C")
            total = w_num + 4 + w_unit
            x0 = cx - total / 2.0
            baseline = cy + (fmn.ascent() - fmn.descent()) / 2.0 - 1.0
            p.setFont(f_num)
            p.setPen(QColor(TEXT))
            p.drawText(QPointF(x0, baseline), num)
            p.setFont(f_unit)
            p.setPen(QColor(TEXT2))
            p.drawText(QPointF(x0 + w_num + 4, baseline - 1.0), "°C")
        else:
            f_dash = font(32, 600, numeric=True)
            p.setFont(f_dash)
            p.setPen(QColor("#55677F"))
            p.drawText(
                QRectF(cx - 40, cy - 24, 80, 48),
                Qt.AlignmentFlag.AlignCenter,
                "—",
            )

        # 风扇转速
        rpm_text = f"{self._rpm:,}" if self._rpm is not None else "—"
        segs = [
            ("风扇", font(11, 500), QColor(TEXT3), 0.0),
            (rpm_text, font(17, 700, numeric=True), QColor("#E9F1FB"), 5.0),
            ("RPM", font(11, 600, numeric=True), QColor(TEXT2), 5.0),
        ]
        widths = [QFontMetricsF(f).horizontalAdvance(t) for t, f, _, _ in segs]
        total = sum(widths) + sum(gap for _, _, _, gap in segs)
        x = cx - total / 2.0
        base_y = h - 24.0
        for (text, f, col, gap), wd in zip(segs, widths):
            x += gap
            p.setFont(f)
            p.setPen(col)
            p.drawText(QPointF(x, base_y), text)
            x += wd
        p.end()


# ────────────────────────────────────────────────────────────────────────
class ModeCard(QWidget):
    """模式选择卡片。"""

    clicked = Signal(str)

    def __init__(self, key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        meta = MODE_META[key]
        self._name = meta["name"]
        self._desc = meta["card"]
        self._a1 = QColor(meta["grad"][0])
        self._a2 = QColor(meta["grad"][1])
        self._selected = False
        self._hover = False
        self._pressed = False
        self._available = True
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(122)
        self.setMinimumWidth(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(meta["desc"])
        self.setAccessibleName(self._name)

    # ---- 状态 ----
    def set_selected(self, selected: bool) -> None:
        if self._selected != selected:
            self._selected = bool(selected)
            self.update()

    def set_available(self, available: bool) -> None:
        if self._available != available:
            self._available = bool(available)
            self._hover = False
            self._pressed = False
            self.setCursor(
                Qt.CursorShape.PointingHandCursor
                if available
                else Qt.CursorShape.ArrowCursor
            )
            self.update()

    def is_available(self) -> bool:
        return self._available

    # ---- 事件 ----
    def enterEvent(self, event) -> None:  # noqa: N802
        if self._available:
            self._hover = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._available:
            self._pressed = True
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            was = self._pressed
            self._pressed = False
            self.update()
            if was and self._available and self.rect().contains(event.position().toPoint()):
                self.clicked.emit(self.key)
                event.accept()
                return
        super().mouseReleaseEvent(event)

    # ---- 绘制 ----
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = QRectF(2.0, 2.0, w - 4.0, h - 4.0)
        rad = 15.0
        a1, a2 = self._a1, self._a2
        p.setOpacity(1.0 if self._available else 0.38)

        if self._selected:
            # 外发光
            for i, alpha in ((1, 30), (2, 14)):
                glow = QColor(a1)
                glow.setAlpha(alpha)
                pen = QPen(glow, 2.4)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r.adjusted(-i * 0.8, -i * 0.8, i * 0.8, i * 0.8), rad + i, rad + i)

            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0.0, QColor(a1.red(), a1.green(), a1.blue(), 70))
            g.setColorAt(1.0, QColor(a2.red(), a2.green(), a2.blue(), 18))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(r, rad, rad)
            border = QColor(a1)
            border.setAlpha(225)
            pen = QPen(border, 1.4)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, rad, rad)
        else:
            top_a, bot_a, border_a = (26, 12, 44) if self._hover else (15, 7, 22)
            if self._pressed:
                top_a, bot_a, border_a = 10, 5, 18
            g = QLinearGradient(r.topLeft(), r.bottomLeft())
            g.setColorAt(0.0, QColor(255, 255, 255, top_a))
            g.setColorAt(1.0, QColor(255, 255, 255, bot_a))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(r, rad, rad)
            p.setPen(QPen(QColor(255, 255, 255, border_a), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, rad, rad)

        # 图标底块
        tile = QRectF(18.0, 18.0, 42.0, 42.0)
        base = QColor("#19212E")
        tile_bg = _mix(base, a1, 0.36 if self._selected else (0.24 if self._hover else 0.19))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(tile_bg)
        p.drawRoundedRect(tile, 12.0, 12.0)
        glyph_rect = tile.adjusted(10.0, 10.0, -10.0, -10.0)
        if self._selected:
            glyph_col = _mix(a1, QColor("#FFFFFF"), 0.62)
        else:
            glyph_col = _mix(a1, QColor("#C9D6E8"), 0.22)
        paint_mode_glyph(p, self.key, glyph_rect, glyph_col, tile_bg)

        # 标题
        p.setFont(font(16, 600))
        p.setPen(QColor("#FFFFFF") if self._selected else QColor("#DDE7F3"))
        p.drawText(
            QRectF(70.0, 19.0, w - 70.0 - 46.0, 22.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._name,
        )
        # 描述
        p.setFont(font(12))
        p.setPen(QColor("#C1D0E2") if self._selected else QColor("#8597AF"))
        p.drawText(
            QRectF(20.0, 71.0, w - 40.0, 44.0),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
            self._desc,
        )
        # 右上角勾选圈
        cx, cy, cr = w - 28.0, 28.0, 9.0
        if self._selected:
            gg = QLinearGradient(cx - cr, cy - cr, cx + cr, cy + cr)
            gg.setColorAt(0.0, a1)
            gg.setColorAt(1.0, a2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(gg)
            p.drawEllipse(QPointF(cx, cy), cr, cr)
            pen = QPen(QColor("#FFFFFF"), 1.9)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            path.moveTo(cx - 4.2, cy + 0.2)
            path.lineTo(cx - 1.2, cy + 3.2)
            path.lineTo(cx + 4.4, cy - 3.0)
            p.drawPath(path)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 60 if self._hover else 30), 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), cr, cr)
        p.end()


# ────────────────────────────────────────────────────────────────────────
class FanSlider(QWidget):
    """自绘风扇滑块：标题 + 百分比 + 渐变轨道 + 圆角旋钮。"""

    valueChanged = Signal(int)
    committed = Signal(int)

    TRACK_Y = 42.0
    TRACK_H = 6.0
    PAD_X = 9.0

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._title = title
        self._value = 50
        self._active = True
        self._accent = (QColor("#9B7BFF"), QColor("#5EC8FF"))
        self._dragging = False
        self._hover = False
        self.setMinimumHeight(58)
        self.setMinimumWidth(160)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._update_tooltip()

    def _update_tooltip(self) -> None:
        if self._active:
            self.setToolTip("拖动、点击或滚轮调节风扇转速百分比；转速过低时 BIOS 会自动接管保护。")
        else:
            self.setToolTip("切换到「自定义」模式后可手动调节风扇转速。")

    # ---- 接口 ----
    def value(self) -> int:
        return self._value

    def set_value(self, value: int, emit: bool = False) -> None:
        v = max(0, min(100, int(value)))
        if v == self._value:
            return
        self._value = v
        self.update()
        if emit:
            self.valueChanged.emit(v)

    def set_active(self, active: bool) -> None:
        if self._active != active:
            self._active = bool(active)
            self._dragging = False
            self.setCursor(
                Qt.CursorShape.PointingHandCursor
                if active
                else Qt.CursorShape.ArrowCursor
            )
            self._update_tooltip()
            self.update()

    def set_accent(self, c1: QColor, c2: QColor) -> None:
        self._accent = (QColor(c1), QColor(c2))
        self.update()

    # ---- 几何 ----
    def _x_for(self, value: int) -> float:
        x0 = self.PAD_X
        x1 = max(x0 + 1.0, self.width() - self.PAD_X)
        return x0 + (x1 - x0) * (value / 100.0)

    def _value_for_x(self, x: float) -> int:
        x0 = self.PAD_X
        x1 = max(x0 + 1.0, self.width() - self.PAD_X)
        t = (min(x1, max(x0, x)) - x0) / (x1 - x0)
        return int(round(t * 100.0))

    def _apply_x(self, x: float) -> None:
        v = self._value_for_x(x)
        if v != self._value:
            self._value = v
            self.update()
            self.valueChanged.emit(v)

    # ---- 事件 ----
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            if self._active and event.position().y() >= 20.0:
                self._dragging = True
                self._apply_x(event.position().x())
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            self._apply_x(event.position().x())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._apply_x(event.position().x())
            self.update()
            self.committed.emit(self._value)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self._active:
            event.ignore()
            return
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return
        step = 2 if delta > 0 else -2
        v = max(0, min(100, self._value + step))
        if v != self._value:
            self._value = v
            self.update()
            self.valueChanged.emit(v)
            self.committed.emit(v)
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if self._active and event.key() in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Down,
            Qt.Key.Key_Up,
        ):
            step = 2 if event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Up) else -2
            v = max(0, min(100, self._value + step))
            if v != self._value:
                self._value = v
                self.update()
                self.valueChanged.emit(v)
                self.committed.emit(v)
            event.accept()
            return
        super().keyPressEvent(event)

    # ---- 绘制 ----
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        active = self._active

        # 标题与数值
        p.setFont(font(12, 500))
        p.setPen(QColor(TEXT2) if active else QColor("#4E5E75"))
        p.drawText(
            QRectF(0.0, 0.0, w - 70.0, 20.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._title,
        )
        p.setFont(font(17, 700, numeric=True))
        p.setPen(QColor("#EEF4FC") if active else QColor("#4E5E75"))
        p.drawText(
            QRectF(w - 82.0, 0.0, 82.0, 22.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{self._value}%",
        )

        # 轨道
        x0 = self.PAD_X
        x1 = max(x0 + 1.0, w - self.PAD_X)
        ty = self.TRACK_Y
        th = self.TRACK_H
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 18 if active else 9))
        p.drawRoundedRect(QRectF(x0, ty - th / 2.0, x1 - x0, th), th / 2.0, th / 2.0)

        kx = self._x_for(self._value)
        if kx > x0 + 1.5:
            g = QLinearGradient(x0, 0.0, kx, 0.0)
            if active:
                g.setColorAt(0.0, self._accent[0])
                g.setColorAt(1.0, self._accent[1])
            else:
                g.setColorAt(0.0, QColor("#39445C"))
                g.setColorAt(1.0, QColor("#39445C"))
            p.setBrush(g)
            p.drawRoundedRect(QRectF(x0, ty - th / 2.0, kx - x0, th), th / 2.0, th / 2.0)

        # 旋钮
        r = 9.0
        if active and (self._hover or self._dragging):
            halo = QColor(self._accent[1])
            halo.setAlpha(50)
            p.setBrush(halo)
            p.drawEllipse(QPointF(kx, ty), r + 5.0, r + 5.0)
        p.setBrush(QColor("#FFFFFF") if active else QColor("#5B6C86"))
        p.drawEllipse(QPointF(kx, ty), r, r)
        if active:
            p.setBrush(self._accent[1])
            p.drawEllipse(QPointF(kx, ty), 3.4, 3.4)
        p.end()


# ────────────────────────────────────────────────────────────────────────
class FanPanel(Card):
    """底部风扇面板：标题 + 提示 + 两个滑块。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(104)
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 12, 22, 12)
        v.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.lbl_title = QLabel("风扇转速")
        self.lbl_title.setFont(font(12, 600, spacing=1.4))
        self.lbl_title.setStyleSheet(f"color: {TEXT_SOFT};")
        self.lbl_hint = QLabel("")
        self.lbl_hint.setFont(font(11))
        self.lbl_hint.setStyleSheet(f"color: {TEXT3};")
        head.addWidget(self.lbl_title)
        head.addStretch(1)
        head.addWidget(self.lbl_hint)
        v.addLayout(head)
        v.addSpacing(4)

        row = QHBoxLayout()
        row.setSpacing(32)
        self.slider_gpu = FanSlider("GPU 风扇")
        self.slider_cpu = FanSlider("CPU 风扇")
        row.addWidget(self.slider_gpu, 1)
        row.addWidget(self.slider_cpu, 1)
        v.addLayout(row)

    def set_mode(self, key: str) -> None:
        active = key == "custom"
        self.slider_gpu.set_active(active)
        self.slider_cpu.set_active(active)
        if active:
            self.lbl_hint.setText("拖动滑块调节转速 · 过低时 BIOS 会自动接管保护")
        else:
            self.lbl_hint.setText("切换到「自定义」后可手动调节风扇转速")


# ────────────────────────────────────────────────────────────────────────
class PillSwitch(QWidget):
    """文字标签 + 滑动开关。"""

    toggled = Signal(bool)

    def __init__(
        self,
        text: str,
        checked: bool = False,
        accent: str = "#4E9EFF",
        parent: QWidget | None = None,
        tooltip: str = "",
    ) -> None:
        super().__init__(parent)
        self._text = text
        self._checked = bool(checked)
        self._hover = False
        self._pressed = False
        self._accent = QColor(accent)
        self._pos = 1.0 if checked else 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self._font = font(12, 500)
        fm = QFontMetricsF(self._font)
        self._text_w = int(fm.horizontalAdvance(text)) + 1
        self._track_w = 36.0
        self._track_h = 20.0
        self._gap = 9.0
        self.setFixedSize(int(self._text_w + self._gap + self._track_w) + 2, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tooltip:
            self.setToolTip(tooltip)

    def is_checked(self) -> bool:
        return self._checked

    def set_checked(self, checked: bool, emit: bool = False) -> None:
        checked = bool(checked)
        if checked == self._checked:
            return
        self._checked = checked
        self._animate_to(1.0 if checked else 0.0)
        if emit:
            self.toggled.emit(checked)

    def _animate_to(self, target: float) -> None:
        self._anim.stop()
        self._anim.setStartValue(float(self._pos))
        self._anim.setEndValue(float(target))
        self._anim.start()
        self.update()

    def _on_anim(self, value) -> None:
        self._pos = float(value)
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # 必须显式接收按下事件，否则会冒泡给父级（触发窗口拖动），导致开关点不动
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            was = self._pressed
            self._pressed = False
            if was and self.rect().contains(event.position().toPoint()):
                self.set_checked(not self._checked, emit=True)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        h = float(self.height())
        # 文字
        if self._checked:
            col = QColor("#C8D6E8")
        else:
            col = QColor("#8C9EB6") if self._hover else QColor("#7B8DA6")
        p.setFont(self._font)
        p.setPen(col)
        p.drawText(
            QRectF(0.0, 0.0, float(self._text_w) + 2.0, h),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._text,
        )
        # 开关轨道
        tx = float(self.width()) - self._track_w - 1.0
        ty = (h - self._track_h) / 2.0
        track = QRectF(tx, ty, self._track_w, self._track_h)
        if self._checked:
            g = QLinearGradient(track.topLeft(), track.topRight())
            g.setColorAt(0.0, self._accent)
            light = _mix(self._accent, QColor("#FFFFFF"), 0.28)
            g.setColorAt(1.0, light)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
            p.setBrush(QColor(255, 255, 255, 18 if not self._hover else 30))
        p.drawRoundedRect(track, self._track_h / 2.0, self._track_h / 2.0)
        # 旋钮
        kr = 7.0
        kx = tx + 10.0 + self._pos * (self._track_w - 20.0)
        ky = h / 2.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF") if self._checked else QColor("#B9C6D9"))
        p.drawEllipse(QPointF(kx, ky), kr, kr)
        p.end()


# ────────────────────────────────────────────────────────────────────────
class WinButton(QAbstractButton):
    """标题栏窗口按钮（最小化到托盘 / 关闭）。"""

    def __init__(self, kind: str, tooltip: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._kind = kind
        self._hover = False
        self._down = False
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._down = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._down = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._down = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        if self._hover:
            if self._kind == "close":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#E5484D") if not self._down else QColor("#C93B40"))
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, 26 if not self._down else 16))
            p.drawRoundedRect(r, 10.0, 10.0)
        cx, cy = w / 2.0, h / 2.0
        if self._hover and self._kind == "close":
            col = QColor("#FFFFFF")
        else:
            col = QColor("#AFC0D6") if not self._hover else QColor("#E8F0FA")
        pen = QPen(col, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        if self._kind == "close":
            d = 4.6
            p.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
            p.drawLine(QPointF(cx - d, cy + d), QPointF(cx + d, cy - d))
        else:
            d = 5.6
            p.drawLine(QPointF(cx - d, cy), QPointF(cx + d, cy))
        p.end()


class LinkButton(QAbstractButton):
    """低调的文字按钮（退出程序）。"""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = text
        self._hover = False
        self._font = font(12, 500)
        fm = QFontMetricsF(self._font)
        self.setFixedSize(int(fm.horizontalAdvance(text)) + 16, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setFont(self._font)
        p.setPen(QColor("#FF8F8F") if self._hover else QColor("#75879F"))
        p.drawText(
            QRectF(self.rect()),
            Qt.AlignmentFlag.AlignCenter,
            self._text,
        )
        p.end()


# ────────────────────────────────────────────────────────────────────────
class TextLink(QAbstractButton):
    """低调的文字链接按钮（用于打开 NVIDIA 显示设置等次要入口）。"""

    def __init__(
        self,
        text: str,
        color: str = "#7C8FA9",
        hover: str = "#9CC8FF",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._text = text
        self._color = QColor(color)
        self._hover_color = QColor(hover)
        self._hover = False
        self._font = font(11, 500)
        fm = QFontMetricsF(self._font)
        self.setFixedSize(int(fm.horizontalAdvance(text)) + 12, 18)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setFont(self._font)
        p.setPen(self._hover_color if self._hover else self._color)
        p.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, self._text)
        p.end()


# ────────────────────────────────────────────────────────────────────────
class SegmentedToggle(QWidget):
    """两段式拨动选择（混合输出 / 独显直连）。点击只发信号，由外部确认后再改值。"""

    chosen = Signal(str)

    def __init__(
        self,
        options: list[tuple[str, str]],
        parent: QWidget | None = None,
        accent: tuple[str, str] = ("#4E9EFF", "#5FD0FF"),
    ) -> None:
        super().__init__(parent)
        self._options = [(str(k), str(v)) for k, v in options]
        self._keys = [k for k, _ in self._options]
        self._seg_w = 88.0
        self._pad = 2.0
        self._value: str | None = None
        self._enabled = True
        self._hover_idx = -1
        self._pressed_idx = -1
        self._accent = (QColor(accent[0]), QColor(accent[1]))
        self._pos = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(170)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.setFixedSize(int(self._seg_w * len(self._options) + self._pad * 2), 32)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    # ---- 接口 ----
    def value(self) -> str | None:
        return self._value

    def is_enabled(self) -> bool:
        return self._enabled

    def set_value(self, key: str | None, animate: bool = True) -> None:
        if key not in self._keys:
            key = None
        if key == self._value:
            return
        self._value = key
        if key is None:
            self.update()
            return
        target = float(self._keys.index(key))
        if not animate:
            self._anim.stop()
            self._pos = target
            self.update()
            return
        self._anim.stop()
        self._anim.setStartValue(float(self._pos))
        self._anim.setEndValue(target)
        self._anim.start()
        self.update()

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._enabled == enabled:
            return
        self._enabled = enabled
        self._hover_idx = -1
        self._pressed_idx = -1
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if enabled
            else Qt.CursorShape.ArrowCursor
        )
        self.update()

    def set_accent(self, c1: QColor, c2: QColor) -> None:
        self._accent = (QColor(c1), QColor(c2))
        self.update()

    # ---- 内部 ----
    def _on_anim(self, value) -> None:
        self._pos = float(value)
        self.update()

    def _index_at(self, x: float) -> int:
        seg = (float(self.width()) - self._pad * 2) / max(1, len(self._keys))
        idx = int((x - self._pad) // seg)
        return max(0, min(len(self._keys) - 1, idx))

    # ---- 事件 ----
    def mousePressEvent(self, event) -> None:  # noqa: N802
        # 显式接收，避免冒泡到窗口拖动
        if event.button() == Qt.MouseButton.LeftButton:
            if self._enabled:
                self._pressed_idx = self._index_at(event.position().x())
            event.accept()
            self.update()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            idx = self._pressed_idx
            self._pressed_idx = -1
            self.update()
            if (
                idx >= 0
                and self._enabled
                and idx == self._index_at(event.position().x())
                and self.rect().contains(event.position().toPoint())
            ):
                key = self._keys[idx]
                if key != self._value:
                    self.chosen.emit(key)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._enabled:
            idx = self._index_at(event.position().x())
            if idx != self._hover_idx:
                self._hover_idx = idx
                self.update()
        super().mouseMoveEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        if self._enabled:
            self._hover_idx = self._index_at(event.position().x())
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        super().leaveEvent(event)

    # ---- 绘制 ----
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        track = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        p.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
        p.setBrush(QColor(255, 255, 255, 15))
        p.drawRoundedRect(track, 15.0, 15.0)

        n = max(1, len(self._keys))
        seg = (w - self._pad * 2) / n
        p.setOpacity(1.0 if self._enabled else 0.55)
        if self._value is not None:
            x = self._pad + seg * self._pos
            thumb = QRectF(x + 1.0, self._pad + 1.0, seg - 2.0, h - self._pad * 2 - 2.0)
            g = QLinearGradient(thumb.topLeft(), thumb.bottomRight())
            g.setColorAt(0.0, self._accent[0])
            g.setColorAt(1.0, self._accent[1])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(thumb, 13.0, 13.0)

        p.setFont(font(12, 600))
        pos = float(self._pos) if self._value is not None else -10.0
        for i, (key, label) in enumerate(self._options):
            rect = QRectF(self._pad + seg * i + 4.0, 0.0, seg - 8.0, h)
            if not self._enabled:
                col = QColor("#C4D0E0") if key == self._value else QColor("#62728A")
            else:
                if i == self._pressed_idx:
                    base = QColor("#EAF3FF")
                elif i == self._hover_idx:
                    base = QColor("#C9D8EC")
                else:
                    base = QColor("#8FA3BC")
                # 随滑块位置在“未选中色 → 纯白”之间平滑过渡，避免动画途中文字闪烁
                t = max(0.0, 1.0 - abs(pos - float(i)))
                col = _lerp_color(base, QColor("#FFFFFF"), t)
            p.setPen(col)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        p.end()


# ────────────────────────────────────────────────────────────────────────
class _GlyphTile(QWidget):
    """卡片左侧的图标底块（圆角渐变 + 矢量图标）。"""

    def __init__(
        self,
        kind: str = "display",
        accent: tuple[str, str] = ("#4E9EFF", "#5FD0FF"),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._kind = kind
        self._accent = (QColor(accent[0]), QColor(accent[1]))
        self.setFixedSize(42, 42)

    def set_accent(self, c1: QColor, c2: QColor) -> None:
        self._accent = (QColor(c1), QColor(c2))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        a1, a2 = self._accent
        tile = _mix(QColor("#19212E"), a1, 0.30)
        p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
        p.setBrush(tile)
        p.drawRoundedRect(QRectF(0.5, 0.5, 41.0, 41.0), 12.0, 12.0)
        glyph_col = _mix(a1, QColor("#FFFFFF"), 0.62)
        paint_display_glyph(p, QRectF(8.0, 8.0, 26.0, 26.0), glyph_col, tile)
        p.end()


# ────────────────────────────────────────────────────────────────────────
class DisplayPanel(Card):
    """显示输出面板：当前输出方式 + 混合/独显切换开关 + NVIDIA 设置入口。"""

    chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._busy = False
        self._can_switch = False
        self._accent = (QColor("#4E9EFF"), QColor("#5FD0FF"))
        self.setFixedHeight(76)

        h = QHBoxLayout(self)
        h.setContentsMargins(20, 10, 16, 10)
        h.setSpacing(14)

        self._tile = _GlyphTile("display", ("#4E9EFF", "#5FD0FF"))
        h.addWidget(self._tile, 0, Qt.AlignmentFlag.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.lbl_title = QLabel("显示输出")
        self.lbl_title.setFont(font(12, 600, spacing=1.4))
        self.lbl_title.setStyleSheet(f"color: {TEXT_SOFT};")
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(9)
        self.lbl_mode = QLabel("正在读取…")
        self.lbl_mode.setFont(font(17, 700))
        self.lbl_mode.setStyleSheet("color: #F0F6FE;")
        self.lbl_hint = QLabel("")
        self.lbl_hint.setFont(font(11))
        self.lbl_hint.setStyleSheet(f"color: {TEXT3};")
        row.addWidget(self.lbl_mode)
        row.addWidget(self.lbl_hint, 0, Qt.AlignmentFlag.AlignBottom)
        row.addStretch(1)
        col.addWidget(self.lbl_title)
        col.addSpacing(2)
        col.addLayout(row)
        h.addLayout(col, 1)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(2)
        self.toggle = SegmentedToggle(
            [("hybrid", "混合输出"), ("dgpu", "独显直连")],
            accent=("#4E9EFF", "#5FD0FF"),
        )
        self.toggle.chosen.connect(self._on_toggle_chosen)
        right.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignRight)
        self.link = TextLink("NVIDIA 显示设置")
        right.addWidget(self.link, 0, Qt.AlignmentFlag.AlignRight)
        h.addLayout(right)

        self.setToolTip(
            "显示输出：决定内屏由核显（混合输出）还是独显（独显直连）驱动。\n"
            "· 由 BIOS 的 Enable Hybrid Graphics / Advanced Optimus 决定是否允许混合输出；\n"
            "· 开启混合输出并重启后，可在本机热切换（无需重启）；\n"
            "· 也可点右下「NVIDIA 显示设置」在 NVIDIA 控制面板 → 3D 设置 → 管理显示模式 中切换。"
        )

    # ---- 接口 ----
    def set_accent(self, c1: QColor, c2: QColor) -> None:
        self._accent = (QColor(c1), QColor(c2))
        self._tile.set_accent(c1, c2)
        self.toggle.set_accent(c1, c2)
        self.update()

    def set_state(
        self,
        effective: str | None,
        name: str,
        hint: str,
        can_switch: bool = False,
        busy: bool = False,
    ) -> None:
        self._busy = bool(busy)
        self._can_switch = bool(can_switch)
        self.lbl_mode.setText(name)
        self.lbl_hint.setText(hint)
        if effective in ("hybrid", "dgpu"):
            self.toggle.set_value(effective, animate=True)
        else:
            self.toggle.set_value(None)
        self.toggle.set_enabled(self._can_switch and not self._busy)

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.toggle.set_enabled(self._can_switch and not self._busy)
        if self._busy:
            self.lbl_hint.setText("正在切换，请稍候…")

    def _on_toggle_chosen(self, key: str) -> None:
        if self._busy or not self._can_switch:
            return
        self.chosen.emit(key)


# ────────────────────────────────────────────────────────────────────────
class DialogButton(QAbstractButton):
    """弹窗按钮：普通（浅描边）/ 主要（主题渐变）。"""

    def __init__(
        self,
        text: str,
        primary: bool = False,
        accent: str = "#4E9EFF",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._text = text
        self._primary = primary
        self._accent = QColor(accent)
        self._hover = False
        self._font = font(12, 600 if primary else 500)
        fm = QFontMetricsF(self._font)
        self.setFixedSize(max(76, int(fm.horizontalAdvance(text)) + 34), 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        r = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        if self._primary:
            c1 = self._accent
            if self._hover:
                c1 = _mix(c1, QColor("#FFFFFF"), 0.16)
            c2 = _mix(self._accent, QColor("#FFFFFF"), 0.34)
            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0.0, c1)
            g.setColorAt(1.0, c2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(r, 10.0, 10.0)
            p.setPen(QColor("#FFFFFF"))
        else:
            p.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
            p.setBrush(QColor(255, 255, 255, 26 if self._hover else 14))
            p.drawRoundedRect(r, 10.0, 10.0)
            p.setPen(QColor("#D6E2F2") if self._hover else QColor("#B7C6DA"))
        p.setFont(self._font)
        p.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, self._text)
        p.end()


class _DialogCard(QWidget):
    """弹窗卡片底：深色渐变 + 细描边。"""

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(r, 18.0, 18.0)
        g = QLinearGradient(0.0, 0.0, 0.0, float(self.height()))
        g.setColorAt(0.0, QColor("#18212F"))
        g.setColorAt(1.0, QColor("#0E141D"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawPath(path)
        p.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.end()


class ChoiceDialog(QDialog):
    """自绘圆角弹窗：标题 + 多行说明 + 若干按钮，返回被点击按钮的 key。"""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        body: str,
        buttons: list[tuple[str, str, bool]],
        accent: str = "#4E9EFF",
        width: int = 450,
    ) -> None:
        super().__init__(parent)
        self.choice: str | None = None
        self.setWindowFlags(
            Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setWindowTitle(title)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 18)
        card = _DialogCard(self)
        outer.addWidget(card)
        self._card = card

        v = QVBoxLayout(card)
        v.setContentsMargins(26, 22, 26, 20)
        v.setSpacing(0)

        lbl_title = QLabel(title)
        lbl_title.setFont(font(16, 600))
        lbl_title.setStyleSheet("color: #F2F7FE;")
        v.addWidget(lbl_title)
        v.addSpacing(10)

        lbl_body = QLabel(body)
        lbl_body.setFont(font(12))
        lbl_body.setWordWrap(True)
        lbl_body.setStyleSheet("color: #A9B8CD;")
        lbl_body.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        v.addWidget(lbl_body)
        v.addSpacing(20)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        for key, text, primary in buttons:
            btn = DialogButton(text, primary=primary, accent=accent)
            btn.clicked.connect(lambda _checked=False, k=key: self._choose(k))
            row.addWidget(btn)
        v.addLayout(row)

        self.setFixedWidth(width + 36)

    def _choose(self, key: str) -> None:
        self.choice = key
        self.accept()

    def exec_choice(self) -> str | None:
        self.layout().activate()
        self.adjustSize()
        self.exec()
        return self.choice

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        r = QRectF(self._card.geometry())
        m = 18
        for i in range(m, 0, -1):
            t = i / float(m)
            alpha = int(84 * (1.0 - t) ** 2.2)
            if alpha <= 0:
                continue
            p.setBrush(QColor(0, 0, 0, alpha))
            p.drawRoundedRect(
                r.adjusted(-i, -i + 3.0, i, i + 3.0),
                18.0 + i * 0.6,
                18.0 + i * 0.6,
            )
        p.end()
