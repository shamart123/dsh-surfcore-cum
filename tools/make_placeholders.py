"""生成 4 张 3:4 透明 PNG 占位立绘（纯标准库，无 Pillow 依赖）。

文件名即表情键：neutral / soft / tsun / concerned；替换同名 PNG 即可换图。
"""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

W, H = 600, 800
OUT = Path(__file__).resolve().parents[1] / "chunfeng_m5" / "web" / "assets" / "portraits"


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge0 == edge1:
        return 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(round(a[0] + (b[0] - a[0]) * t)),
        int(round(a[1] + (b[1] - a[1]) * t)),
        int(round(a[2] + (b[2] - a[2]) * t)),
    )


def over(base: tuple[int, int, int, int], color: tuple[int, int, int], alpha: float) -> tuple[int, int, int, int]:
    """把带透明度的 color 叠在 base 上（base 预乘前）。"""
    alpha = max(0.0, min(1.0, alpha))
    if alpha <= 0:
        return base
    ba = base[3] / 255.0
    out_a = alpha + ba * (1.0 - alpha)
    if out_a <= 0:
        return (0, 0, 0, 0)
    out_rgb = tuple(
        int(round((color[i] * alpha + base[i] * ba * (1.0 - alpha)) / out_a))
        for i in range(3)
    )
    return (out_rgb[0], out_rgb[1], out_rgb[2], int(round(out_a * 255)))


def ellipse_sdf(x: float, y: float, cx: float, cy: float, rx: float, ry: float) -> float:
    # 近似椭圆距离（够用于抗锯齿渐变）
    dx = (x - cx) / rx
    dy = (y - cy) / ry
    return (math.sqrt(dx * dx + dy * dy) - 1.0) * min(rx, ry)


def seg_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    denom = vx * vx + vy * vy
    t = 0.0 if denom == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / denom))
    cx, cy = ax + vx * t, ay + vy * t
    return math.hypot(px - cx, py - cy)


def arc_points(cx: float, cy: float, rx: float, ry: float, a0: float, a1: float, n: int = 24) -> list[tuple[float, float]]:
    return [
        (cx + rx * math.cos(a0 + (a1 - a0) * i / (n - 1)), cy + ry * math.sin(a0 + (a1 - a0) * i / (n - 1)))
        for i in range(n)
    ]


PALETTES = {
    "neutral": {"glow": (255, 176, 132), "cloth": (92, 66, 78), "rim": (238, 170, 136), "eye": (255, 224, 190), "accent": (232, 165, 125), "mouth": (196, 130, 118)},
    "soft": {"glow": (255, 168, 142), "cloth": (108, 70, 84), "rim": (255, 190, 152), "eye": (255, 232, 200), "accent": (255, 160, 128), "mouth": (214, 140, 128)},
    "tsun": {"glow": (255, 150, 116), "cloth": (80, 56, 70), "rim": (255, 150, 124), "eye": (255, 214, 178), "accent": (255, 126, 108), "mouth": (180, 100, 102)},
    "concerned": {"glow": (190, 160, 220), "cloth": (70, 60, 86), "rim": (200, 168, 226), "eye": (238, 226, 255), "accent": (190, 160, 230), "mouth": (170, 130, 150)},
}


def make(name: str, palette: dict[str, tuple[int, int, int]]) -> bytes:
    # 特征坐标
    eye_y = 296
    eye_l = (254, eye_y)
    eye_r = (346, eye_y)
    mouth_y = 360
    if name == "soft":
        mouth = arc_points(300, mouth_y - 12, 26, 16, 0.15 * math.pi, 0.85 * math.pi)
        brows_l, brows_r = [(232, 254), (274, 250)], [(326, 250), (368, 254)]
    elif name == "tsun":
        mouth = arc_points(300, mouth_y + 14, 20, 10, 1.15 * math.pi, 1.85 * math.pi)
        brows_l, brows_r = [(232, 246), (274, 258)], [(326, 258), (368, 246)]
    elif name == "concerned":
        mouth = arc_points(300, mouth_y + 8, 15, 7, 1.2 * math.pi, 1.8 * math.pi)
        brows_l, brows_r = [(232, 260), (274, 246)], [(326, 246), (368, 260)]
    else:
        mouth = arc_points(300, mouth_y - 8, 20, 10, 0.18 * math.pi, 0.82 * math.pi)
        brows_l, brows_r = [(234, 252), (272, 248)], [(328, 248), (366, 252)]

    rows = bytearray()
    for y in range(H):
        rows.append(0)  # PNG filter type 0
        for x in range(W):
            px: tuple[int, int, int, int] = (0, 0, 0, 0)

            # 1) 背景暖光
            d = math.hypot((x - 300) / 260.0, (y - 330) / 300.0)
            glow_a = max(0.0, 1.0 - d) ** 2 * 0.34
            if glow_a > 0.004:
                px = over(px, palette["glow"], glow_a)

            # 2) 外圈光环
            ring = abs(math.hypot(x - 300, y - 300) - 205.0)
            ring_a = (1.0 - smoothstep(0.0, 5.0, ring)) * 0.32
            if ring_a > 0.004:
                px = over(px, palette["rim"], ring_a)

            # 3) 头发/兜帽（在头部后面）
            hair_d = ellipse_sdf(x, y, 300, 300, 165, 188)
            hair_a = 1.0 - smoothstep(-2.0, 2.0, hair_d)
            if hair_a > 0.004:
                hair_col = mix(palette["cloth"], (40, 30, 46), 0.35)
                px = over(px, hair_col, hair_a)

            # 4) 身体（肩与胸，剪裁成上半身）
            body_d = ellipse_sdf(x, y, 300, 690, 260, 250)
            neck_d = ellipse_sdf(x, y, 300, 470, 62, 100)
            body_a = max(1.0 - smoothstep(-2.0, 2.0, body_d), 1.0 - smoothstep(-2.0, 2.0, neck_d))
            if y > 430:
                if body_a > 0.004:
                    t = max(0.0, min(1.0, (y - 430) / 370.0))
                    col = mix(palette["cloth"], (26, 20, 34), t * 0.55)
                    px = over(px, col, body_a)

            # 5) 脸与头
            face_d = ellipse_sdf(x, y, 300, 313, 108, 134)
            face_a = 1.0 - smoothstep(-2.0, 2.0, face_d)
            if face_a > 0.004:
                t = max(0.0, min(1.0, (y - 180) / 270.0))
                skin = mix((128, 94, 98), (92, 66, 78), t * 0.72)
                # 左侧暖色轮廓光
                rim = max(0.0, 1.0 - abs(x - (300 - 108 * math.sqrt(max(0.0, 1 - ((y - 313) / 134) ** 2)) + 8)) / 16.0)
                skin = mix(skin, palette["rim"], rim * 0.5)
                px = over(px, skin, face_a)

            # 6) 眼睛（发光椭圆）
            for ex, ey in (eye_l, eye_r):
                ed = ellipse_sdf(x, y, ex, ey, 13, 17 if name != "tsun" else 12)
                ea = 1.0 - smoothstep(-2.0, 2.0, ed)
                if ea > 0.004:
                    px = over(px, palette["eye"], ea * 0.95)
                # 瞳孔小点
                pd = ellipse_sdf(x, y, ex, ey + 1, 5, 8)
                pa = 1.0 - smoothstep(-1.5, 1.5, pd)
                if pa > 0.004:
                    px = over(px, palette["accent"], pa * 0.85)

            # 7) 眉毛
            for brow in (brows_l, brows_r):
                dmin = min(seg_dist(x, y, brow[0][0], brow[0][1], brow[1][0], brow[1][1]) for _ in (0,))
                ba = (1.0 - smoothstep(0.0, 3.2, dmin)) * 0.72
                if ba > 0.004:
                    px = over(px, palette["accent"], ba)

            # 8) 嘴
            md = min(seg_dist(x, y, mouth[i][0], mouth[i][1], mouth[i + 1][0], mouth[i + 1][1]) for i in range(len(mouth) - 1))
            ma = (1.0 - smoothstep(0.0, 3.0, md)) * 0.78
            if ma > 0.004:
                px = over(px, palette["mouth"], ma)

            # 9) 腮红
            for bx in (222, 378):
                bd = ellipse_sdf(x, y, bx, 348, 32, 16)
                ba = (1.0 - smoothstep(-2.0, 2.0, bd)) * (0.12 if name == "soft" else 0.07)
                if ba > 0.004:
                    px = over(px, palette["accent"], ba)

            rows.extend(px)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = bytes(rows)
    header = struct.pack(">IIBBBBB", W, H, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, palette in PALETTES.items():
        path = OUT / f"{name}.png"
        path.write_bytes(make(name, palette))
        print(f"wrote {path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
