"""从 p4p 首页「商品洞察」模块里**按 DOM 结构**抽同行对比数据。

## 为什么必须是"按结构"，不能"切文字"

2026-09-16 我先是把整块文字的 `innerText` 拼出来切一刀，结果**数字粘连**：

    文字里读到：「商品跃迁数40 较行业均值↓ 297天」
    按结构实读：`商品跃迁数` = 40，`较行业均值` = **↓ 29**
                后面那个「7天破零率」的「7天」被粘了进来

**"297 天"是一个不存在的数字。** 它还长得特别像真的 ——
如果拿它去下经营判断，会得出"行业均值比我们高 297 天"这种荒谬但读起来很专业的结论。

所以：**只认结构里成对的「标签 + 数值」**，不认一整段文字。

## 实测到的结构（2026-09-16，p4p `krumppageid=100185`）

同行对比卡（`StatCard`）：

    h3[class*=StatCard-stat-card-title]   指标名（新品数 / 成长品数 / 爆品数）
    div[class*=StatCard-stat-card-value]  **我们的值**
    span[class*=StatCard-stat-label]      标签（同行均值 / 同行月均消耗 / 品均GMV）
    span[class*=StatCard-stat-number]     对应数值（与上面的标签按顺序配对）

机会卡（`OpportunityCard`）：

    div[class*=OpportunityCard-stat-label]      指标名
    div[class*=OpportunityCard-stat-value]      **我们的值**
    span[class*=OpportunityCard-change-label]   "较行业均值"
    span[class*=OpportunityCard-change-value]   **对比值**（`↓ 29` 这种）
      └ 类名里带 `OpportunityCard-down` / `up` 表示方向 —— **不要从箭头字符猜方向**

## 口径提醒

这些是**聚合的同行均值**，不是具体竞品明细。它回答"同行平均什么样"，
回答不了"谁在跟我抢这个词"。别把它当成竞品档案用。
"""
from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, Field

# 按结构抽：每个数值都从它自己的元素上取，绝不从整段文字里切。
EXTRACT_JS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const q = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const txt = (el) => el ? norm(el.textContent || '') : '';

  // 从某个元素**往上**找到第一个满足条件的祖先。
  // 为什么要往上找：实测 h3（指标名）的**直接父元素只装了标题**，
  // 数值和标签在更高的祖先里。写死 parentElement 会抽出一堆空字段。
  // 只往上找第一个 —— 再往上就会把**别的卡片**也圈进来。
  const ascendTo = (el, ok, maxUp) => {
    let node = el;
    for (let i = 0; i < (maxUp || 6) && node; i++) {
      if (ok(node)) return node;
      node = node.parentElement;
    }
    return null;
  };

  // 模块定位：同时含"商品洞察"和"同行"的最小元素
  let root = null, bestLen = Infinity;
  for (const el of document.querySelectorAll('*')) {
    const t = norm(el.textContent || '');
    if (t.includes('商品洞察') && t.includes('同行') && t.length < bestLen) {
      root = el; bestLen = t.length;
    }
  }
  if (!root) return {found: false};

  // ---- 同行对比卡：指标名 + 我们的值 + (标签, 数值) 成对 ----
  const peer_cards = [];
  for (const title of q('[class*="StatCard-stat-card-title"]', root)) {
    const card = ascendTo(title, (n) =>
      n.querySelector('[class*="StatCard-stat-card-value"]') &&
      n.querySelector('[class*="StatCard-stat-label"]'), 8);
    if (!card) continue;
    const labels = q('[class*="StatCard-stat-label"]', card);
    const numbers = q('[class*="StatCard-stat-number"]', card);
    peer_cards.push({
      metric: txt(title),
      our_value: txt(card.querySelector('[class*="StatCard-stat-card-value"]')),
      peers: labels.map((label, i) => ({
        label: txt(label),
        value: numbers[i] ? txt(numbers[i]) : null,
      })),
    });
  }

  // ---- 机会卡：指标名 + 我们的值 + 较行业均值（方向看类名，不看箭头字符）----
  const opportunities = [];
  for (const h4 of q('[class*="OpportunityCard-opportunity-title"]', root)) {
    const card = ascendTo(h4, (n) => n.querySelector('[class*="OpportunityCard-stat-label"]'), 8);
    if (!card) continue;
    const rows = q('[class*="OpportunityCard-stat-label"]', card).map((label) => {
      const row = ascendTo(label, (n) =>
        n.querySelector('[class*="OpportunityCard-stat-value"]') &&
        n.querySelector('[class*="OpportunityCard-change-value"]'), 4) || label.parentElement || card;
      const change = row.querySelector('[class*="OpportunityCard-change-value"]');
      const cls = change ? String(change.className || '') : '';
      return {
        metric: txt(label),
        our_value: txt(row.querySelector('[class*="OpportunityCard-stat-value"]')),
        compare_label: txt(row.querySelector('[class*="OpportunityCard-change-label"]')),
        compare_value: txt(change),
        direction: /OpportunityCard-down/.test(cls) ? 'down'
                 : /OpportunityCard-up/.test(cls) ? 'up' : 'unknown',
      };
    });
    opportunities.push({
      title: txt(h4),
      description: txt(card.querySelector('[class*="OpportunityCard-opportunity-description"]')),
      metrics: rows,
    });
  }

  return {
    found: true,
    page_href: String(location.href || '').slice(0, 200),
    peer_cards: peer_cards,
    opportunities: opportunities,
    pathway: q('[class*="OfferInsightWeight"]', root).map(txt).filter(Boolean),
    read_at: new Date().toISOString(),
  };
})()
"""


class PeerValue(BaseModel):
    label: str
    value: str | None = None


class PeerCard(BaseModel):
    metric: str
    our_value: str | None = None
    peers: list[PeerValue] = Field(default_factory=list)

    def peer(self, label: str) -> str | None:
        """按标签取同行值。**取不到就返回 None** —— 不拿别的标签顶替。"""
        for item in self.peers:
            if item.label == label:
                return item.value
        return None


class OpportunityMetric(BaseModel):
    metric: str
    our_value: str | None = None
    compare_label: str = ""
    compare_value: str | None = None
    direction: str = "unknown"  # up / down / unknown —— 来自类名，不是箭头字符


class Opportunity(BaseModel):
    title: str = ""
    description: str = ""
    metrics: list[OpportunityMetric] = Field(default_factory=list)


class InsightSnapshot(BaseModel):
    """一次「商品洞察」的读数。**带读的时间** —— 这类数据是快照，不是常量。"""

    found: bool = False
    page_href: str = ""
    read_at: str = ""
    peer_cards: list[PeerCard] = Field(default_factory=list)
    opportunities: list[Opportunity] = Field(default_factory=list)
    pathway: list[str] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)

    def card(self, metric: str) -> PeerCard | None:
        return next((c for c in self.peer_cards if c.metric == metric), None)


# 每次读数都要挂上的口径提醒 —— 这些是"读到了数"之后最容易忘记的事。
DEFAULT_CAVEATS = (
    "这是**聚合的同行均值**，不是具体竞品明细：它回答「同行平均什么样」，"
    "回答不了「谁在跟我抢这个词」。",
    "数据量很小（几个指标），不足以做「前排 N 条的共性统计」。",
    "口径由平台决定 —— 它给什么就是什么，字段含义以页面上的原文为准。",
)


def parse_insight(raw: dict, *, read_at: str | None = None) -> InsightSnapshot:
    """把 `EXTRACT_JS` 的返回归一成快照。**纯函数**：同输入同输出。

    容忍缺字段（页面改版是常态）：缺的留空，不抛异常，也不编值。
    """
    if not isinstance(raw, dict) or not raw.get("found"):
        return InsightSnapshot(found=False, caveats=list(DEFAULT_CAVEATS))

    def as_list(value) -> list:
        return value if isinstance(value, list) else []

    peer_cards: list[PeerCard] = []
    for item in as_list(raw.get("peer_cards")):
        if not isinstance(item, dict):
            continue
        metric = str(item.get("metric") or "").strip()
        if not metric:
            continue  # 没有指标名的卡片留着没意义 —— 数值无归属
        peers = [
            PeerValue(label=str(p.get("label") or "").strip(),
                      value=(str(p.get("value")).strip() if p.get("value") is not None else None))
            for p in as_list(item.get("peers"))
            if isinstance(p, dict) and str(p.get("label") or "").strip()
        ]
        peer_cards.append(PeerCard(
            metric=metric,
            our_value=(str(item.get("our_value")).strip() if item.get("our_value") else None),
            peers=peers,
        ))

    opportunities: list[Opportunity] = []
    for item in as_list(raw.get("opportunities")):
        if not isinstance(item, dict):
            continue
        metrics = []
        for m in as_list(item.get("metrics")):
            if not isinstance(m, dict):
                continue
            name = str(m.get("metric") or "").strip()
            if not name:
                continue
            direction = str(m.get("direction") or "unknown")
            metrics.append(OpportunityMetric(
                metric=name,
                our_value=(str(m.get("our_value")).strip() if m.get("our_value") else None),
                compare_label=str(m.get("compare_label") or "").strip(),
                compare_value=(str(m.get("compare_value")).strip() if m.get("compare_value") else None),
                direction=direction if direction in ("up", "down") else "unknown",
            ))
        opportunities.append(Opportunity(
            title=str(item.get("title") or "").strip(),
            description=str(item.get("description") or "").strip(),
            metrics=metrics,
        ))

    return InsightSnapshot(
        found=True,
        page_href=str(raw.get("page_href") or ""),
        read_at=read_at or str(raw.get("read_at") or datetime.now(timezone.utc).isoformat(timespec="seconds")),
        peer_cards=peer_cards,
        opportunities=opportunities,
        pathway=[str(x) for x in as_list(raw.get("pathway")) if str(x).strip()],
        caveats=list(DEFAULT_CAVEATS),
    )


def render(snapshot: InsightSnapshot) -> str:
    """给人看的读法。**每个数都标出它是从哪个标签取的**，方便核对。"""
    if not snapshot.found:
        return "没读到「商品洞察」模块（页面可能还没渲染完）。"
    lines = [f"读数时间：{snapshot.read_at}", f"页面：{snapshot.page_href}", ""]
    lines.append("同行对比（我们 vs 同行）：")
    for card in snapshot.peer_cards:
        pairs = "  ".join(f"{p.label}={p.value}" for p in card.peers)
        lines.append(f"  · {card.metric}：我们={card.our_value}    {pairs}")
    if snapshot.opportunities:
        lines.append("")
        lines.append("商品营销机会：")
        for group in snapshot.opportunities:
            lines.append(f"  【{group.title}】{group.description[:60]}")
            for m in group.metrics:
                # `compare_value` 自己已经带了箭头字符（如「↓ 29」），
                # 这里只补一个**方向词**，不要再画一遍箭头 —— 否则会读成「↓ ↓ 29」。
                word = {"down": "低于", "up": "高于", "unknown": "方向未知"}[m.direction]
                lines.append(
                    f"      {m.metric}：我们={m.our_value}"
                    f"    {m.compare_label}={m.compare_value}（{word}行业均值）"
                )
    if snapshot.pathway:
        lines.append("")
        lines.append("平台给的成长路径：" + " / ".join(snapshot.pathway))
    lines.append("")
    lines.append("⚠️ 口径：")
    lines.extend(f"  - {c}" for c in snapshot.caveats)
    return "\n".join(lines)
