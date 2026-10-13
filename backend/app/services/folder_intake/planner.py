"""把扫到的素材组挂靠成「待上架的商品候选」。

scanner 只读事实，这里下判断。判断的核心有两件事：

1. **一个品类目录下的素材 = 一个商品候选。** 目录里的套号层（1、2、3…）是
   同一品类的多套备选主图，不是多个商品。

2. **同一目录下的素材可能分裂成两个候选。** 因为文件名里的品名可以推翻目录归类：
   `食品类包装彩盒/3/茶叶盒定制01.jpg` 命中了「茶叶」，而茶叶礼盒起订量 500、
   食品类包装盒起订量 1000 —— 报价口径不一样，不能混。这时拆成两个候选，
   并且必须问用户。

凡是拆过的、改过口径的、没把握的，一律进 questions。宁可多问一句，
不要让用户在上架之后才发现起订量写错了。
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from .models import (
    CONFIDENCE_EXACT,
    ROLE_DETAIL,
    ROLE_MAIN,
    AssetGroup,
    IntakePlan,
    ListingCandidate,
)
from .scanner import scan_folder
from .semantics import is_set_folder, match_category, resolve_across_labels, strip_noise
from .workbook import find_workbook, read_parameter_workbook

UNMATCHED = '__unmatched__'


def category_folder_of(folder: str) -> str:
    """找出这组主图属于哪个品类目录。

    「彩盒类图片/3C数码彩盒主图/1」-> 「彩盒类图片/3C数码彩盒主图」
    末段是套号就往上退一层，否则它自己就是品类目录。
    """
    parts = [piece for piece in str(folder).split('/') if piece]
    if not parts:
        return ''
    if is_set_folder(parts[-1]) and len(parts) >= 2:
        return '/'.join(parts[:-1])
    return str(folder)


def major_of(category_folder: str, row) -> str:
    """大类取参数表里的，参数表没有才从路径猜。"""
    if row is not None and row.major:
        return row.major
    parts = [piece for piece in str(category_folder).split('/') if piece]
    if len(parts) >= 2:
        return strip_noise(parts[-2]) or parts[-2]
    return strip_noise(parts[0]) if parts else ''


def display_name_of(category_folder: str, labels: list[str], row) -> str:
    """给人看的名字。优先用用户自己的叫法，其次参数表的名字。"""
    parts = [piece for piece in str(category_folder).split('/') if piece]
    if parts:
        cleaned = strip_noise(parts[-1])
        if cleaned:
            return cleaned
    if labels:
        return labels[0]
    return row.name if row is not None else category_folder


def group_main_sets(main_groups, categories) -> dict[tuple, dict]:
    """按（品类目录, 对上的参数行）分组。

    用参数行而不是品类目录做键，正是为了让「茶叶盒」从「食品类包装彩盒」里
    分裂出来 —— 同一个目录，两个不同的报价口径。
    """
    buckets: dict[tuple, dict] = {}
    for group in main_groups:
        folder = category_folder_of(group.folder)
        match = resolve_across_labels(group.labels or [folder], categories)
        row = match.row
        key = (folder, row.row_number if row is not None else UNMATCHED)
        entry = buckets.setdefault(key, {
            'folder': folder,
            'match': match,
            'groups': [],
            'labels': [],
        })
        entry['groups'].append(group)
        for label in group.labels:
            if label not in entry['labels']:
                entry['labels'].append(label)
        # 同一目录里可能有的组命中了更具体的品名，保留得分最高的那次判断
        if match.score > entry['match'].score:
            entry['match'] = match
    return buckets


def attach_detail(group: AssetGroup, candidate_folders: list[str]) -> str | None:
    """给一个详情页组找归属。

    先看祖先里有没有现成的品类目录（`高端礼盒主图/高端礼盒详情页` 就挂得上去）；
    找不到就放宽到"上一级下面只有唯一品类"（`画册类图片/画册类详情页`）；
    还是多个品类并列，就返回 None 交给用户 —— `彩盒类图片/彩盒详情页` 下面挂着
    9 个品类，谁也不知道它是给哪个写的（实测它内容是 3C 数码盒的，但路径上没有任何
    线索，这种只能问）。
    """
    parts = [piece for piece in str(group.folder).split('/') if piece]
    for depth in range(len(parts), 0, -1):
        prefix = '/'.join(parts[:depth])
        if prefix in candidate_folders:
            return prefix
    for depth in range(len(parts) - 1, 0, -1):
        prefix = '/'.join(parts[:depth])
        siblings = [folder for folder in candidate_folders
                    if folder == prefix or folder.startswith(prefix + '/')]
        if len(siblings) == 1:
            return siblings[0]
        if len(siblings) > 1:
            return None
    return None


def category_conflict_note(category_folder: str, group: AssetGroup, categories) -> str | None:
    """判断文件名里的品名有没有推翻它所在目录的归类。

    只有「文件名给出了确定的、且与目录不同的另一个品类」才算冲突 —— 因为只有这时
    报价口径才真的变了。下面这些都不算冲突：

      · 文件名和目录名指向同一行（`3c数码盒01.jpg` 落在 `3C数码彩盒主图/` 里）
      · 文件名只剩形态词、定不了品类（`各类包装礼盒01.jpg`）
      · 文件名本身没语义，取的是目录名（`2021.11.5.主图01.jpg`）

    真正要报的是 `食品类包装彩盒/3/茶叶盒定制01.jpg` 这种：目录说 1000 起订，
    文件名说茶叶礼盒 500。光把它拆成两个候选还不够，得让人看见为什么拆。
    """
    parts = [piece for piece in str(category_folder).split('/') if piece]
    if not parts or not group.labels:
        return None
    folder_label = strip_noise(parts[-1])
    file_label = group.labels[0]
    if not folder_label or not file_label or file_label == folder_label:
        return None

    file_match = match_category(file_label, categories)
    if file_match.confidence != CONFIDENCE_EXACT or file_match.row is None:
        return None
    folder_match = match_category(folder_label, categories)
    if folder_match.row is not None and folder_match.row.row_number == file_match.row.row_number:
        return None

    folder_display = folder_match.row.display if folder_match.row else '未定'
    folder_moq = folder_match.row.minimum_order if folder_match.row else None
    return (
        f'口径要你定：「{group.folder}」的文件名叫「{file_label}」，'
        f'按它算成 {file_match.row.display}（起订量 {file_match.row.minimum_order}），'
        f'但目录归类是 {folder_display}（起订量 {folder_moq if folder_moq is not None else "?"}）。'
        f'按哪个走？')


def candidate_questions(candidate: ListingCandidate, category_folder: str,
                        categories) -> list[str]:
    """列出这个候选上架前必须由人回答的问题。"""
    questions: list[str] = []
    match = candidate.match
    if match.row is None:
        questions.append(
            f'「{candidate.display_name}」的品类没定下来：{match.reason}。'
            f'品类决定起订量和工艺，必须你指定。')
    elif match.confidence != CONFIDENCE_EXACT:
        questions.append(
            f'「{candidate.display_name}」的品类是推断的（{match.confidence}）：{match.reason}。请确认。')
        if match.alternatives:
            questions.append(
                f'「{candidate.display_name}」的备选品类：{"、".join(match.alternatives)}。')

    if match.row is not None and match.row.pricing:
        questions.append(
            f'「{candidate.display_name}」的价格需要你给 —— 参数表写的是「{match.row.pricing}」。')

    if len(candidate.main_sets) > 1:
        folders = '、'.join(group.folder.rsplit('/', 1)[-1] for group in candidate.main_sets)
        questions.append(
            f'「{candidate.display_name}」有 {len(candidate.main_sets)} 套备选主图（{folders}），'
            f'需要指定用哪一套，或者每套各开一个链接。')

    if not candidate.detail_groups:
        questions.append(f'「{candidate.display_name}」没有详情页素材，上架前需要补齐或确认不要详情页。')

    for group in candidate.main_sets:
        note = category_conflict_note(category_folder, group, categories)
        if note and note not in questions:
            questions.append(note)
    return questions


def build_plan(root) -> IntakePlan:
    """一个文件夹 -> 一份上架方案。"""
    root = Path(root).resolve()
    groups, workbook_paths, skipped, image_total = scan_folder(root)

    workbook_name = None
    categories: list = []
    plan = IntakePlan(root=str(root), scanned_files=image_total, skipped_files=skipped)

    workbook_path = find_workbook(root) if not workbook_paths else workbook_paths[0]
    if workbook_path is not None:
        workbook_name = workbook_path.relative_to(root).as_posix()
        rows, error = read_parameter_workbook(workbook_path)
        if error:
            plan.questions.append(f'参数表没读成：{error}。起订量和工艺需要你补。')
        else:
            categories = rows
    else:
        plan.questions.append('文件夹里没有找到参数表（.xlsx）。起订量和工艺需要你补。')

    plan.workbook_name = workbook_name
    plan.categories = categories

    main_groups = [group for group in groups if group.role == ROLE_MAIN]
    detail_groups = [group for group in groups if group.role == ROLE_DETAIL]

    buckets = group_main_sets(main_groups, categories)
    folder_to_indexes: dict[str, list[int]] = {}
    # 同一个目录分裂出多个候选时（茶叶盒落在食品类包装彩盒里），
    # 光用目录名说不清谁是谁，得把品类名补上。
    per_folder = Counter(folder for folder, _ in buckets)

    for (folder, _), entry in buckets.items():
        match = entry['match']
        name = display_name_of(folder, entry['labels'], match.row)
        if per_folder[folder] > 1 and match.row is not None:
            name = f'{name} · {match.row.name}'
        candidate = ListingCandidate(
            key=f'{folder or "root"}#{match.row.row_number if match.row else "unknown"}',
            display_name=name,
            major=major_of(folder, match.row),
            match=match,
            source_folder=folder,
            main_sets=sorted(entry['groups'], key=lambda item: item.folder),
            derived_from=[group.folder for group in entry['groups']],
        )
        for group in entry['groups']:
            for note in group.notes:
                if note not in candidate.notes:
                    candidate.notes.append(note)
        plan.candidates.append(candidate)
        folder_to_indexes.setdefault(folder, []).append(len(plan.candidates) - 1)

    candidate_folders = list(folder_to_indexes)
    for group in detail_groups:
        target = attach_detail(group, candidate_folders)
        if target is None or target not in folder_to_indexes:
            plan.loose_groups.append(group)
            plan.questions.append(
                f'详情页「{group.folder}」（{group.count} 张）不属于任何一个品类 —— '
                f'它所在那层的下面有多个品类，路径上看不出是给谁写的。请你指定归属。')
            continue
        indexes = folder_to_indexes[target]
        chosen = plan.candidates[indexes[0]]
        chosen.detail_groups.append(group)
        if len(indexes) > 1:
            plan.questions.append(
                f'详情页「{group.folder}」挂到了「{chosen.display_name}」，'
                f'但同一目录下还有别的品类（{"、".join(plan.candidates[i].display_name for i in indexes[1:])}），'
                f'请确认挂对了。')
        for note in group.notes:
            if note not in chosen.notes:
                chosen.notes.append(note)

    for candidate in plan.candidates:
        candidate.questions = candidate_questions(
            candidate, candidate.source_folder, categories)

    covered = {candidate.match.row.name for candidate in plan.candidates if candidate.match.row}
    missing = [row.name for row in categories if row.name not in covered]
    if missing:
        plan.questions.append(
            f'参数表里这些品类在文件夹里没有素材：{"、".join(missing)}。'
            f'要上这些链接的话，需要先补图或生图。')

    return plan
