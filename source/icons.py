# -*- coding: utf-8 -*-
"""全部图标均为矢量绘制，无需外部图片资源。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from theme import MODE_META, qcolor

# ── 24×24 网格上的基础图形 ──────────────────────────────────────────────
_BOLT_POINTS = [
    (13.4, 2.0),
    (5.0, 13.6),
    (10.8, 13.6),
    (9.4, 22.0),
    (19.0, 10.0),
    (12.7, 10.0),
]


def _scaled(p: QPainter, rect: QRectF):
    p.save()
    p.translate(rect.x(), rect.y())
    p.scale(rect.width() / 24.0, rect.height() / 24.0)


def paint_bolt(p: QPainter, rect: QRectF, color: QColor) -> None:
    _scaled(p, rect)
    path = QPainterPath()
    path.moveTo(QPointF(*_BOLT_POINTS[0]))
    for pt in _BOLT_POINTS[1:]:
        path.lineTo(QPointF(*pt))
    path.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawPath(path)
    p.restore()


def paint_balance(p: QPainter, rect: QRectF, color: QColor, bg: QColor) -> None:
    """一条水平轨道 + 居中滑块：表示“平衡”。"""
    _scaled(p, rect)
    p.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen(color, 2.0)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawLine(QPointF(3.4, 12.0), QPointF(20.6, 12.0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawEllipse(QPointF(12.0, 12.0), 4.6, 4.6)
    p.setBrush(bg)
    p.drawEllipse(QPointF(12.0, 12.0), 2.0, 2.0)
    p.restore()


def paint_sliders(p: QPainter, rect: QRectF, color: QColor, bg: QColor) -> None:
    """三条竖向推子：表示“自定义”。"""
    _scaled(p, rect)
    track = QColor(color)
    track.setAlpha(150)
    pen = QPen(track, 2.0)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(pen)
    for x in (6.0, 12.0, 18.0):
        p.drawLine(QPointF(x, 4.2), QPointF(x, 19.8))
    p.setPen(Qt.PenStyle.NoPen)
    for x, y in ((6.0, 15.2), (12.0, 8.6), (18.0, 12.6)):
        p.setBrush(bg)
        p.drawEllipse(QPointF(x, y), 3.1, 3.1)
        p.setBrush(color)
        p.drawEllipse(QPointF(x, y), 2.2, 2.2)
    p.restore()


def paint_mode_glyph(p: QPainter, key: str, rect: QRectF, color: QColor, bg: QColor) -> None:
    if key == "gmode":
        paint_bolt(p, rect, color)
    elif key == "custom":
        paint_sliders(p, rect, color, bg)
    else:
        paint_balance(p, rect, color, bg)


def paint_display_glyph(p: QPainter, rect: QRectF, color: QColor, bg: QColor) -> None:
    """显示器 + 内部 GPU 核心：表示“显示输出”。"""
    _scaled(p, rect)
    pen = QPen(color, 1.7)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(3.0, 3.4, 18.0, 12.2), 2.4, 2.4)
    p.drawLine(QPointF(9.2, 19.6), QPointF(14.8, 19.6))
    p.drawLine(QPointF(12.0, 15.8), QPointF(12.0, 19.6))
    # 屏幕里的显示核心
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    p.drawRoundedRect(QRectF(8.0, 6.6, 8.0, 5.8), 1.6, 1.6)
    p.setBrush(color)
    p.drawEllipse(QPointF(12.0, 9.5), 1.55, 1.55)
    p.restore()


def paint_update_glyph(p: QPainter, rect: QRectF, color: QColor, bg: QColor) -> None:
    """向下箭头 + 托盘：表示“下载 / 检查更新”。"""
    _scaled(p, rect)
    pen = QPen(color, 1.9)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawLine(QPointF(12.0, 4.2), QPointF(12.0, 13.4))
    path = QPainterPath()
    path.moveTo(8.3, 9.8)
    path.lineTo(12.0, 13.6)
    path.lineTo(15.7, 9.8)
    p.drawPath(path)
    tray = QPainterPath()
    tray.moveTo(4.8, 16.2)
    tray.lineTo(4.8, 19.2)
    tray.lineTo(19.2, 19.2)
    tray.lineTo(19.2, 16.2)
    p.drawPath(tray)
    p.restore()


def paint_history_glyph(p: QPainter, rect: QRectF, color: QColor, bg: QColor) -> None:
    """逆时针圆弧箭头 + 时钟指针：表示“更新记录 / 历史”。"""
    _scaled(p, rect)
    pen = QPen(color, 1.9)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(4.2, 4.2, 15.6, 15.6), 55 * 16, 285 * 16)
    # 圆弧起点箭头
    path = QPainterPath()
    path.moveTo(15.9, 3.4)
    path.lineTo(16.9, 7.4)
    path.lineTo(13.0, 7.0)
    p.drawPath(path)
    # 指针
    p.drawLine(QPointF(12.0, 8.2), QPointF(12.0, 12.2))
    p.drawLine(QPointF(12.0, 12.2), QPointF(15.2, 13.8))
    p.restore()


def paint_gear_glyph(p: QPainter, rect: QRectF, color: QColor, bg: QColor) -> None:
    """齿轮：表示“设置”。"""
    import math

    _scaled(p, rect)
    cx = cy = 12.0
    pen = QPen(color, 1.9)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for i in range(8):
        ang = math.radians(i * 45.0 + 22.5)
        p.drawLine(
            QPointF(cx + 5.9 * math.cos(ang), cy + 5.9 * math.sin(ang)),
            QPointF(cx + 8.9 * math.cos(ang), cy + 8.9 * math.sin(ang)),
        )
    p.drawEllipse(QPointF(cx, cy), 6.1, 6.1)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawEllipse(QPointF(cx, cy), 2.1, 2.1)
    p.restore()


# ── 应用图标 ────────────────────────────────────────────────────────────
def _paint_logo(p: QPainter, size: float, rounded: bool = True) -> None:
    rect = QRectF(0, 0, size, size)
    radius = size * 0.28
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#4C8DFF"))
    grad.setColorAt(1.0, QColor("#845BFF"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    if rounded:
        p.drawRoundedRect(rect, radius, radius)
    else:
        p.drawRect(rect)
    # 顶部柔光
    glow = QLinearGradient(0, 0, 0, size * 0.6)
    glow.setColorAt(0.0, QColor(255, 255, 255, 46))
    glow.setColorAt(1.0, QColor(255, 255, 255, 0))
    clip = QPainterPath()
    clip.addRoundedRect(rect, radius, radius)
    p.save()
    p.setClipPath(clip)
    p.setBrush(glow)
    p.drawRect(rect)
    p.restore()
    # 闪电
    bolt_w = size * 0.52
    bolt_h = size * 0.62
    bolt_rect = QRectF((size - bolt_w) / 2.0, (size - bolt_h) / 2.0, bolt_w, bolt_h)
    paint_bolt(p, bolt_rect, QColor("#FFFFFF"))


def app_pixmap(size: int, dpr: float = 1.0) -> QPixmap:
    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(dpr, dpr)
    _paint_logo(p, float(size))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def app_icon() -> QIcon:
    icon = QIcon()
    for s in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        icon.addPixmap(app_pixmap(s))
    return icon


def tray_pixmap(cpu_temp, gpu_temp, mode_key: str, gmode_hot: bool = False) -> QPixmap:
    """托盘图标：模式渐变底 + 白色闪电；高温时外圈变红。"""
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    hot = (cpu_temp is not None and cpu_temp >= 95) or (
        gpu_temp is not None and gpu_temp >= 85
    )
    grad_key = mode_key if mode_key in MODE_META else "balanced"
    g = MODE_META[grad_key]["grad"]

    rect = QRectF(6, 6, size - 12, size - 12)
    bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
    bg.setColorAt(0.0, QColor(g[0]))
    bg.setColorAt(1.0, QColor(g[1]))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    p.drawRoundedRect(rect, 28, 28)

    if hot:
        pen = QPen(QColor("#FF5C5C"), 5)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(pen)
        p.drawEllipse(QRectF(3, 3, size - 6, size - 6))

    bolt_w = 26.0
    bolt_h = 34.0
    paint_bolt(
        p,
        QRectF((size - bolt_w) / 2.0, (size - bolt_h) / 2.0, bolt_w, bolt_h),
        QColor("#FFFFFF"),
    )
    p.end()
    return pm
