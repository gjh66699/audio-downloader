# -*- coding: utf-8 -*-
"""生成 App 图标：黑底 + 白音符 + 3D 立体效果

历史：
  最初是「近黑底 + 白音符」扁平版 → 中途改成白底黑音符（与界面 .mark 一致）
  → 用户反馈还是黑底白音符好看，且要 3D 效果，故本版回到黑底并做立体化。

3D 靠四层叠出来（按绘制顺序）：
  1. 对角渐变底色（左上受光、右下入暗）—— 平面变球面的关键
  2. 顶边内高光 + 底边内阴影 —— 圆角方块的"厚度"
  3. 音符投影（偏移 + 高斯模糊）—— 音符浮在底上
  4. 音符本体微渐变 + 顶部高光 —— 本体也有体积

产出：
  app.ico          主图标（窗口/任务栏/快捷方式/exe 内嵌全用它）
  icon_preview.png 512px 预览
"""
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S = 1024                      # 最终尺寸
SS = 4                        # 超采样倍数，缩小后边缘干净
W = S * SS
RADIUS = int(W * 0.2237)      # 圆角比例，Windows 11 / macOS 通用


def bez(p0, p1, p2, n=120):
    """二次贝塞尔采样"""
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        out.append((u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                    u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]))
    return out


def note_mask() -> Image.Image:
    """音符形状的灰度遮罩（白=有，黑=无）"""
    m = Image.new("L", (W, W), 0)
    d = ImageDraw.Draw(m)

    def P(fx, fy):
        return (fx * W, fy * W)

    # 符杆
    stem_x0, stem_x1 = 0.552, 0.612
    stem_top, stem_bot = 0.250, 0.690
    d.rounded_rectangle(
        [stem_x0 * W, stem_top * W, stem_x1 * W, stem_bot * W],
        radius=(stem_x1 - stem_x0) * W / 2, fill=255)

    # 符头
    hcx, hcy = 0.452, 0.702
    hrx, hry = 0.112, 0.084
    d.ellipse([(hcx - hrx) * W, (hcy - hry) * W,
               (hcx + hrx) * W, (hcy + hry) * W], fill=255)

    # 符尾
    outer = bez(P(stem_x1 - 0.004, stem_top + 0.012),
                P(0.855, 0.300),
                P(0.612, 0.470))
    inner = bez(P(0.640, 0.455),
                P(0.760, 0.330),
                P(stem_x0 + 0.004, stem_top + 0.006))
    d.polygon(outer + inner, fill=255)
    return m


def diagonal_gradient(top_left, bottom_right, light_spot=0.55) -> Image.Image:
    """对角渐变 + 左上角径向受光，返回 RGB 图"""
    u = (np.arange(W, dtype=np.float32) / (W - 1))[None, :]   # 横向
    v = (np.arange(W, dtype=np.float32) / (W - 1))[:, None]   # 纵向

    # 主渐变：左上 → 右下
    t = np.clip(u * 0.38 + v * 0.62, 0, 1)[..., None]
    a = np.array(top_left, dtype=np.float32)
    b = np.array(bottom_right, dtype=np.float32)
    rgb = a * (1 - t) + b * t

    # 径向受光：左上角一团柔光
    dx, dy = u - 0.22, v - 0.10
    r = np.sqrt(dx * dx + dy * dy) / 1.15
    glow = np.clip(1.0 - r, 0, 1) ** 2.0 * light_spot
    rgb = rgb + glow[..., None] * 26.0

    return Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8), "RGB")


def vertical_fade(strength_top=255, strength_bottom=0, mid=0.55) -> Image.Image:
    """垂直强度渐变（顶强底弱），用作高光/阴影的衰减蒙版"""
    yy = np.arange(W, dtype=np.float32) / (W - 1)
    t = np.clip(yy / mid, 0, 1)
    val = (strength_top * (1 - t) + strength_bottom * t).astype(np.uint8)
    # 一维 → 二维，按行广播（不要用 repeat，会炸内存）
    return Image.fromarray(np.repeat(val[:, None], W, axis=1), "L")


def build() -> Image.Image:
    # ---- 1. 圆角底板遮罩 ----
    plate = Image.new("L", (W, W), 0)
    ImageDraw.Draw(plate).rounded_rectangle(
        [0, 0, W - 1, W - 1], radius=RADIUS, fill=255)

    # ---- 2. 对角渐变底色（近黑，左上来光、右下入暗）----
    base = diagonal_gradient((56, 61, 68), (3, 3, 5), light_spot=0.85)

    # ---- 3. 顶边内高光：模拟光源从左上方打过来的倒角 ----
    rim = Image.new("L", (W, W), 0)
    ImageDraw.Draw(rim).rounded_rectangle(
        [0, 0, W - 1, W - 1], radius=RADIUS,
        outline=255, width=int(W * 0.014))
    rim = rim.filter(ImageFilter.GaussianBlur(W * 0.006))
    rim = rim.point(lambda v: int(v * 0.52))
    rim_fade = vertical_fade(255, 0, mid=0.42)
    rim = Image.composite(rim, Image.new("L", (W, W), 0), rim_fade)

    # ---- 4. 底边内阴影：给底板"厚度"，看起来是块实体 ----
    inner_shade = Image.new("L", (W, W), 0)
    ImageDraw.Draw(inner_shade).rounded_rectangle(
        [0, 0, W - 1, W - 1], radius=RADIUS,
        outline=255, width=int(W * 0.045))
    inner_shade = inner_shade.filter(ImageFilter.GaussianBlur(W * 0.022))
    bottom_only = vertical_fade(0, 255, mid=0.50).point(lambda v: 255 - v)
    inner_shade = Image.composite(inner_shade, Image.new("L", (W, W), 0),
                                  bottom_only)
    inner_shade = inner_shade.point(lambda v: int(v * 0.78))

    # ---- 4b. 顶部高光缎带（specular）：左上角一片椭圆柔光 ----
    sweep = Image.new("L", (W, W), 0)
    ImageDraw.Draw(sweep).ellipse(
        [-int(W * 0.35), -int(W * 0.52), int(W * 0.95), int(W * 0.30)],
        fill=255)
    sweep = sweep.filter(ImageFilter.GaussianBlur(W * 0.055))
    sweep = sweep.point(lambda v: int(v * 0.13))

    # 底色合成（高光提亮 / 阴影压暗 / 缎带）
    plate_rgb = base.copy()
    plate_rgb.paste(Image.new("RGB", (W, W), (255, 255, 255)), (0, 0), sweep)
    plate_rgb.paste(Image.new("RGB", (W, W), (255, 255, 255)), (0, 0), rim)
    plate_rgb.paste(Image.new("RGB", (W, W), (0, 0, 0)), (0, 0), inner_shade)

    # ---- 5. 音符本体 ----
    nm = note_mask()

    # 5a. 投影：向右下偏移 + 模糊，让音符从底板上浮起来
    shadow = nm.filter(ImageFilter.GaussianBlur(W * 0.020))
    shadow = offset_mask(shadow, int(W * 0.008), int(W * 0.018))
    shadow = shadow.point(lambda v: int(v * 0.72))

    # 5b. 本体微渐变：上纯白 → 下浅灰，做出圆柱体积
    yy = np.arange(W, dtype=np.float32) / (W - 1)
    t = np.clip((yy - 0.20) / 0.58, 0, 1)[:, None, None]
    white = np.array([255, 255, 255], np.float32)
    grey = np.array([214, 216, 220], np.float32)
    body_rgb = np.repeat(white * (1 - t) + grey * t, W, axis=1)
    body = Image.fromarray(np.clip(body_rgb, 0, 255).astype(np.uint8), "RGB")

    # 5c. 音符顶部受光边：本体上移 1.4% 后与本体求交
    hi = offset_mask(nm, 0, -int(W * 0.014))
    hi = Image.composite(hi, Image.new("L", (W, W), 0), nm)
    hi = hi.filter(ImageFilter.GaussianBlur(W * 0.005))
    hi = hi.point(lambda v: int(v * 0.85))

    # 5d. 音符底部暗边：本体下移 1.2% 后与本体求交，压在最下
    lo = offset_mask(nm, 0, int(W * 0.012))
    lo = Image.composite(lo, Image.new("L", (W, W), 0), nm)
    lo = lo.filter(ImageFilter.GaussianBlur(W * 0.006))
    lo = lo.point(lambda v: int(v * 0.30))

    canvas = plate_rgb.copy()
    canvas.paste(Image.new("RGB", (W, W), (0, 0, 0)), (0, 0), shadow)
    canvas.paste(body, (0, 0), nm)
    canvas.paste(Image.new("RGB", (W, W), (150, 152, 158)), (0, 0), lo)
    canvas.paste(Image.new("RGB", (W, W), (255, 255, 255)), (0, 0), hi)

    # ---- 6. 裁回圆角 ----
    out = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    out.paste(canvas, (0, 0), plate)
    return out.resize((S, S), Image.LANCZOS)


def offset_mask(img: Image.Image, dx: int, dy: int) -> Image.Image:
    """把灰度遮罩平移，移出部分丢弃（PIL 没有现成的 offset）"""
    canvas = Image.new("L", img.size, 0)
    canvas.paste(img, (dx, dy))
    return canvas


def save(img: Image.Image, ico_path: str, preview_path: str):
    img.save(ico_path, sizes=[(256, 256), (128, 128), (96, 96), (64, 64),
                              (48, 48), (32, 32), (24, 24), (16, 16)])
    img.resize((512, 512), Image.LANCZOS).save(preview_path)


if __name__ == "__main__":
    icon = build()
    save(icon, "app.ico", "icon_preview.png")
    print("OK 黑底白音符 · 3D -> app.ico / icon_preview.png")
