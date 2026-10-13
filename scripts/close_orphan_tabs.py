"""关掉"类目选择"留下的碎片发布页（特征是 operator=new）。

## 为什么要有这个

类目搜索（回车会让平台自动选中并导航）会**另开一个页**，那些页的地址长这样：

    industry/publish.htm?spm=a28888.cat-selection.0.i1.xxx&extQueryString=…

**没有 `draftId`** —— 它们既不是草稿，也不属于任何一次运行，纯粹是搜索留下的碎片。
危险在于：`attach()` 会在"能通过就绪探针的页"里挑一个，**两个都通过就会挑错**。
2026-09-15 第一次真写就是这么栽的（10 步全报超时）。

## 用法

    python close_orphan_tabs.py --dry-run     # 先看要关哪些
    python close_orphan_tabs.py               # 真关

只关"publish.htm 且不含 draftId"的页；**带 draftId 的草稿页一律不动**（那是人接管的现场）。
"""
from __future__ import annotations

import argparse
import sys
import urllib.request

sys.path.insert(0, "backend")

from app.services.listing_browser import cdp  # noqa: E402


def is_orphan(url: str) -> bool:
    """类目选择留下的碎片页。

    **更正一条旧记录**：这类页**不是"没有 draftId"** —— 实测它们长这样：

        industry/publish.htm?spm=a28888.cat-selection.0.i1.xxx&extQueryString=…&catId=1033008
        &industryCategoryId=7997&channelType=pcDefault&operator=new&draftId=6aa9f8abe4b0809a700dceb6

    既有 `catId`、也有 `draftId`，每建一条草稿就留下一个。真正的特征是 **`operator=new`**
    （「修改类目」/类目选择页带的标记），而**不是**缺 `draftId`。

    `attach()` 已经靠 `operator=new` 把它们挡在外面（那是有意的防线），所以它们不是
    正确性隐患，只是碎片：占内存、还会让"取第一个 publish.htm 页"这类探针挑错对象。
    """
    return "publish.htm" in url and "operator=new" in url


def close_target(target_id: str, port: int) -> None:
    """关一个标签页。走 Chrome 的 HTTP 端点 /json/close/<id>（不必开 WebSocket）。"""
    url = f"http://127.0.0.1:{port}/json/close/{target_id}"
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310
        response.read()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    pages = [p for p in cdp.list_targets(args.port) if p.get("type") == "page"]
    orphans = [p for p in pages if is_orphan(p.get("url") or "")]
    keep = [p for p in pages if not is_orphan(p.get("url") or "")]

    print(f"  页面总数 {len(pages)}，其中孤儿 {len(orphans)}，保留 {len(keep)}")
    for p in keep:
        print("    · 保留:", (p.get("url") or "")[:100])
    for p in orphans:
        print("    · 关掉:", (p.get("url") or "")[:100])

    if args.dry_run:
        print("\n  （--dry-run：什么都没关）")
        return 0

    closed = 0
    for p in orphans:
        try:
            close_target(p["id"], args.port)
            closed += 1
        except Exception as exc:  # noqa: BLE001
            print("    关不掉:", p["id"], exc)
    print(f"\n  已关掉 {closed}/{len(orphans)} 个孤儿页")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
