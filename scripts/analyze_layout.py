"""分析商品主图的版面结构：背景色、前景分布、可用的分区带。

为什么要算这个而不是"看一眼图"：跑自动化的模型读不了图（Read 图片只返回路径），
所以版面判断必须落成**数字**才能被复核，也才能被程序复用。

做法是最朴素的那套，但对"浅底 + 深色产品"的电商主图很有效：
  1. 取四条边的中位色当背景色估计；
  2. 每个像素与背景色的距离超过阈值就算前景；
  3. 统计前景的行/列分布，找出元素集中在哪些带里。

行/列投影的用途很直接：如果顶部 0-15% 明显是文字带、中间 20-80% 是产品带，
就能据此切出"必须原样保留的产品区"和"可以重做的外围区"。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


def estimate_background(arr: np.ndarray, band: float = 0.05) -> np.ndarray:
    """用四条边的中位色估计背景。比取四角更稳（角落可能有装饰）。"""
    height, width, _ = arr.shape
    rows = max(1, int(height * band))
    cols = max(1, int(width * band))
    edges = np.concatenate([
        arr[:rows].reshape(-1, 3),
        arr[-rows:].reshape(-1, 3),
        arr[:, :cols].reshape(-1, 3),
        arr[:, -cols:].reshape(-1, 3),
    ])
    return np.median(edges, axis=0)


def foreground_mask(arr: np.ndarray, background: np.ndarray, threshold: float) -> np.ndarray:
    distance = np.sqrt(((arr - background) ** 2).sum(axis=2))
    return distance > threshold


def profile(mask: np.ndarray, axis: int, bands: int = 20) -> list[float]:
    """把某个方向切成 bands 段，返回每段里前景像素的占比。"""
    counts = mask.sum(axis=axis)
    total = counts.size
    step = max(1, total // bands)
    return [round(float(counts[index * step:(index + 1) * step].mean()) / mask.shape[1 - axis]
                  * 100, 1)
            for index in range(bands)]


def bar(value: float, scale: float = 100.0, width: int = 30) -> str:
    filled = int(round(value / scale * width))
    return '#' * filled + '.' * (width - filled)


def main() -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')

    parser = argparse.ArgumentParser(description='分析主图版面结构')
    parser.add_argument('image', help='图片路径')
    parser.add_argument('--threshold', type=float, default=45.0,
                        help='前景判定阈值（与背景色的距离），默认 45')
    parser.add_argument('--preview', help='输出带包围盒和分区线的预览图')
    args = parser.parse_args()

    path = Path(args.image)
    if not path.exists():
        print(f'图片不存在：{path}')
        return 2

    image = Image.open(path).convert('RGB')
    arr = np.asarray(image).astype(np.int16)
    height, width, _ = arr.shape
    background = estimate_background(arr)
    mask = foreground_mask(arr, background, args.threshold)

    print(f'图片：{path.name}　{width}x{height}')
    print(f'背景色估计：RGB({int(background[0])}, {int(background[1])}, {int(background[2])})　'
          f'#{int(background[0]):02X}{int(background[1]):02X}{int(background[2]):02X}')
    print(f'前景占比：{mask.mean() * 100:.1f}%　阈值 {args.threshold:g}')
    print()

    if not mask.any():
        print('没有检测到前景 —— 阈值可能过大，或图片本身就是纯色')
        return 1

    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    top, bottom = int(rows[0]), int(rows[-1])
    left, right = int(cols[0]), int(cols[-1])
    print('前景总包围盒：')
    print(f'  像素：x {left}→{right}　y {top}→{bottom}　'
          f'（{right - left + 1}x{bottom - top + 1}）')
    print(f'  百分比：x {left / width * 100:.1f}%→{right / width * 100:.1f}%　'
          f'y {top / height * 100:.1f}%→{bottom / height * 100:.1f}%')
    print()

    print('纵向分布（每 5% 高度带里的前景占比）：')
    vertical = profile(mask, axis=1, bands=20)
    for index, value in enumerate(vertical):
        low, high = index * 5, (index + 1) * 5
        print(f'  y {low:3d}-{high:3d}%  {value:5.1f}%  {bar(value)}')
    print()

    print('横向分布（每 5% 宽度带里的前景占比）：')
    horizontal = profile(mask, axis=0, bands=20)
    for index, value in enumerate(horizontal):
        low, high = index * 5, (index + 1) * 5
        print(f'  x {low:3d}-{high:3d}%  {value:5.1f}%  {bar(value)}')
    print()

    # 连续高占比带 = 元素密集区，用来看"哪几段是产品、哪几段是文案"
    dense = [index for index, value in enumerate(vertical) if value >= 40]
    groups: list[list[int]] = []
    for index in dense:
        if groups and index == groups[-1][-1] + 1:
            groups[-1].append(index)
        else:
            groups.append([index])
    print('纵向密集带（前景占比 ≥40% 的连续区间）：')
    for group in groups:
        print(f'  y {group[0] * 5}% → {(group[-1] + 1) * 5}%')
    print('（顶/底部的小密集带通常是文字块，中间的大块通常是产品本体）')

    if args.preview:
        preview = image.copy()
        draw = ImageDraw.Draw(preview)
        line = max(2, width // 400)
        draw.rectangle([left, top, right, bottom], outline=(255, 0, 0), width=line)
        for index in range(1, 20):
            y = int(height * index / 20)
            draw.line([(0, y), (width, y)], fill=(0, 160, 255), width=1)
            draw.text((4, y + 2), f'{index * 5}%', fill=(0, 120, 220))
        target = Path(args.preview)
        target.parent.mkdir(parents=True, exist_ok=True)
        preview.save(target)
        print(f'\n预览图已写入 {target}')

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
