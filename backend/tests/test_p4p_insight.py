"""p4p「商品洞察」的解析。

这一层的判据不是"能解析"，而是**不许把数字弄错**。
起因是一次真实事故级的教训：从整段文字里切数字，把 `↓ 29` 变成了 `↓ 297天`
（后面那个「7天破零率」的「7天」被粘上来了）—— **一个不存在的数字，而且长得特别像真的**。

所以这里测三件事：
  1. 标签与数值**按顺序配对**，不跨标签取数；
  2. 方向**取自类名**，不从箭头字符猜（字符可能被改版、也可能缺失）；
  3. 缺字段就留空，**不拿别的标签顶替**（`peer()` 取不到必须返回 None）。
"""
from __future__ import annotations

from app.services.collector.p4p_insight import (
    DEFAULT_CAVEATS,
    InsightSnapshot,
    parse_insight,
    render,
)

RAW = {
    "found": True,
    "page_href": "https://p4p.1688.com/main.html#!/boot-page?pageId=100185",
    "read_at": "2026-09-16T15:21:59Z",
    "peer_cards": [
        {"metric": "新品数", "our_value": "0",
         "peers": [{"label": "同行均值", "value": "3"},
                   {"label": "同行月均消耗", "value": "42"},
                   {"label": "品均GMV", "value": "0"}]},
        {"metric": "成长品数", "our_value": "40",
         "peers": [{"label": "同行均值", "value": "66"},
                   {"label": "同行月均消耗", "value": "557"},
                   {"label": "品均GMV", "value": "0"}]},
    ],
    "opportunities": [
        {"title": "商品营销机会",
         "description": "新品破零率待提升，建议使用新品加速",
         "metrics": [
             {"metric": "商品跃迁数", "our_value": "40", "compare_label": "较行业均值",
              "compare_value": "↓ 29", "direction": "down"},
             {"metric": "7天破零率", "our_value": "0 %", "compare_label": "较行业均值",
              "compare_value": "↓ 0 %", "direction": "down"},
         ]},
    ],
    "pathway": ["新品-成长品/爆品", "成长品-爆品"],
}


def test_peer_values_pair_with_their_own_labels():
    """标签和数值必须成对。错位会让「同行月均消耗」读到「同行均值」的数。"""
    snapshot = parse_insight(RAW)
    card = snapshot.card("成长品数")
    assert card is not None
    assert card.our_value == "40"
    assert card.peer("同行均值") == "66"
    assert card.peer("同行月均消耗") == "557"
    assert card.peer("品均GMV") == "0"


def test_absent_label_returns_none_instead_of_borrowing_another():
    """取不到就是 None。借别的标签的值顶上，是最难发现的那类错。"""
    snapshot = parse_insight(RAW)
    card = snapshot.card("新品数")
    assert card.peer("这个标签不存在") is None


def test_direction_comes_from_dom_class_not_the_arrow_character():
    """方向取自类名。箭头字符会改版、也可能缺 —— 从字符猜就会静默出错。"""
    snapshot = parse_insight(RAW)
    metric = snapshot.opportunities[0].metrics[0]
    assert metric.direction == "down"
    assert metric.compare_value == "↓ 29"


def test_unknown_direction_is_marked_unknown_not_guessed():
    raw = {"found": True, "opportunities": [
        {"metrics": [{"metric": "x", "compare_value": "↑ 5", "direction": "sideways"}]}
    ]}
    assert parse_insight(raw).opportunities[0].metrics[0].direction == "unknown"


def test_the_concatenation_bug_cannot_reappear():
    """回归：`↓ 29` 后面紧跟的「7天」不许被粘进来。

    这条是那个真实错误的守门人 —— 数出成对的标签/数值，就不会出现跨字段粘连。
    """
    snapshot = parse_insight(RAW)
    values = [m.compare_value for m in snapshot.opportunities[0].metrics]
    assert "↓ 29" in values
    assert "↓ 0 %" in values
    assert not any(v and "天" in v for v in values), (
        "compare_value 里出现了「天」—— 多半是又把别处的文字粘进来了"
    )


def test_empty_metric_names_are_dropped():
    """没有指标名的数值是无归属的数字 —— 留着会让人误以为它属于上一行。"""
    raw = {"found": True, "peer_cards": [
        {"metric": "", "our_value": "1", "peers": [{"label": "同行均值", "value": "2"}]},
        {"metric": "爆品数", "our_value": "0", "peers": []},
    ]}
    snapshot = parse_insight(raw)
    assert [c.metric for c in snapshot.peer_cards] == ["爆品数"]


def test_missing_module_returns_an_empty_snapshot_with_caveats():
    snapshot = parse_insight({"found": False})
    assert snapshot.found is False
    assert snapshot.peer_cards == []
    assert snapshot.caveats == list(DEFAULT_CAVEATS)


def test_garbage_input_never_raises():
    """页面改版时抽出来的东西可能是任何形状 —— 解析层不许抛。"""
    for bad in [None, {}, {"found": True}, {"found": True, "peer_cards": "不是列表"},
                {"found": True, "opportunities": [None, 42, {"metrics": "x"}]}]:
        snapshot = parse_insight(bad)
        assert isinstance(snapshot, InsightSnapshot)


def test_parse_is_deterministic():
    assert parse_insight(RAW).model_dump() == parse_insight(RAW).model_dump()


def test_caveats_always_travel_with_the_numbers():
    """口径提醒必须跟着数据走 —— 「同行均值」被当成竞品明细用，是这块最大的误用风险。"""
    snapshot = parse_insight(RAW)
    assert snapshot.caveats
    assert any("聚合" in c for c in snapshot.caveats)
    assert "聚合" in render(snapshot)


def test_render_shows_each_number_with_its_label():
    text = render(parse_insight(RAW))
    assert "同行月均消耗=557" in text
    assert "成长品数：我们=40" in text
    assert "↓ ↓" not in text, "方向被画了两遍（箭头字符 + 方向词）"
