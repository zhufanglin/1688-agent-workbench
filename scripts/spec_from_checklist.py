"""把《包装类商品手动上架清单.xlsx》转成批量执行的规格文件。

    python scripts/spec_from_checklist.py                 # 打印 + 写规格
    python scripts/spec_from_checklist.py --out x.json

为什么要有这一步（而不是直接在脚本里写 22 个 item）：

1. **清单是唯一事实来源。** 商品文件夹、起订量、标题、主图顺序、详情页这几列
   都是人已经定好的；把它们手抄进代码，就等于有了第二份事实，两份迟早不一致。
   所以这里只做**转换 + 校验**，不新增判断。
2. **主图套下标不手抄。** 清单写的是 `彩盒类图片/3C数码彩盒主图/1` 这样的文件夹，
   而 `build_draft_request` 要的是整数下标。手抄下标是典型的"看起来对、错了很难发现"，
   所以按 `group.folder` 精确匹配去**算**出来；算不出就报错，不猜。
3. **主图顺序按 token 解析，不硬编码文件名。** 清单里两处标了
   "文件名排序会乱：按 01→02→03→4→05 手挑" —— 那是顺序要求，不是文件名清单。
   所以解析成 token 再去这套素材里找**唯一**匹配；一个 token 命中多个或零个都报错。
   （首图决定搜索结果展示位，排错的代价是展示错图。）

清单里**没给**的东西一律保持空白，交给执行器记成"待给值"：
  单价（列是空的）、尺寸与重量（列是空的）。
**不替清单补数字** —— 价格必须是商家给的，工具不猜。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND = PROJECT_ROOT / "backend"
sys.path.insert(0, str(BACKEND))

MATERIALS = PROJECT_ROOT.parent / "20260723包装类图片及基本订制参数"
CHECKLIST = PROJECT_ROOT.parent / "包装类商品手动上架清单.xlsx"

# 清单的「建议分类」列写的是业务名（"3C数码类包装盒"），不是平台类目路径。
# 平台类目不能从业务名推 —— 参数表写"3C数码类包装盒"而平台上它在"纸盒"里，
# 拿业务名去匹配永远匹配不上。所以按清单自己的「后台填写要点」那一页说的来：
#   类目 = 包装 > 纸类包装容器 > 纸盒，商品类型 = 现货
PLATFORM_CATEGORY_BY_PREFIX = {
    "彩盒类图片": "包装 > 纸类包装容器 > 纸盒",
    "画册类图片": "包装 > 图文印刷 > 宣传画册",
}

# 详情页模板列（人的说法）→ 素材里的实际文件夹。清单只给标题，
# 文件夹名带替换说明/在子目录里，所以这层对应关系必须显式写出来。
DETAIL_FOLDER_BY_LABEL = {
    "彩盒详情页": "彩盒类图片/彩盒详情页（使用时需更换产品信息处对应主图）/images",
    "高端礼盒详情页": "彩盒类图片/高端礼盒主图/高端礼盒详情页",
    "画册类详情页": "画册类图片/画册类详情页/images",
}


def _token_order(raw: str, images: list[str], where: str) -> list[str] | None:
    """把「按 01→02→03→4→05 手挑」解析成文件名列表。

    `raw` 里如果没提"排序会乱"，说明按文件名排就是对的 —— 返回 None 表示不用管。
    """
    if "乱" not in raw and "手挑" not in raw:
        return None
    tokens = re.findall(r"[0-9]+(?:-[0-9]+)?", raw.split("：", 1)[-1])
    if not tokens:
        raise ValueError(f"{where}：说了顺序会乱，但解析不出顺序 token（原文「{raw}」）")

    stems = {Path(name).stem: name for name in images}
    chosen: list[str] = []
    for token in tokens:
        hits = [name for stem, name in stems.items() if stem.endswith(token)]
        if len(hits) == 0:
            raise ValueError(f"{where}：顺序 token「{token}」在这套素材里找不到对应文件 "
                             f"（有 {sorted(images)}）")
        if len(hits) > 1:
            raise ValueError(f"{where}：顺序 token「{token}」匹配到多个文件 {sorted(hits)}"
                             f" —— 无法确定用哪个，请把清单里的写法写具体")
        if hits[0] in chosen:
            raise ValueError(f"{where}：顺序 token「{token}」重复命中 {hits[0]}")
        chosen.append(hits[0])
    return chosen


def build_spec(sheet) -> tuple[dict, list[str]]:
    problems: list[str] = []

    from app.services.folder_intake import build_plan

    plan = build_plan(MATERIALS)

    # 商品文件夹 → (candidate_key, main_set_index)。按 folder 精确匹配，不猜。
    by_folder: dict[str, tuple[str, int]] = {}
    for candidate in plan.candidates:
        for index, group in enumerate(candidate.main_sets or []):
            folder = (getattr(group, "folder", "") or "").strip("/")
            if folder:
                by_folder[folder] = (candidate.key, index)

    # 素材里每个文件夹的实际图片（用来解析顺序 token 与核对张数）
    folder_images: dict[str, list[str]] = {}
    for candidate in plan.candidates:
        for group in (candidate.main_sets or []):
            folder_images[(getattr(group, "folder", "") or "").strip("/")] = \
                [Path(image.relative_path).name for image in group.images]

    rows = list(sheet.iter_rows(values_only=True))
    header = [str(c).strip() if c is not None else "" for c in rows[0]]
    col = {name: i for i, name in enumerate(header)}
    for needed in ("序号", "商品文件夹", "起订量（PCS）", "主图上传顺序", "详情页模板", "建议标题"):
        if needed not in col:
            raise SystemExit(f"清单表头里没有「{needed}」列，无法转换（现有：{header}）")

    items: list[dict] = []
    for row in rows[1:]:
        if not row or row[col["序号"]] is None:
            continue
        seq = int(row[col["序号"]])
        folder = str(row[col["商品文件夹"]] or "").strip().strip("/")
        if not folder:
            continue
        where = f"第 {seq} 行（{folder}）"

        if folder not in by_folder:
            problems.append(f"{where}：素材里找不到这个文件夹，或它没被识别成一套主图")
            continue
        candidate_key, main_index = by_folder[folder]

        moq = row[col["起订量（PCS）"]]
        moq = int(moq) if moq not in (None, "") else None
        if moq is None:
            problems.append(f"{where}：起订量是空的 —— 起订量既当价格阶梯又是库存，不能猜")
            continue
        # 记下"自动匹配本来会认成哪个品类"，用来报告清单与自动匹配的分歧。
        # 不是要否决哪个，而是**把分歧摆出来** —— 两份事实不一致时最该做的是让人看见。
        _cand = next(c for c in plan.candidates if c.key == candidate_key)
        auto_match = _cand.match.row

        title = str(row[col["建议标题"]] or "").strip()
        if not title:
            problems.append(f"{where}：清单里没有建议标题，而标题必填")
            continue

        prefix = folder.split("/", 1)[0]
        category = PLATFORM_CATEGORY_BY_PREFIX.get(prefix)
        if not category:
            problems.append(f"{where}：不知道它属于哪棵类目树（前缀「{prefix}」没在映射表里）")
            continue

        order_raw = str(row[col["主图上传顺序"]] or "")
        try:
            order = _token_order(order_raw, folder_images.get(folder, []), where)
        except ValueError as error:
            problems.append(str(error))
            order = None

        detail_label = str(row[col["详情页模板"]] or "")
        detail_folder = ""
        for label, real in DETAIL_FOLDER_BY_LABEL.items():
            if label in detail_label:
                detail_folder = real
                break
        if detail_label and not detail_folder:
            problems.append(f"{where}：详情页模板「{detail_label}」没有对应的实际文件夹")
        elif detail_folder and detail_folder not in {
                (getattr(g, "folder", "") or "").strip("/")
                for c in plan.candidates
                for g in list(c.main_sets or []) + list(getattr(c, "detail_groups", None) or [])
        } and detail_folder not in {
                (getattr(g, "folder", "") or "").strip("/") for g in plan.loose_groups}:
            problems.append(f"{where}：详情页文件夹「{detail_folder}」在素材里不存在")

        long_category = str(row[col["建议分类"]] or "").strip() if "建议分类" in col else ""
        if not long_category:
            problems.append(f"{where}：清单里没有建议分类 —— 品类决定属性，不能猜")
            continue
        known = [r.name.strip() for r in plan.categories]
        if long_category not in known:
            problems.append(
                f"{where}：建议分类「{long_category}」在参数表里没有完全同名的行"
                f"（参数表有：{'、'.join(sorted(set(known)))}）")
            continue

        slug = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "-", folder.replace("/", "-")).strip("-")

        # ---- 单价 / 件重尺：清单里给了就用真的，没给才留占位 ----
        # **"填了没生效"比没填更坏**，所以这里立一条规矩：
        #   列是空的    → 照旧用显式占位值 / 记"待人工"，并在 note 里说清；
        #   列有值但读不懂 → **报错并跳过这一项**，绝不当作"没写"。
        price_raw = str(row[col["单价（元）"]] or "").strip() if "单价（元）" in col else ""
        if price_raw:
            try:
                price, tiers = _parse_price(price_raw, moq)
            except ValueError as error:
                problems.append(f"{where}：单价「{price_raw}」读不懂（{error}）—— 没有当成没填")
                continue
            price_note = f"单价来自清单（{len(tiers)} 档）"
        else:
            price, tiers = "9999.00", [{"quantity": moq, "price": "9999.00"}]
            price_note = "单价列空白 → 显式占位值 9999.00，发布前必须换真价"

        size_raw = str(row[col["尺寸与重量"]] or "").strip() if "尺寸与重量" in col else ""
        if size_raw:
            try:
                dimensions = _parse_dimensions(size_raw)
            except ValueError as error:
                problems.append(f"{where}：尺寸与重量「{size_raw}」读不懂（{error}）—— 没有猜")
                continue
            size_note = "件重尺来自清单"
        else:
            dimensions = None
            size_note = "件重尺列空白 → 待人工"

        item = {
            "name": f"{seq:02d}-{slug}",
            "seq": seq,
            "candidate": candidate_key,
            "main_set_index": main_index,
            "main_folder": folder,
            "platform_category": category,
            "category_hint": long_category,
            "product_type": "现货",
            "title_mode": "manual",
            "title": title,
            "price": price,
            "price_tiers": tiers,
            "stock": moq,
            "dimensions": dimensions,
            "category_attributes": {"原产国/地区": "中国"},
            "main_images_expect": len(folder_images.get(folder, [])),
            "note": f"起订量 {moq}；标题/顺序/详情页/品类均来自清单；{price_note}；{size_note}",
            "auto_category": (auto_match.name if auto_match else None),
        }
        if order:
            item["main_image_order"] = order
            item["note"] += "；主图顺序按清单指定"
        if detail_folder:
            item["detail_folder"] = detail_folder

        n = len(order) if order else item["main_images_expect"]
        if n != item["main_images_expect"]:
            problems.append(f"{where}：指定了 {n} 张顺序，但这套有 "
                            f"{item['main_images_expect']} 张")

        items.append(item)

    spec = {
        "source": CHECKLIST.name,
        "generated_from": "上架清单",
        "note": "不发布。单价与件重尺来自清单「单价（元）」「尺寸与重量」两列；"
                "这两列空着的行仍用显式占位值（单价 9999.00）并记「待人工」，发布前必须补真值",
        "items": items,
    }
    return spec, problems


_TIER_RE = re.compile(r"(\d+)\s*[:：=→]\s*(\d+(?:\.\d{1,2})?)")
_SIZE_RE = re.compile(r"(\d+)\s*[xX*×]\s*(\d+)\s*[xX*×]\s*(\d+)")


def _two_decimals(text: str) -> str:
    """价格统一成两位小数的字符串（平台的格式要求）。"""
    cleaned = text.strip()
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", cleaned):
        raise ValueError(f"「{cleaned}」不是数字，或小数超过两位")
    return f"{float(cleaned):.2f}"


def _parse_price(raw: str, moq: int) -> tuple[str, list[dict]]:
    """清单「单价（元）」→ (单价, 价格阶梯)。支持的写法就这两种，别的不猜：

        2.80                     一档：起订量 → 2.80
        1000:2.80 / 5000:2.20    两档；分隔符 `:` `：` `=` `→`，档间用 `/` `,` `;` `、`

    只写一个数字时，那一档的数量取**清单的起订量**（真实数据），不凭空定档位。
    """
    tiers = _TIER_RE.findall(raw)
    if tiers:
        parsed = [{"quantity": int(quantity), "price": _two_decimals(price)}
                  for quantity, price in tiers]
        parsed.sort(key=lambda tier: tier["quantity"])
        if parsed[0]["quantity"] < moq:
            raise ValueError(f"第一档数量 {parsed[0]['quantity']} 小于起订量 {moq}")
        return parsed[0]["price"], parsed
    single = _two_decimals(raw)
    return single, [{"quantity": moq, "price": single}]


def _parse_dimensions(raw: str) -> dict:
    """清单「尺寸与重量」→ 件重尺。支持的写法就这一种，别的不猜：

        20×15×8 / 120     长×宽×高（cm） / 重量（g）

    乘号可用 `x` `X` `*` `×`；重量可带 `g` 或不带。
    件重尺直接影响运费与买家体验，**猜不得** —— 读不懂就报错，不静默取个近似值。
    """
    parts = re.split(r"[/／]", raw, maxsplit=1)
    size = _SIZE_RE.search(parts[0])
    if not size:
        raise ValueError("尺寸要写成「长×宽×高」，例如 20×15×8")
    if len(parts) < 2:
        raise ValueError("还缺重量：用「/」隔开，例如 20×15×8 / 120（单位 g）")
    weight = re.search(r"(\d+(?:\.\d+)?)", parts[1])
    if not weight:
        raise ValueError("「/」后面要是重量数字（单位 g），例如 120")

    length, width, height = (int(value) for value in size.groups())
    grams = int(float(weight.group(1)))
    if not all(1 <= value <= 3000 for value in (length, width, height)):
        raise ValueError("边长要落在 1~3000 cm 之间")
    if not 1 <= grams <= 1_000_000:
        raise ValueError("重量要落在 1~1000000 g 之间")
    return {"length_cm": length, "width_cm": width, "height_cm": height, "weight_g": grams}


def main() -> int:
    parser = argparse.ArgumentParser(description="清单 xlsx → 批量规格 JSON")
    parser.add_argument("--out", default=str(PROJECT_ROOT / "scripts" / "batch-specs" / "20260916.json"))
    parser.add_argument("--checklist", default=str(CHECKLIST))
    args = parser.parse_args()

    from openpyxl import load_workbook

    workbook = load_workbook(args.checklist, data_only=True)
    sheet = workbook["上架清单"] if "上架清单" in workbook.sheetnames else workbook.worksheets[0]
    spec, problems = build_spec(sheet)

    print(f"清单：{Path(args.checklist).name}（工作表「{sheet.title}」，{sheet.max_row - 1} 行）")
    print(f"转出 {len(spec['items'])} 项：")
    for item in spec["items"]:
        flags = []
        if item.get("main_image_order"):
            flags.append("顺序指定")
        if item.get("detail_folder"):
            flags.append(f"详情 {len(item['detail_folder'].rstrip('/').split('/'))} 级目录")
        print(f"  {item['name']:<34} set={item['main_set_index']} "
              f"{item['price_tiers'][0]['quantity']:>4} 起订  "
              f"{len(item['title']):>2}字  {', '.join(flags) or '-'}")
        print(f"      {item['platform_category']}")
        if item.get("main_image_order"):
            print(f"      顺序：{item['main_image_order']}")

    if problems:
        print()
        print(f"⚠ {len(problems)} 处需要处理（**没有**猜着补）：")
        for problem in problems:
            print("   -", problem)
    else:
        print()
        print("✅ 全部行都转出来了，没有需要人补的项")

    clashes = [i for i in spec["items"]
               if i.get("auto_category") != i["category_hint"]]
    if clashes:
        print()
        print(f"ℹ {len(clashes)} 项：清单的「建议分类」与自动匹配不一致（本次**以清单为准**）：")
        for item in clashes:
            print(f"   {item['name']:<34} 清单={item['category_hint']}  "
                  f"自动={item.get('auto_category') or '（匹配不到，弃权）'}")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n规格已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
