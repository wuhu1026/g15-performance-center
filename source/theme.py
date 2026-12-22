# -*- coding: utf-8 -*-
"""视觉常量：字体、配色、模式文案。"""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont

FONT_CN = "Microsoft YaHei UI"
FONT_NUM = "Bahnschrift"

# 文字层级
TEXT = "#F3F7FD"
TEXT_SOFT = "#C9D6E8"
TEXT2 = "#93A5BC"
TEXT3 = "#65778F"

COLOR_OK = "#34D399"
COLOR_WARN = "#FFB13C"
COLOR_BAD = "#FF5C5C"

# 温度告警阈值 (warn, critical)
TEMP_LIMITS = {
    "cpu": (85, 95),
    "gpu": (75, 85),
}

MODE_ORDER = ("balanced", "gmode", "custom")

MODE_META = {
    "balanced": {
        "name": "平衡模式",
        "desc": "性能与噪音均衡，日常办公、影音与轻度游戏的首选。",
        "card": "性能与噪音均衡\n适合日常办公、影音与轻度游戏",
        "grad": ("#3E9BFF", "#5FD0FF"),
    },
    "gmode": {
        "name": "G 模式",
        "desc": "性能全开、风扇全速，适合大型游戏与重负载任务。",
        "card": "性能全开 · 风扇全速\n适合大型游戏与重负载任务",
        "grad": ("#FF6A3D", "#FFB42E"),
    },
    "custom": {
        "name": "自定义",
        "desc": "手动调节 CPU 与 GPU 风扇转速，打造专属散热方案。",
        "card": "手动调节 CPU / GPU 风扇转速\n打造专属散热方案",
        "grad": ("#9B7BFF", "#5EC8FF"),
    },
}


def font(size: int, weight: int = 400, numeric: bool = False, spacing=None) -> QFont:
    """快速构造字体。numeric=True 使用 Bahnschrift（数字仪表感更强）。"""
    f = QFont(FONT_NUM if numeric else FONT_CN)
    f.setPixelSize(int(size))
    f.setWeight(QFont.Weight(int(weight)))
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    if spacing is not None:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, float(spacing))
    return f


def qcolor(value: str, alpha: int = 255) -> QColor:
    c = QColor(value)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


def mode_accent(key: str) -> tuple[QColor, QColor]:
    g = MODE_META[key]["grad"]
    return QColor(g[0]), QColor(g[1])


def temp_color(role: str, temp) -> QColor:
    """按温度返回仪表颜色：正常青绿 / 偏高琥珀 / 过热红。"""
    if temp is None:
        return QColor("#55677F")
    warn, crit = TEMP_LIMITS.get(role, (85, 95))
    if temp >= crit:
        return QColor("#FF5C5C")
    if temp >= warn:
        return QColor("#FFB13C")
    return QColor("#39D6B0")
