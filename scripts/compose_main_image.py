"""把原图的产品抠出来合成到新背景上，文案用真实字体渲染。

这是「分区方案」的执行体，也是三次迭代的沉淀：

  第一版（整图 AI 重绘）→ 盒面印刷文字全糊成乱码，方案作废。
  第二版（切矩形搬运）  → 盒面保真了，但矩形内裹着原背景，
                          哪怕做过色调对齐，边界依然是一圈可见硬边。
  第三版（本文件，抠图）→ 只在产品带内保留"产品像素"，带内其余部分让新背景透出来，
                          于是没有边界可言。

抠图用 OpenCV，关键在**连通性**：先按"与背景色的距离"标出像背景的像素，
再用连通域只保留与画面边缘连通的那些 —— 否则盒子内部的白色印刷区域
会被误判成背景而被挖空，这是纯阈值法最容易犯的错，而且很难事后发现。

用法：
    python scripts/compose_main_image.py --source 原图 --background 背景图 --output 成品
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

FONT_CANDIDATES = (
    r'C:\Windows\Fonts\msyhbd.ttc',   # 微软雅黑 Bold
    r'C:\Windows\Fonts\msyh.ttc',     # 微软雅黑
    r'C:\Windows\Fonts\simhei.ttf',   # 黑体
    r'C:\Windows\Fonts\simsun.ttc',   # 宋体
)


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES:
        path = Path(candidate)
        if not path.exists():
            continue
        try:
            return ImageFont.truetype(str(path), size)
        except OSError:
            continue
    raise SystemExit('找不到可用的中文字体，请用 --font 指定一个 .ttf/.ttc')


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    text = value.lstrip('#')
    return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))


def estimate_background_color(arr: np.ndarray, band: float = 0.04) -> np.ndarray:
    """用四条边的中位色估计背景色。"""
    height, width, _ = arr.shape
    rows, cols = max(1, int(height * band)), max(1, int(width * band))
    edges = np.concatenate([
        arr[:rows].reshape(-1, 3), arr[-rows:].reshape(-1, 3),
        arr[:, :cols].reshape(-1, 3), arr[:, -cols:].reshape(-1, 3)])
    return np.median(edges, axis=0)


def retint_background(background: Image.Image, target: np.ndarray,
                      strength: float) -> Image.Image:
    """把新背景色调拉向原图背景色，但保留它的明暗层次（光晕、渐变）。

    拆成"相对亮度"和"颜色"两部分：颜色换成目标色，相对亮度保留。
    这样新背景的质感还在，色差却没了，抠出来的产品边缘能自然融进去。
    """
    arr = np.asarray(background).astype(np.float32)
    luminance = arr.mean(axis=2, keepdims=True)
    mean = float(luminance.mean()) or 1.0
    tinted = target[None, None, :] * (luminance / mean)
    blended = arr * (1.0 - strength) + tinted * strength
    return Image.fromarray(np.clip(blended, 0, 255).astype(np.uint8), 'RGB')


def cutout_alpha(arr: np.ndarray, background_colors: list[np.ndarray],
                 threshold: float, feather: float) -> np.ndarray:
    """生成产品的透明度遮罩：背景 → 0（透明），产品 → 255（不透明）。

    这里有两个坑，都是实测踩出来的：

    1. **不能按"是否接触画面边界"来认定背景。** 这套图四周有一圈蓝紫色装饰边框
       （x=0 和 x=799 整列都是 RGB≈103,114,206），画面最外沿根本不是背景色，
       所以从边界出发的连通域判断会一个背景像素都找不到，
       表现为"保留了 100% 的产品像素"、抠图完全没生效。
    2. **也不能只按颜色距离判断。** 盒子内部的白色印刷面同样接近背景色，
       纯阈值会把盒面挖出洞来。

    合起来的做法：先按颜色距离标出"像背景"的像素，再取**面积最大的那几个连通域**
    当背景。背景是画面里最大的一块，盒子内部的浅色区域面积小得多，于是被安全保留。

    之所以接一个颜色列表：这套图有**两种背景** —— 内容区的浅灰白，和四周装饰边框的
    蓝紫。只认第一种的话，边框会被当成产品留下来，成品左右两侧就挂着两条细蓝边。
    """
    distances = [np.sqrt(((arr.astype(np.float32) - color) ** 2).sum(axis=2))
                 for color in background_colors]
    distance = np.minimum.reduce(distances)
    background_like = (distance < threshold).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(background_like, connectivity=4)
    if count <= 1:
        return np.full(arr.shape[:2], 255, dtype=np.uint8)
    areas = stats[1:, cv2.CC_STAT_AREA]
    cutoff = max(float(areas.max()) * 0.25, arr.shape[0] * arr.shape[1] * 0.01)
    keep = [index + 1 for index, area in enumerate(areas) if area >= cutoff]
    background_mask = np.isin(labels, keep)
    alpha = np.where(background_mask, 0, 255).astype(np.uint8)
    if feather > 0:
        alpha = cv2.GaussianBlur(alpha, (0, 0), sigmaX=feather)
    return alpha


def strip_side_borders(alpha: np.ndarray, arr: np.ndarray,
                       accent: np.ndarray, threshold: float) -> np.ndarray:
    """把贴着画面左右边缘的装饰边框从产品遮罩里去掉。

    关键在**必须同时满足两个条件**：既接近边框色，又接触左右边缘。
    只按颜色清理会出事故 —— 实测过：盒体顶面和「品质保证」宣传块用的是和边框
    同一套蓝紫色系，单纯按颜色清，结果是平放盒的顶面被抠成白色、
    「品质保证」块变成半透明，比留着边框还糟。

    加"接触边缘"这个条件就安全了：边框贴着画面最外侧，而盒体和宣传块都在画面内部。
    """
    distance = np.sqrt(((arr.astype(np.float32) - accent) ** 2).sum(axis=2))
    accent_like = (distance < threshold).astype(np.uint8)
    _, labels = cv2.connectedComponents(accent_like, connectivity=4)
    edge_labels = set(labels[:, 0].tolist()) | set(labels[:, -1].tolist())
    edge_labels.discard(0)
    if not edge_labels:
        return alpha
    cleaned = alpha.copy()
    cleaned[np.isin(labels, list(edge_labels))] = 0
    return cleaned


def add_drop_shadow(canvas: Image.Image, alpha: np.ndarray, offset: tuple[int, int],
                    blur: float, opacity: float,
                    color: tuple = (108, 118, 138)) -> Image.Image:
    """给抠出来的产品加一层投影。

    不加的话产品会"浮"在背景上 —— 这是抠图合成最容易被一眼看穿的破绽。
    做法是把产品的透明度遮罩偏移、模糊、压暗，垫在产品下面。
    """
    mask = Image.fromarray(alpha).filter(ImageFilter.GaussianBlur(max(1.0, blur)))
    mask = ImageChops.offset(mask, offset[0], offset[1])
    mask = mask.point(lambda value: int(value * opacity))
    return Image.composite(Image.new('RGB', canvas.size, color), canvas, mask)


def vertical_gradient(size: tuple[int, int], top_color: tuple, bottom_color: tuple) -> Image.Image:
    width, height = size
    top = np.array(top_color, dtype=np.float32)
    bottom = np.array(bottom_color, dtype=np.float32)
    ramp = np.linspace(0, 1, height)[:, None, None]
    arr = top[None, None, :] * (1 - ramp) + bottom[None, None, :] * ramp
    arr = np.repeat(arr, width, axis=1)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), 'RGB')


def centered_text(draw: ImageDraw.ImageDraw, text: str, font, y: int, width: int,
                  fill, shadow=None) -> None:
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    x = (width - (right - left)) // 2 - left
    if shadow:
        draw.text((x + 2, y + 2), text, font=font, fill=shadow)
    draw.text((x, y), text, font=font, fill=fill)


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='分区合成商品主图（抠图版）')
    parser.add_argument('--source', required=True, help='原图（产品来源）')
    parser.add_argument('--background', required=True, help='新背景图')
    parser.add_argument('--output', required=True, help='输出图')
    parser.add_argument('--size', type=int, default=800, help='输出边长，默认 800')
    parser.add_argument('--band', default='33,90',
                        help='产品带占画面高度的百分比区间，默认 33,90；带外一律用新背景')
    parser.add_argument('--cutout-threshold', type=float, default=42.0,
                        help='背景判定阈值（与背景色的距离），默认 42')
    parser.add_argument('--feather', type=float, default=1.4,
                        help='抠图边缘羽化（高斯 sigma），默认 1.4')
    parser.add_argument('--match-bg-tone', type=float, default=0.85,
                        help='新背景色调向原图背景色对齐的强度，默认 0.85')
    parser.add_argument('--shadow-opacity', type=float, default=0.34,
                        help='产品投影不透明度，0 表示不加，默认 0.34')
    parser.add_argument('--shadow-blur', type=float, default=8.0, help='投影模糊半径')
    parser.add_argument('--shadow-offset', type=float, default=5.0, help='投影偏移量')
    parser.add_argument('--no-sharpen', dest='sharpen', action='store_false',
                        help='关闭产品锐化（默认开启：包装定制类要能看清印刷细节）')
    parser.add_argument('--title', default='', help='顶部标题；留空则不画')
    parser.add_argument('--title-color', default='#2B6BE4')
    parser.add_argument('--footer', default='', help='底部通栏文字；留空则不画')
    parser.add_argument('--footer-top', default='#3B4CA8')
    parser.add_argument('--footer-bottom', default='#5B3E9E')
    parser.add_argument('--footer-color', default='#FFFFFF')
    args = parser.parse_args()

    scale = args.size / 800
    source = Image.open(args.source).convert('RGB').resize((args.size, args.size), Image.LANCZOS)
    background = Image.open(args.background).convert('RGB').resize((args.size, args.size), Image.LANCZOS)
    source_arr = np.asarray(source).astype(np.float32)
    tint = estimate_background_color(source_arr)
    # 第二种背景：四周的装饰边框（取最外两列的中位色）。只认内容区背景的话，
    # 边框会被当成"产品"留下，成品左右各挂一条细蓝边。
    edge_cols = max(1, int(args.size * 0.004))
    accent = np.median(np.concatenate([
        source_arr[:, :edge_cols].reshape(-1, 3),
        source_arr[:, -edge_cols:].reshape(-1, 3)]), axis=0)

    if args.match_bg_tone > 0:
        background = retint_background(background, tint, args.match_bg_tone)
        print(f'背景色调已对齐原图背景色 RGB({int(tint[0])}, {int(tint[1])}, {int(tint[2])})；'
              f'装饰边框色 RGB({int(accent[0])}, {int(accent[1])}, {int(accent[2])})')

    try:
        low_text, high_text = args.band.split(',')
        low = max(0.0, min(100.0, float(low_text)))
        high = max(low, min(100.0, float(high_text)))
    except ValueError:
        print('--band 格式应为 "33,90"')
        return 2
    top = int(args.size * low / 100)
    bottom = int(args.size * high / 100)

    # 先抠图（不羽化）→ 再清边框 → 最后统一羽化。顺序不能反：
    # 带着羽化去做连通域清理，会把渐变边缘也一起算进去。
    alpha = cutout_alpha(source_arr, [tint], args.cutout_threshold, 0.0)
    alpha = strip_side_borders(alpha, source_arr, accent, args.cutout_threshold)
    if args.feather > 0:
        alpha = cv2.GaussianBlur(alpha, (0, 0), sigmaX=max(0.5, args.feather * scale))
    band_alpha = np.zeros_like(alpha)
    band_alpha[top:bottom, :] = alpha[top:bottom, :]

    kept = float((band_alpha > 128).sum()) / max(1, (bottom - top) * args.size) * 100
    canvas = background.copy()

    if args.shadow_opacity > 0:
        canvas = add_drop_shadow(
            canvas, band_alpha,
            offset=(int(args.shadow_offset * scale), int(args.shadow_offset * 1.4 * scale)),
            blur=args.shadow_blur * scale, opacity=args.shadow_opacity)
        print(f'已加投影：偏移 {args.shadow_offset:g}px　模糊 {args.shadow_blur:g}px　'
              f'不透明度 {args.shadow_opacity:g}')

    product = (source.filter(ImageFilter.UnsharpMask(radius=2, percent=55, threshold=3))
               if args.sharpen else source)
    canvas.paste(product, (0, 0), Image.fromarray(band_alpha))
    print(f'产品带 y {low:g}%→{high:g}% 内保留产品像素 {kept:.1f}%，'
          f'其余透出新背景（阈值 {args.cutout_threshold:g}）')

    draw = ImageDraw.Draw(canvas)

    if args.title:
        title_font = load_font(int(58 * scale))
        centered_text(draw, args.title, title_font, int(args.size * 0.042),
                      args.size, hex_to_rgb(args.title_color), shadow='#FFFFFF')
        print(f'标题：{args.title}')

    if args.footer:
        bar_top = int(args.size * 0.9)
        bar = vertical_gradient((args.size, args.size - bar_top),
                                hex_to_rgb(args.footer_top), hex_to_rgb(args.footer_bottom))
        canvas.paste(bar, (0, bar_top))
        footer_font = load_font(int(28 * scale))
        left, box_top, right, box_bottom = draw.textbbox((0, 0), args.footer, font=footer_font)
        y = bar_top + (args.size - bar_top - (box_bottom - box_top)) // 2 - box_top
        centered_text(draw, args.footer, footer_font, y, args.size,
                      hex_to_rgb(args.footer_color))
        print(f'底部通栏（渐变）：{args.footer}')

    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(target, quality=95)
    print(f'已输出 {target}　{canvas.size[0]}x{canvas.size[1]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
