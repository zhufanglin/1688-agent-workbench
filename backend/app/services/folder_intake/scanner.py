"""扫描文件夹，把目录树还原成一批"素材组"。

规则很简单：**一个目录如果直接装着图片，它就是一组素材**。
一组要么是一套主图（通常 5 张 800×800），要么是一个详情页（14 屏 750×750 连屏）。

扫描只负责看清事实：有多少张、多大、什么格式、名字里写了什么。
至于这组素材属于哪个商品，交给 planner 去挂靠 —— 保持"读事实"和"下判断"分开，
后面要复核时才说得清是哪一步错了。
"""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image

from .models import ROLE_DETAIL, AssetGroup, ImageFacts
from .semantics import (
    DETAIL_FOLDER_NAMES,
    detect_role,
    extract_notes,
    is_set_folder,
    strip_noise,
    trailing_sequence,
)

IMAGE_SUFFIXES = ('.jpg', '.jpeg', '.png', '.bmp', '.webp', '.gif', '.tif', '.tiff')
WORKBOOK_SUFFIXES = ('.xlsx', '.xlsm', '.xls', '.csv')


def is_meaningful(text: str) -> bool:
    """去噪后的名字还剩下东西吗。纯数字、纯符号的目录名（套号层）不算。"""
    if not text or len(text) < 2:
        return False
    return any('\u4e00' <= char <= '\u9fff' or char.isalpha() for char in text)


def read_image_facts(path: Path, root: Path) -> ImageFacts | None:
    """读一张图的客观尺寸与格式。读不了就返回 None，由调用方记入 skipped。"""
    try:
        with Image.open(path) as image:
            width, height = image.size
            image_format = image.format or 'UNKNOWN'
        return ImageFacts(
            relative_path=path.relative_to(root).as_posix(),
            width=width,
            height=height,
            byte_size=path.stat().st_size,
            image_format=image_format,
        )
    except Exception:  # noqa: BLE001 - 用户文件夹里什么都可能有
        return None


def collect_labels(parts: list[str], folder_name: str, images: list[ImageFacts]) -> list[str]:
    """收集候选语义名，**从最具体排到最宽泛**。

    顺序就是可信度顺序的候选：第一张图的文件名 > 自己的目录名 > 逐级父目录名。
    之所以把文件名排最前，是因为供应商常把真正的品名写在文件名里，
    而目录名只写了归类（「食品类包装彩盒/3/茶叶盒定制01.jpg」）。
    """
    labels: list[str] = []

    if images:
        stem = Path(images[0].relative_path).stem
        semantic = strip_noise(stem)
        if is_meaningful(semantic):
            labels.append(semantic)

    clean_name, _ = extract_notes(folder_name)
    semantic = strip_noise(clean_name)
    if is_meaningful(semantic):
        labels.append(semantic)

    for name in reversed(parts[:-1]):
        if is_set_folder(name) or name.strip().lower() in DETAIL_FOLDER_NAMES:
            continue
        clean_parent, _ = extract_notes(name)
        semantic = strip_noise(clean_parent)
        if is_meaningful(semantic) and semantic not in labels:
            labels.append(semantic)

    return labels


def build_group(root: Path, folder: Path, images: list[ImageFacts]) -> AssetGroup:
    relative = folder.relative_to(root).as_posix()
    parts = [piece for piece in relative.split('/') if piece and piece != '.']
    role = detect_role(parts or [folder.name])
    clean_name, notes = extract_notes(folder.name)
    # 目录名里的括号是用户写给自己的作业指令，要带下去 ——
    # 例如「（使用时需更换产品信息处对应主图）」就是生图时的硬约束。
    sequence: list[int] = []
    if role == ROLE_DETAIL:
        for facts in images:
            order = trailing_sequence(Path(facts.relative_path).stem)
            if order is not None:
                sequence.append(order)
    return AssetGroup(
        folder=relative,
        role=role,
        labels=collect_labels(parts, clean_name or folder.name, images),
        images=images,
        notes=notes,
        sequence=sequence,
    )


def scan_folder(root) -> tuple[list[AssetGroup], list[Path], list[str], int]:
    """走一遍目录树。

    返回（素材组, 参数表候选, 跳过的文件, 扫描到的图片数）。
    """
    root = Path(root).resolve()
    if not root.is_dir():
        raise NotADirectoryError(f'不是目录：{root}')

    groups: list[AssetGroup] = []
    workbooks: list[Path] = []
    skipped: list[str] = []
    image_total = 0

    for current, dir_names, file_names in os.walk(root):
        dir_names[:] = sorted(
            name for name in dir_names
            if not name.startswith('.') and not name.startswith('~$'))
        folder = Path(current)
        images: list[ImageFacts] = []
        for name in sorted(file_names):
            if name.startswith('.') or name.startswith('~$'):
                continue
            suffix = Path(name).suffix.lower()
            if suffix in WORKBOOK_SUFFIXES:
                workbooks.append(folder / name)
                continue
            if suffix not in IMAGE_SUFFIXES:
                continue
            facts = read_image_facts(folder / name, root)
            if facts is None:
                skipped.append(str((folder / name).relative_to(root).as_posix()))
                continue
            images.append(facts)
        if images:
            image_total += len(images)
            groups.append(build_group(root, folder, images))

    return groups, workbooks, skipped, image_total
