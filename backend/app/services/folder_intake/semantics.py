"""从目录名和文件名里读出「这是哪个品类」。

用户的文件夹没有 schema，但命名是有惯例的：

    彩盒类图片 / 3C数码彩盒主图 / 1 / 2021.11.22-3c数码盒定制01.jpg
      大类          品类        套号      日期 + 具体品名 + 序号

这个模块把这套惯例还原成结构化判断，而且**清楚自己在哪一步是猜的**。

一个真实例子，也是必须处理对的那个：

    彩盒类图片 / 食品类包装彩盒 / 3 / 2021.11.18茶叶盒定制01.jpg

目录说是食品类包装盒（起订量 1000），文件名说是茶叶盒 —— 实际该按茶叶礼盒算，
起订量 500。所以文件名比目录名可信，只要它命中了具体品类词。但这类跨类推断
改变了报价口径，必须交给用户确认，不能默默改。
"""

from __future__ import annotations

import re

from .models import (
    CONFIDENCE_EXACT,
    CONFIDENCE_LIKELY,
    CONFIDENCE_UNCLEAR,
    CONFIDENCE_WEAK,
    ROLE_DETAIL,
    ROLE_MAIN,
    CategoryMatch,
    CategoryRow,
)

# 具体品类词：命中就能定品类，权重最高。
STRONG_WORDS = (
    '月饼', '茶叶', '茶', '面条', '挂面', '酒', '食品', '零食', '化妆品', '美妆',
    '护肤品', '电子产品', '电子', '数码', '3c', '画册', '宣传册', '说明书',
    '折页', '彩页', '单页', '吊牌', '单据', '标签', '不干胶', '服装',
)
# 形态词：能定"是盒子还是册子"，但定不了具体品类。
MEDIUM_WORDS = ('礼盒', '彩盒', '包装盒', '包装', '盒子')
# 修饰词：锦上添花，单靠它定不了任何事。
WEAK_WORDS = (
    '高端', '创意', '其它', '其他', '圣诞', '节日', '通用', '各类', '系列', '精品',
)

WORD_WEIGHTS = {}
for _word in STRONG_WORDS:
    WORD_WEIGHTS[_word] = 10
for _word in MEDIUM_WORDS:
    WORD_WEIGHTS[_word] = 4
for _word in WEAK_WORDS:
    WORD_WEIGHTS[_word] = 1

STRONG_SCORE = 10
MEDIUM_SCORE = 4

# 这些词说明不了任何品类，只说明这张图是干什么用的，去掉再看。
NOISE_WORDS = (
    '主图', '图片', '照片', '拍摄', '实拍', '定制', '订制', '设计', '案例', '样品',
    '效果图', '模板', '详情页', '详情', '新增', '展示', '预览', '新版', '第二套',
)

# 剥掉用途词之后，名字尾巴上常留一个连接词：`高端食品和定制主图` -> `高端食品和`。
# 它不携带语义，留着会让显示名很奇怪。
TRAILING_PARTICLES = ('和', '与', '及', '的', '之', '跟', '同', '以及')

DETAIL_MARKERS = ('详情页', '详情', '长图', '图文详情')
DETAIL_FOLDER_NAMES = ('images', 'img', 'detail')

DATE_PATTERN = re.compile(r'\d{4}\s*[.\-/年]\s*\d{1,2}(?:\s*[.\-/月]\s*\d{1,2})?\s*[日号]?')
SET_SUFFIX = re.compile(r'第\s*[一二三四五六七八九十百\d]+\s*套')
# 尾部序号可能连排：`主图03-02`、`_01`、`定制01`。整串一起吃掉。
TRAILING_INDEX = re.compile(r'(?:[-_—]?\d{1,3})+\s*$')
BRACKET_PATTERN = re.compile(r'[（(]([^（()）]*)[）)]')
SEQUENCE_PATTERN = re.compile(r'(\d{1,3})(?!.*\d)')
SET_FOLDER_PATTERN = re.compile(r'^(?:第\s*[一二三四五六七八九十百\d]+\s*套|\d{1,2})$')


def strip_noise(text: str) -> str:
    """把文件名/目录名压成只剩品类语义的部分。

    日期、尾部序号、「主图」「定制」这类用途词全部剥掉：
    `2021.11.22-3c数码盒定制01` -> `3c数码盒`
    `2021.11.15主图03-02`       -> ``        （剥完什么都不剩，说明该回退看目录名）
    """
    if not text:
        return ''
    result = str(text)
    result = DATE_PATTERN.sub('', result)
    result = SET_SUFFIX.sub('', result)
    result = TRAILING_INDEX.sub('', result)
    for word in NOISE_WORDS:
        result = result.replace(word, '')
    for separator in ('-', '_', '—', '+', '.', '、', ' '):
        result = result.replace(separator, '')
    result = result.strip()
    while result and result[-1] in TRAILING_PARTICLES:
        result = result[:-1]
    return result.strip()


def extract_notes(text: str) -> tuple[str, list[str]]:
    """把目录名括号里的内容抽出来。那是用户写给自己的作业指令。

    `彩盒详情页（使用时需更换产品信息处对应主图）`
        -> clean=`彩盒详情页`, notes=[`使用时需更换产品信息处对应主图`]
    """
    if not text:
        return '', []
    notes = [item.strip() for item in BRACKET_PATTERN.findall(str(text)) if item.strip()]
    return BRACKET_PATTERN.sub('', str(text)).strip(), notes


def detect_role(parts: list[str]) -> str:
    """判断一个目录装的是主图还是详情页。看它自己和祖先目录名。"""
    joined = ' '.join(parts).lower()
    if any(marker in joined for marker in DETAIL_MARKERS):
        return ROLE_DETAIL
    leaf = parts[-1].strip().lower() if parts else ''
    if leaf in DETAIL_FOLDER_NAMES:
        return ROLE_DETAIL
    return ROLE_MAIN


def is_set_folder(name: str) -> bool:
    """判断目录是不是"第 N 套"这种套号层。"""
    return bool(SET_FOLDER_PATTERN.match(str(name).strip()))


def trailing_sequence(name: str) -> int | None:
    """取文件名或目录名里最后一个数字，用作详情页屏序。"""
    found = SEQUENCE_PATTERN.findall(str(name))
    return int(found[-1]) if found else None


def weighted_hits(text: str) -> list[tuple[str, int]]:
    """找出文本里命中的品类词及其权重。

    做一次包含消歧：命中「茶叶」时不再单独计「茶」，否则同一个意思得两次分。
    """
    if not text:
        return []
    lowered = str(text).lower()
    hits = [word for word in WORD_WEIGHTS if word in lowered]
    kept = [word for word in hits
            if not any(word != other and word in other for other in hits)]
    return [(word, WORD_WEIGHTS[word]) for word in kept]


def match_category(label: str, categories: list[CategoryRow]) -> CategoryMatch:
    """把语义名对上参数表里的某一行。

    打分为命中词权重之和。最高分并列时判为 unclear —— 用户起的名字真有可能
    同时指两个品类，这种时候让用户选，比替用户蒙一个安全。
    """
    if not label or not categories:
        return CategoryMatch(None, CONFIDENCE_UNCLEAR, '没有可用语义或参数表为空',
                             label_used=label)

    hits = weighted_hits(label)
    if not hits:
        return CategoryMatch(None, CONFIDENCE_UNCLEAR, f'「{label}」里没有可识别的品类词',
                             label_used=label)

    scored: list[tuple[int, CategoryRow]] = []
    for row in categories:
        target = row.name.lower()
        total = sum(weight for word, weight in hits if word in target)
        if total:
            scored.append((total, row))
    if not scored:
        matched = '、'.join(word for word, _ in hits)
        return CategoryMatch(None, CONFIDENCE_UNCLEAR,
                             f'「{label}」命中了 {matched}，但参数表里没有对应品类',
                             label_used=label)

    scored.sort(key=lambda item: (-item[0], item[1].row_number))
    best_score = scored[0][0]
    winners = [row for score, row in scored if score == best_score]
    hit_words = '、'.join(word for word, _ in hits)
    if len(winners) > 1:
        return CategoryMatch(
            None, CONFIDENCE_UNCLEAR,
            f'「{label}」命中了 {hit_words}，有 {len(winners)} 个品类同样匹配（{best_score} 分）',
            label_used=label, score=best_score,
            alternatives=[row.display for row in winners])

    if best_score >= STRONG_SCORE:
        confidence = CONFIDENCE_EXACT
    elif best_score >= MEDIUM_SCORE:
        confidence = CONFIDENCE_LIKELY
    else:
        confidence = CONFIDENCE_WEAK
    return CategoryMatch(
        winners[0], confidence,
        f'「{label}」命中 {hit_words}，对上 {winners[0].display}（{best_score} 分）',
        label_used=label, score=best_score,
        alternatives=[row.display for _, row in scored[1:3]])


def resolve_across_labels(labels: list[str], categories: list[CategoryRow]) -> CategoryMatch:
    """在「文件名 → 目录名 → 父目录名」这条链上找出最可信的那个判断。

    两条规则，顺序不能换：

    1. 只要有一级命中了具体品类词（exact），就用它。文件名比目录名可信 ——
       「食品类包装彩盒/3/茶叶盒定制」是茶叶礼盒，不是食品类包装盒。
    2. 没有 exact 时，用得分最高的那一级。这时上级目录反而更具体 ——
       「食品类包装彩盒/1/各类包装礼盒定制」里，盘子里只剩形态词，
       而父目录名直接说了是食品类。

    注意规则 1 优先于规则 2：茶叶盒（10 分）要压过父目录的食品类包装彩盒（14 分），
    因为前者是"具体到什么品类"，后者是"具体到哪个盒子"。
    """
    ordered = [label for label in labels if label]
    if not ordered:
        return CategoryMatch(None, CONFIDENCE_UNCLEAR, '路径里没有可用语义')

    matches = [(label, match_category(label, categories)) for label in ordered]
    for _, match in matches:
        if match.confidence == CONFIDENCE_EXACT:
            return match

    best_label, best_match = matches[0]
    for label, match in matches:
        if match.score > best_match.score:
            best_label, best_match = label, match
    return best_match
