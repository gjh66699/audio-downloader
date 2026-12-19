# -*- coding: utf-8 -*-
"""生成 App 图标：黑底 + 波形圆徽（方案 06，平面版）

用户要求：不要立体感，按 proposals 里 06 的原本平面样式出。

几何（240×240 设计坐标）：
  · 圆角方形底：对角渐变 #2c2c2c → #060606，rx=54
  · 白色圆环  cx=cy=120  r=74  stroke=12（#f5f5f5）
  · 5 根竖向均衡条（#f5f5f5），中间一根 #ff7a17

产出：
  app.ico          主图标（多尺寸：256/128/96/64/48/32/24/16）
  icon_preview.png 512px 预览
"""
import numpy as np
from PIL import Image, ImageDraw

S = 1024                      # 最终尺寸
SS = 4                        # 超采样倍数
W = S * SS
RADIUS = int(round(54 / 240 * W))
K = W / 240.0                 # 设计稿 240 坐标 → 画布

BARS = [(69, 106, 28), (92, 90, 60), (115, 78, 84), (138, 92, 56), (161, 106, 28)]
MID_IDX = 2
WHITE = (245, 245, 245, 255)      # #f5f5f5
ORANGE = (255, 122, 23, 255)      # #ff7a17


def bg_image() -> Image.Image:
    """对角渐变底：#2c2c2c → #060606（同 06 号方案）"""
    u = np.linspace(0, 1, W, dtype=np.float32)[None, :]
    v = np.linspace(0, 1, W, dtype=np.float32)[:, None]
    t = np.clip((u + v) / 2.0, 0, 1)[..., None]
    a = np.array((44, 44, 44), np.float32)     # #2c2c2c
    b = np.array((6, 6, 6), np.float32)        # #060606
    rgb = a * (1 - t) + b * t
    return Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8), "RGB")


def build() -> Image.Image:
    img = bg_image().convert("RGBA")
    d = ImageDraw.Draw(img)

    # 圆环：SVG 的 r=74 / stroke=12 是中心线 → 外缘 80，宽度 12
    cx = cy = 120 * K
    r_out = 80 * K
    d.ellipse([cx - r_out, cy - r_out, cx + r_out, cy + r_out],
              outline=WHITE, width=int(round(12 * K)))

    # 5 根竖条（圆角），中间那根橙色
    for i, (x, y, h) in enumerate(BARS):
        color = ORANGE if i == MID_IDX else WHITE
        d.rounded_rectangle([x * K, y * K, (x + 14) * K, (y + h) * K],
                            radius=7 * K, fill=color)

    # 裁成圆角方形
    mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, W - 1, W - 1],
                                           radius=RADIUS, fill=255)
    out = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out.resize((S, S), Image.LANCZOS)


def save(img: Image.Image, ico_path: str, preview_path: str):
    img.save(ico_path, sizes=[(256, 256), (128, 128), (96, 96), (64, 64),
                              (48, 48), (32, 32), (24, 24), (16, 16)])
    img.resize((512, 512), Image.LANCZOS).save(preview_path)


if __name__ == "__main__":
    icon = build()
    save(icon, "app.ico", "icon_preview.png")
    print("OK 波形圆徽（平面版） -> app.ico / icon_preview.png")
