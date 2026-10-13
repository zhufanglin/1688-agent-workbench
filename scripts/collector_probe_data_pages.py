"""逐页试：卖家后台里哪些页面**真的能拿到数据**。

## 为什么要有这个

2026-09-16 实测发现风控是**按域 / 按接口**做的，不是全有全无：

* `www.1688.com`（买家前台）→ 整页 deny（`cloud_ip_bl`）
* `sycm.1688.com`（生意参谋）→ 骨架放行，**接口被接管**（返回 HTML 而非 JSON）
* `work.1688.com`（工作台首页）→ 正常
* `p4p.1688.com`（投流后台）→ **完全可用**

所以"哪些页能用"这件事**只能一页一页试出来**，不能从域名推断。
这个脚本就是那个试的过程，产出「哪些页真能取数」的清单 —— 那是 1.11 的验收物。

## 怎么用

    python scripts/collector_probe_data_pages.py --port 19222 --dry-run
    python scripts/collector_probe_data_pages.py --port 19222

## 它做什么、不做什么

**做**：对每一个候选页 —— 新开/复用标签 → 加载 → 等固定秒数 → 读三件事：
① 骨架（节点数）② 数据（表格/画布数 + 文本里的数字样本）③ 有没有命中 `cloud_ip_bl` 或
那句「响应格式错误或 code 不为 0」。

**不做**：**不点页面上的任何东西**（不点菜单、不点按钮、不点订购）。
不关标签页。不填表、不提交。

## 判据（怎么算"能取数"）

| 判定 | 条件 |
|---|---|
| `BLOCKED` | 落到 punish / deny 页，或 URL 里带 `cloud_ip_bl` |
| `SHELL` | 骨架出来了，但出现「响应格式错误或 code 不为 0」，或基本没有数字 |
| `DATA` | 有表格/画布，且文本里有像样的数字，且没有上面的报错 |
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "backend")

from app.services.collector.browser import (  # noqa: E402
    RefusedByPlatform,
    find_or_open_tab,
    guard_against_block,
)
from app.services.listing_browser import cdp  # noqa: E402

# 候选页清单。来源：work.1688.com 首页实读到的链接（见采集-风控边界实测报告 第 1 条）。
CANDIDATES: list[tuple[str, str]] = [
    ("工作台首页",        "https://work.1688.com/"),
    ("投流后台",          "https://p4p.1688.com/main.html"),
    ("商品体检",          "https://work.1688.com/?_path_=sellerPro/2017sellerbase_offer/checkCenter"),
    ("新品成长",          "https://work.1688.com/?_path_=sellerPro/2017sellerbase_offer/goods_growth"),
    ("镇店之宝",          "https://work.1688.com/?_path_=sellerPro/2017sellerbase_offer/zhendianzhibao"),
    ("商品管理(新)",      "https://work.1688.com/?_path_=sellerPro/2017sellerbase_offer/shasngpinguanlinew"),
    ("AI数字员工",        "https://work.1688.com/?_path_=sellerPro/jingying/offer_operation"),
    ("诊断分析(供应链星级)", "https://work.1688.com/?_path_=sellerPro/gongyinglianxingji/xingji"),
    ("商机市场",          "https://work.1688.com/?_path_=sellerPro/2017sellerbase_offer/jihui"),
    ("商机广场",          "https://work.1688.com/?_path_=sellerPro/zhaogongchang/xunjiashangji"),
    ("生意参谋·竞争",     "https://sycm.1688.com/ms/compete/shopMonitor"),
    ("生意参谋·市场",     "https://sycm.1688.com/ms/rival/informationBoard"),
    ("生意参谋·流量",     "https://sycm.1688.com/ms/flow/overview"),
    ("生意参谋·爆款实验室", "https://sycm.1688.com/ms/lab/laboratory/category"),
]

READ_JS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const text = norm(document.body ? document.body.innerText : '');
  return {
    title: String(document.title || '').slice(0, 80),
    href: String(location.href || '').slice(0, 200),
    nodes: document.querySelectorAll('*').length,
    tables: document.querySelectorAll('table, [class*="table"], [class*="Table"], canvas').length,
    numbers: (text.match(/\d[\d,\.]{2,}/g) || []).slice(0, 10),
    broken: text.includes('响应格式错误') || text.includes('code 不为 0'),
    head: text.slice(0, 220),
  };
})()
"""


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="逐页试：哪些后台页真能取数（只读，不点任何东西）")
    parser.add_argument("--port", type=int, default=9222)
    parser.add_argument("--wait", type=float, default=9.0, help="每页加载后等多久")
    parser.add_argument("--out", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv[1:])

    print(f"逐页试水：{len(CANDIDATES)} 个候选页")
    print(f"  端口：{args.port}    每页等 {args.wait} 秒")
    print("  对平台：**只读** —— 每页只加载一次、读一次 DOM；**不点任何东西**；不关标签页")
    if args.dry_run:
        print("\n要试的页：")
        for name, url in CANDIDATES:
            print(f"  · {name:<22} {url}")
        print(f"\n--dry-run：什么都还没做。预计耗时约 {int(len(CANDIDATES) * (args.wait + 4))} 秒。")
        return 0

    try:
        cdp.browser_version(port=args.port)
    except Exception as error:  # noqa: BLE001
        print(f"\n连不上调试端口 {args.port}：{error}", file=sys.stderr)
        return 3

    results: list[dict] = []
    for index, (name, url) in enumerate(CANDIDATES, start=1):
        print(f"\n[{index}/{len(CANDIDATES)}] {name}")
        row: dict = {"name": name, "url": url}
        try:
            target = find_or_open_tab(args.port, url)
            ws_url = target.get("webSocketDebuggerUrl")
            if not ws_url:
                row.update(verdict="ERROR", note="标签页没有调试地址")
            else:
                session = cdp.CdpSession(ws_url, timeout=40.0)
                try:
                    time.sleep(args.wait)
                    state = guard_against_block(session, what=name)
                    info = session.evaluate(READ_JS)
                    row.update(info)
                    href = str(info.get("href") or "")
                    if "cloud_ip_bl" in href or "punish" in href:
                        row["verdict"] = "BLOCKED"
                        row["note"] = "落在拦截页上"
                    elif info.get("broken"):
                        row["verdict"] = "SHELL"
                        row["note"] = "出现「响应格式错误或 code 不为 0」"
                    elif info.get("tables") and len(info.get("numbers") or []) >= 4:
                        row["verdict"] = "DATA"
                        row["note"] = "有表格/画布且有数字"
                    else:
                        row["verdict"] = "SHELL"
                        row["note"] = f"表格 {info.get('tables')} / 数字 {len(info.get('numbers') or [])} 个"
                finally:
                    session.close()
        except RefusedByPlatform as refused:
            row.update(verdict="BLOCKED", note=str(refused)[:120])
        except Exception as error:  # noqa: BLE001
            row.update(verdict="ERROR", note=f"{type(error).__name__}: {str(error)[:120]}")

        verdict = row.get("verdict")
        mark = {"DATA": "✅ 能取数", "SHELL": "⚠️ 只有壳", "BLOCKED": "⛔ 被拦", "ERROR": "❓ 出错"}.get(verdict, "?")
        print(f"  {mark}  {row.get('note','')}")
        if verdict == "DATA":
            print(f"  标题：{row.get('title')}   数字样本：{(row.get('numbers') or [])[:6]}")
        results.append(row)

    print("\n" + "=" * 78)
    print("清单（1.11 的验收物）")
    print("=" * 78)
    for row in results:
        mark = {"DATA": "✅", "SHELL": "⚠️", "BLOCKED": "⛔", "ERROR": "❓"}.get(row.get("verdict"), "?")
        print(f"  {mark} {row['name']:<24} {row.get('verdict','?'):<8} {row.get('note','')[:60]}")

    tally = {}
    for row in results:
        tally[row.get("verdict")] = tally.get(row.get("verdict"), 0) + 1
    print(f"\n合计：{tally}")

    out = Path(args.out) if args.out else Path("backend/data/storage") / f"backend-data-pages-{int(time.time())}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"原始记录已写到 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
