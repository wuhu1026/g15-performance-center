# -*- coding: utf-8 -*-
"""生成应用图标 assets/app.ico 与 assets/app.png（构建期一次性脚本）。"""
from __future__ import annotations

import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(os.path.dirname(HERE), "assets")

BOLT = [
    (13.4, 2.0),
    (5.0, 13.6),
    (10.8, 13.6),
    (9.4, 22.0),
    (19.0, 10.0),
    (12.7, 10.0),
]


def render(size: int) -> Image.Image:
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    # 对角渐变：左上 #4C8DFF -> 右下 #845BFF
    grad = Image.new("RGBA", (s, s))
    px = grad.load()
    c1 = (0x4C, 0x8D, 0xFF)
    c2 = (0x84, 0x5B, 0xFF)
    for y in range(s):
        for x in range(s):
            t = (x + y) / (2.0 * (s - 1))
            px[x, y] = (
                int(c1[0] + (c2[0] - c1[0]) * t),
                int(c1[1] + (c2[1] - c1[1]) * t),
                int(c1[2] + (c2[2] - c1[2]) * t),
                255,
            )
    # 圆角矩形遮罩
    mask = Image.new("L", (s, s), 0)
    md = ImageDraw.Draw(mask)
    radius = int(s * 0.28)
    md.rounded_rectangle((0, 0, s - 1, s - 1), radius=radius, fill=255)
    img.paste(grad, (0, 0), mask)

    draw = ImageDraw.Draw(img)
    # 顶部柔光：线性自上而下淡出
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gpx = glow.load()
    fade_h = int(s * 0.62)
    for y in range(fade_h):
        a = int(40 * (1.0 - y / fade_h) ** 1.6)
        for x in range(s):
            gpx[x, y] = (255, 255, 255, a)
    img = Image.alpha_composite(img, Image.composite(glow, Image.new("RGBA", (s, s), (0, 0, 0, 0)), mask))

    # 闪电
    bolt_w = s * 0.52
    bolt_h = s * 0.62
    ox = (s - bolt_w) / 2.0
    oy = (s - bolt_h) / 2.0
    pts = [(ox + x / 24.0 * bolt_w, oy + y / 24.0 * bolt_h) for x, y in BOLT]
    layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.polygon(pts, fill=(255, 255, 255, 255))
    img = Image.alpha_composite(img, layer)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    os.makedirs(ASSETS, exist_ok=True)
    big = render(256)
    big.save(os.path.join(ASSETS, "app.png"))
    ico_path = os.path.join(ASSETS, "app.ico")
    big.save(ico_path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("written", os.path.join(ASSETS, "app.png"), ico_path)


if __name__ == "__main__":
    main()
