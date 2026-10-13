"""在**真实发布页**上读一次类目属性，生成一份属性模板。

为什么非得有这个工具：执行器写类目属性**必须先有模板**。没有模板时申请阶段
就被 `409 plan_blocked` 挡下（`没有「X」的属性模板，无法自动填类目属性`）——
这是**刻意的**：宁可跑不动，也不往页面上灌平台不认的值（属性是买家筛选用 的，
填错等于花钱买了个搜不到的属性）。

而 `backend/app/services/listing_browser/category_templates/` 里现在只有
`paper-box.json` 一份。也就是说**每上一个新类目，都得先建一份模板** ——
此前这件事没有工具，只能手写。这个脚本就是那个工具。

模板不是猜的，是**从真实发布页上读出来的**：
  * 走 1688 自己的「新建商品」流程（`select.htm` → 选商品类型与类目 →
    确认类目继续完善），和真跑一次上架的前半段完全一样；
  * `cat-prop-id` 是平台给的稳定编号，比按名字匹配可靠；
  * 下拉的选项要**打开它**才读得到（懒加载），所以逐个点开、读完按 Esc 收掉。

**只读**：不填值、不保存、不发布。

    python scripts/build_category_template.py \
        --category "包装 > 图文印刷 > 宣传画册" --slug catalog

读完会问要不要落盘（`--write` 直接落）。落盘位置就是执行器读模板的那个目录，
所以落完再跑一遍，`409` 就没了。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402
from app.services.listing_browser.drivers import (  # noqa: E402
    ATTR_OPTIONS,
    CdpBrowserDriver,
    attr_control,
)

TEMPLATE_DIR = (PROJECT_ROOT / "backend" / "app" / "services" / "listing_browser"
                / "category_templates")

# 读属性项本身：编号、名字、必填、控件类型、当前值。
# 注意 `.decorate-cat-prop` 是"每个属性项"，不是容器 —— 用 querySelector
# 只会拿到第一条（踩过），必须 querySelectorAll 遍历。
READ_PROPS = r"""
(() => {
  const out = { categoryPath: null, items: [] };
  const namer = document.querySelector('.module-cat-namer');
  if (namer) {
    out.categoryPath = (namer.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 200);
  }
  for (const item of document.querySelectorAll('.decorate-cat-prop')) {
    const labelWrap = item.querySelector('.nak-label');
    const labelEl = item.querySelector('.ind-label-span') || labelWrap;
    const name = labelEl ? (labelEl.textContent || '').replace(/\s+/g, '').trim() : '';
    if (!name) continue;
    const star = labelWrap ? labelWrap.querySelector('em') : null;
    const picked = [...item.querySelectorAll('.next-select-values em')]
      .map(e => (e.textContent || '').trim()).filter(Boolean);
    const typed = [...item.querySelectorAll('input')]
      .map(i => (i.value || '').trim()).filter(Boolean);
    out.items.push({
      id: item.getAttribute('cat-prop-id') || '',
      name: name,
      kind: item.getAttribute('cat-prop-type') || '',
      required: !!star && (star.textContent || '').indexOf('*') >= 0,
      // 组合框（能打字过滤的）里面会有 input —— 用它来猜 free_input。
      // 这只是**猜**，所以下面写模板时会把它标出来。
      has_input: !!item.querySelector('input'),
      current: (picked.length ? picked : typed).slice(0, 6),
    });
  }
  return out;
})()
"""


def read_options(driver, session, prop_id: str, settle: float) -> list[str]:
    """打开一条属性的下拉，把**当前可见**的选项读出来。

    读不到完整的：长列表（实测「工艺」99 项）是虚拟化渲染的，屏幕上只有十几条。
    所以这里取的是"实测可见项" —— 够用来做"值在不在选项里"的第一道关，
    不足以宣称这是全集。模板里会把这件事写进 `note`。
    """
    try:
        box = cdp.element_center(session, attr_control(prop_id))
        session.click(box["x"], box["y"])
    except cdp.CdpError:
        return []
    time.sleep(settle)
    options = driver._read_attr_options(session)          # noqa: SLF001
    driver._press_escape(session)                          # noqa: SLF001
    time.sleep(0.3)

    seen: list[str] = []
    for item in options:
        text = (item.get("text") or "").strip()
        if text and text not in seen:
            seen.append(text)
    return seen


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="读真实发布页 → 生成类目属性模板")
    parser.add_argument("--category", required=True,
                        help="平台类目路径，如 '包装 > 图文印刷 > 宣传画册'")
    parser.add_argument("--product-type", default="现货")
    parser.add_argument("--slug", required=True, help="模板文件名（不含 .json）")
    parser.add_argument("--cdp-port", type=int, default=9222)
    parser.add_argument("--settle", type=float, default=1.2,
                        help="打开下拉后等多久再读（默认 1.2s）")
    parser.add_argument("--write", action="store_true", help="直接落盘（不加就只打印）")
    args = parser.parse_args()

    driver = CdpBrowserDriver(args.cdp_port, "")
    try:
        print(f"=== 打开「{args.category}」的空白发布表单（只读，不填不存）===")
        facts = driver.open_new_product(args.product_type, args.category)
        print(f"  落在：{str(facts.get('url'))[:110]}")
        print(f"  页面类目：{facts.get('category_name')}")

        session = driver._page()                          # noqa: SLF001
        raw = session.evaluate(READ_PROPS) or {}
        print(f"  页面显示的类目树：{raw.get('categoryPath')}")
        items = raw.get("items") or []
        print(f"  属性项 {len(items)} 条")
        if not items:
            print("  一条都没读到 —— 页面可能没渲染完，别急着写模板。")
            return 2

        attributes: list[dict] = []
        for index, item in enumerate(items, 1):
            kind = item.get("kind") or ""
            options: list[str] = []
            if kind == "select":
                options = read_options(driver, session, item["id"], args.settle)
            flag = "必填" if item.get("required") else "选填"
            shown = "、".join(options[:5]) + ("…" if len(options) > 5 else "")
            print(f"  {index:>2}. {item['name']:<12} [{flag}·{kind or '?'}] "
                  f"id={item['id']:<6} 选项 {len(options):>2} 个 {shown}")
            attributes.append({
                "id": item["id"],
                "name": item["name"],
                "required": bool(item.get("required")),
                "kind": kind or "input",
                # free_input 是**猜**的（看控件里有没有 input），标出来别当事实用。
                "free_input": bool(item.get("has_input")) if kind == "select" else False,
                "options": options,
                "current_value": item.get("current") or [],
            })

        template = {
            "category_path": [part.strip() for part in args.category.split(">") if part.strip()],
            "observed_on": date.today().isoformat(),
            "note": ("本文件由 scripts/build_category_template.py 从真实发布页读出。"
                     "options 是**实测可见项**：长下拉（如「工艺」）是虚拟化渲染的，"
                     "屏幕上只有十几条，不代表全集；free_input 是按控件结构推测的。"
                     "所以「值不在选项里」只能当第一道关，不能当定论。"),
            "attributes": attributes,
        }

        dest = TEMPLATE_DIR / f"{args.slug}.json"
        print()
        print(f"  模板：{len(attributes)} 条属性，其中 "
              f"{sum(1 for a in attributes if a['required'])} 条必填")
        print(f"  落盘位置：{dest}")
        if args.write:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"  已写入 {dest.name}")
        else:
            print("  （没加 --write，只打印不落盘）")
        return 0
    finally:
        # `driver.close()` 只断开调试会话，**不关标签页** —— 这是全项目的约定
        # （执行器永不关页：那可能就是人要接管的现场）。所以这里也留着，
        # 由下一次运行开头的"清空白表单页"那一步收掉。
        try:
            driver.close()
            print("  已断开调试会话（页面留着，符合'不关页'的约定）")
        except Exception as error:                        # noqa: BLE001
            print(f"  收尾有点问题（不影响结果）：{error}")


if __name__ == "__main__":
    raise SystemExit(main())
