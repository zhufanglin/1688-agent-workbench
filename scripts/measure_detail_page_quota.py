"""量出「过一次滑块之后，能连着读多少条商品详情页」，**并且受预算台账管**。

## 它回答什么

一次过门能读多少条 —— 这个数字决定补录模块的形状（能量几十条 → 按批量设计；
只能读几条 → 就是零星补录，别为它写复杂队列）。

2026-09-18 首测：**58 次连续加载 / 50 件不同商品 / 0 次被拦**。
★ 但那是**单次观测**，而且 **50 是主动停的地方、不是被拦的地方**（上限未知）——
所以它**不是额度**，是预算的依据。见 `detail_budget` 模块头的完整理由。

## 所以现在受台账管（三件事）

1. **按自然日累计**：`--limit` 是「想读多少」，实际取 `min(limit, 今天还剩下的)`；
2. **撞线降档**：批量读取中撞到验证码 → 立即停 + **挂起** + 降一档（档位持久）；
3. **挂起后只能先探测**：`--probe-only` 探 1 件，`ok` 才解除挂起。

## 它怎么跑

在**同一个标签页**里顺着导航（不新开一堆标签），每件之间留间隔。
每件读完立刻判定：

| 判定 | 含义 | 动作 |
|---|---|---|
| `ok` | 拿到 `window.context.result.data` | 记一笔，继续 |
| `captcha` | 又给验证码了 | **立刻停**，记 `NEEDS_HUMAN` |
| `other` | 既没数据也没验证码（打回页 / 空壳） | **立刻停**，记原因 |

★ **铁律：滑块永不自动化。** 脚本不点、不滑、不重试 —— 撞到验证码就停，等人过门。

★ 顺手落一张 **cookie 快照**（只读）：它是**基线**。等哪天真失效了再取一张 diff，
就能定位「通行到底挂在哪个 cookie 上（或者根本不挂 cookie）」。
⚠️ 它**不是**「有效期」—— 理由见 `client_browser.summarize_cookies` 的说明。

用法：
    python scripts/measure_detail_page_quota.py --limit 10
    python scripts/measure_detail_page_quota.py --probe-only     # 探通道通不通
    python scripts/measure_detail_page_quota.py --reset-tier     # 人工放宽档位
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.collector import client_browser, detail_budget  # noqa: E402
from app.services.listing_browser import cdp  # noqa: E402

CHECK = r"""JSON.stringify((() => {
  const d = window.context && window.context.result && window.context.result.data;
  const op = d && d.Root && d.Root.fields && d.Root.fields.dataJson
             && d.Root.fields.dataJson.orderParamModel
             && d.Root.fields.dataJson.orderParamModel.orderParam;
  const sh = d && d.shippingServices && d.shippingServices.fields;
  const txt = document.body ? document.body.innerText : '';
  return {
    href: location.href,
    title: document.title.slice(0, 50),
    readyState: document.readyState,
    hasData: !!d,
    isCaptcha: document.title.indexOf('验证码') >= 0 || txt.indexOf('拖动滑块') >= 0,
    textLen: txt.length,
    beginNum: op ? op.beginNum : null,
    deliveryLimit: sh ? (sh.deliveryLimitText || null) : null
  };
})())"""


def first_tab(port: int) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=6) as r:
        pages = [t for t in json.loads(r.read()) if t.get("type") == "page"]
    if not pages:
        raise SystemExit("CDP 上没有页面 —— 浏览器没起？")
    return pages[0]


def classify(info: dict) -> str:
    if info.get("hasData"):
        return "ok"
    if info.get("isCaptcha"):
        return "captcha"
    return "other"


def already_read(storage: Path) -> set[str]:
    """已经读过的不再读（两种证据都算）。

    ★ 只认一种的话，重跑会把同一批商品再打开一遍 —— 既浪费通行证、
    又让「连读多少条」这个数虚高。
    """
    seen: set[str] = set()
    for pattern, key in (("detail-page-fields-*.json", "offers"), ("detail-quota-*.json", "rows")):
        for path in storage.glob(pattern):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001  证据文件坏了不该把整个脚本带下去
                continue
            if key == "offers":
                seen |= set(data.get("offers") or {})
            else:
                seen |= {
                    row["offer_id"] for row in (data.get("rows") or [])
                    if isinstance(row, dict) and row.get("kind") == "ok"
                }
    return seen


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=19223)
    ap.add_argument("--limit", type=int, default=10, help="想读多少条（实际取今日剩余额度）")
    ap.add_argument("--gap", type=float, default=5.0, help="每件之间的间隔秒数")
    ap.add_argument("--wait", type=float, default=22.0, help="单件最长等待秒数")
    ap.add_argument("--offers", nargs="*", default=[], help="直接给商品号")
    ap.add_argument("--from-batch", default="backend/data/storage/api-collect-batch-20260917-175442.json")
    ap.add_argument("--out", default="backend/data/storage")
    ap.add_argument("--probe-only", action="store_true",
                    help="只探 1 件：通行证还在不在（撞线挂起后的唯一出口）")
    ap.add_argument("--reset-tier", action="store_true",
                    help="把档位放宽回最高档 —— **这是人的判断**，所以只在命令行显式给")
    args = ap.parse_args(argv[1:])

    storage = ROOT / args.out
    budget_path = storage / detail_budget.BUDGET_FILENAME
    state = detail_budget.load_state(budget_path)

    if args.reset_tier:
        detail_budget.reset_tier(state, reason="人在命令行显式放宽")
        detail_budget.save_state(budget_path, state)
        print(f"已放宽档位 → {detail_budget.describe(state)}")
        return 0

    print(f"台账：{detail_budget.describe(state)}")
    if state.load_warning:
        print(f"⚠️ {state.load_warning}")

    cookies = client_browser.passport_snapshot(args.port)
    if cookies.get("error"):
        print(f"⚠️ cookie 快照没读到（不影响读数）：{cookies['error']}")
    else:
        print(f"cookie 快照：{cookies['count']} 个（会话级 {len(cookies['session_level'])}）"
              f"，最早到期 {cookies['earliest_expiry_name'] or '（没有持久的）'}"
              f" {cookies['earliest_expiry_at']}")

    plan = detail_budget.plan_allowance(state, args.limit, probe=args.probe_only)
    if not plan.ok:
        print()
        print(f"⛔ 不给额度：{plan.note}")
        detail_budget.save_state(budget_path, state)
        return 4
    print(f"→ {plan.note}")

    if args.offers:
        wanted = list(args.offers)[: args.allow]
    else:
        batch = json.loads((ROOT / args.from_batch).read_text(encoding="utf-8"))
        seen = already_read(storage)
        wanted = [e["offerId"] for e in batch["cross_word"] if e["offerId"] not in seen][: plan.allow]
    if not wanted:
        print("没有可读的商品（都给过了）。")
        detail_budget.save_state(budget_path, state)
        return 0

    print(f"待试 {len(wanted)} 件｜间隔 {args.gap}s")
    print()

    tab = first_tab(args.port)
    session = cdp.CdpSession(tab["webSocketDebuggerUrl"], timeout=40.0)
    rows: list[dict] = []
    outcome = "ok"
    started = time.time()
    try:
        for index, offer_id in enumerate(wanted, 1):
            url = f"https://detail.1688.com/offer/{offer_id}.html"
            session.send("Page.navigate", {"url": url})
            deadline = time.time() + args.wait
            info: dict = {}
            while time.time() < deadline:
                time.sleep(1.5)
                try:
                    raw = session.evaluate(CHECK)
                    info = json.loads(raw) if isinstance(raw, str) else raw
                except Exception as exc:  # noqa: BLE001  单件读不出来不该终止整轮
                    info = {"error": f"{type(exc).__name__}: {str(exc)[:60]}"}
                    continue
                if offer_id in str(info.get("href") or ""):
                    if info.get("hasData") or info.get("isCaptcha"):
                        break
            kind = classify(info)
            rows.append({"n": index, "offer_id": offer_id, "kind": kind,
                         "beginNum": info.get("beginNum"),
                         "deliveryLimit": info.get("deliveryLimit"),
                         "title": info.get("title"), "href": str(info.get("href"))[:90]})
            mark = {"ok": "✅", "captcha": "🚧", "other": "❓"}[kind]
            extra = f" 起订量={info.get('beginNum')} 发货={info.get('deliveryLimit')}"
            print(f"  {mark} 第 {index:>2} 件 {offer_id} {kind}{extra}")
            if kind != "ok":
                outcome = kind
                print()
                print(f"⛔ 在第 {index} 件停下（{kind}）—— **不重试**。")
                if kind == "captcha":
                    print("   需要人过一次滑块 → 状态记 NEEDS_HUMAN（不是失败）。")
                else:
                    print(f"   既没数据也不是验证码；href={str(info.get('href'))[:120]}")
                break
            if index < len(wanted):
                time.sleep(args.gap)
    finally:
        session.close()

    elapsed = time.time() - started
    ok_count = sum(1 for row in rows if row["kind"] == "ok")

    # ---- 记账 ------------------------------------------------------------
    if args.probe_only:
        last = rows[-1] if rows else {"kind": "other", "offer_id": ""}
        detail_budget.note_probe(state, kind=last["kind"], offer_id=last["offer_id"])
    else:
        if ok_count:
            detail_budget.note_loads(state, ok_count)
        blocked = [row for row in rows if row["kind"] != "ok"]
        if blocked:
            # ★ 降档只发生在**批量读取过程中撞线** —— 那说明「读得太多/太快」，
            #   而档位要管的正是"批次多大"。若一条都读不了（通道本身不通），
            #   降档解决不了任何问题，那是「要人处理」。
            detail_budget.note_block(state, kind=blocked[0]["kind"], offer_id=blocked[0]["offer_id"])
    detail_budget.save_state(budget_path, state)

    print()
    print(f"结果：连读成功 {ok_count} 件后"
          f"{'遇到 ' + outcome if outcome != 'ok' else '仍然正常'}｜"
          f"总耗时 {elapsed:.0f}s（平均 {elapsed / max(len(rows), 1):.1f}s/件）")
    print(f"台账（跑完）：{detail_budget.describe(state)}")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = storage / f"detail-quota-{stamp}.json"
    out.write_text(json.dumps({
        "_note": ("「过一次滑块之后能连读多少条」的实测记录。"
                  "★ 撞到验证码**立刻停、不重试**（铁律：滑块永不自动化）。"
                  "★ 这是单次观测；换时间/换 IP 可能不同，**别当成恒定的额度** —— "
                  "额度由 detail_budget 台账（按日累计 + 撞线降档）决定，不由这个文件决定。"),
        "_captured_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "mode": "probe" if args.probe_only else "batch",
        "gap_seconds": args.gap,
        "outcome": outcome,
        "ok_count": ok_count,
        "elapsed_seconds": round(elapsed, 1),
        "budget_after": state.as_dict(),
        "cookies": cookies,
        "rows": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"证据已落盘: {out}")
    return 0 if outcome == "ok" else 3


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
