"""文件夹摄入（folder intake）的数据结构。

用户丢进来一个文件夹，里面是「已经分好类的图片 + 一张基本参数表」。
这里定义的是**从文件夹里读出来的东西**，以及**据此推断出的上架候选**。

推断必须可追溯：每条结论都带来源和置信度。凡是猜的，一律进 questions
交给用户拍板 —— 这个模块不替用户决定任何事实。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 置信度：exact 命中具体品类词；likely 只有形态词命中；weak 只是勉强沾边；
# unclear 候选并列或无命中。只有 exact 允许自动沿用，其余都要人看一眼。
CONFIDENCE_EXACT = 'exact'
CONFIDENCE_LIKELY = 'likely'
CONFIDENCE_WEAK = 'weak'
CONFIDENCE_UNCLEAR = 'unclear'

ROLE_MAIN = 'main'
ROLE_DETAIL = 'detail'


@dataclass
class ImageFacts:
    """一张图的客观事实。只记读到的，不猜。"""

    relative_path: str
    width: int
    height: int
    byte_size: int
    image_format: str

    @property
    def is_square(self) -> bool:
        return self.height > 0 and abs(self.width / self.height - 1) <= 0.02

    @property
    def megapixels(self) -> float:
        return round(self.width * self.height / 1_000_000, 2)


@dataclass
class AssetGroup:
    """同一个目录下的连续图片，构成一组素材（一套主图，或一个详情页）。"""

    folder: str
    role: str
    labels: list[str] = field(default_factory=list)
    images: list[ImageFacts] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    sequence: list[int] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.images)

    @property
    def sizes(self) -> str:
        shapes = {f'{item.width}×{item.height}' for item in self.images}
        return ' / '.join(sorted(shapes))

    @property
    def first_label(self) -> str:
        return self.labels[0] if self.labels else ''


@dataclass
class CategoryRow:
    """参数表里的一行：一个能定制的品类。"""

    row_number: int
    major: str
    name: str
    material: str = ''
    has_insert: str = ''
    minimum_order: int | None = None
    crafts: list[str] = field(default_factory=list)
    pricing: str = ''
    note: str = ''

    @property
    def display(self) -> str:
        return f'{self.major} / {self.name}' if self.major else self.name


@dataclass
class CategoryMatch:
    """把一个语义名字对上参数表某一行的结果。"""

    row: CategoryRow | None
    confidence: str
    reason: str
    label_used: str = ''
    score: int = 0
    alternatives: list[str] = field(default_factory=list)

    @property
    def is_reliable(self) -> bool:
        return self.confidence == CONFIDENCE_EXACT


@dataclass
class ListingCandidate:
    """一个待上架的商品候选。

    来源是文件夹里一个「品类」目录（可能带多个套号），详情页就近挂靠。
    """

    key: str
    display_name: str
    major: str
    match: CategoryMatch
    source_folder: str = ''
    main_sets: list[AssetGroup] = field(default_factory=list)
    detail_groups: list[AssetGroup] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    derived_from: list[str] = field(default_factory=list)

    @property
    def main_image_count(self) -> int:
        return sum(group.count for group in self.main_sets)

    @property
    def detail_image_count(self) -> int:
        return sum(group.count for group in self.detail_groups)

    @property
    def minimum_order(self) -> int | None:
        return self.match.row.minimum_order if self.match.row else None

    @property
    def crafts(self) -> list[str]:
        return list(self.match.row.crafts) if self.match.row else []

    @property
    def blocked(self) -> bool:
        """缺了就没法进入上架流程的项。"""
        return not self.main_sets or self.match.row is None


@dataclass
class IntakePlan:
    """一个文件夹的完整解读结果。"""

    root: str
    workbook_name: str | None = None
    categories: list[CategoryRow] = field(default_factory=list)
    candidates: list[ListingCandidate] = field(default_factory=list)
    loose_groups: list[AssetGroup] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    scanned_files: int = 0
    skipped_files: list[str] = field(default_factory=list)

    @property
    def blocked_candidates(self) -> list[ListingCandidate]:
        return [item for item in self.candidates if item.blocked]
