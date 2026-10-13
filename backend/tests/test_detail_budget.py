"""`detail_budget`（详情页通道预算台账）的单测。

★ 重点守三类**会静默出错**的地方 —— 它们的共性是「看起来还在正常工作」：

1. **跨运行累计**：写成"每次运行归零"的话，脚本每天都跑得很欢，**但等于没限**；
2. **撞线状态的方向**：放行是危险方向，而误判成放行**不会报任何错**；
3. **台账读不出来**：静默当"从没撞过线"→ 又去撞一遍，人还以为是第一次。
"""
from __future__ import annotations

import json

import pytest

from app.services.collector import detail_budget as db


def _state(**kw) -> db.BudgetState:
    base = {"day": "2026-09-18"}
    base.update(kw)
    return db.BudgetState(**base)


# ---------------------------------------------------------------- 预算本身

def test_starting_budget_stays_far_below_the_observed_bound():
    """起始预算必须**远低于** 1.15 观测到的 50。

    那个 50 是「主动停的地方」、是**下界**，不是上限；而踩线的代价**不可逆**
    （「直接打回」是 IP 级）。这条测试是防止以后有人把它调回 50。
    """
    assert db.TIERS[0] <= 25
    assert db.TIERS[0] < 50
    assert list(db.TIERS) == sorted(db.TIERS, reverse=True)


def test_usage_accumulates_across_runs():
    """★ 跨运行累计 —— 每次归零等于没限。"""
    state = _state()
    db.note_loads(state, 10, now="2026-09-18T10:00:00")
    db.note_loads(state, 8, now="2026-09-18T11:00:00")
    assert state.used_today == 18
    assert state.remaining == 7
    assert db.plan_allowance(state, 100).allow == 7


def test_the_daily_budget_stops_the_next_run():
    state = _state(used_today=25)
    verdict = db.plan_allowance(state, 10)
    assert verdict.allow == 0
    assert verdict.reason == db.REASON_DAILY_BUDGET
    assert "明天" in verdict.note


def test_a_zero_request_gets_zero():
    assert db.plan_allowance(_state(), 0).allow == 0


# ---------------------------------------------------------------- 跨天

def test_day_rollover_resets_usage_but_keeps_tier_and_pending():
    """跨天只重置**当日用量**；档位与「撞线未处理」描述的是通道状态，跟日期无关。"""
    state = _state(used_today=25, tier=2, blocked_pending=True, recovery_used_today=2)
    db.roll_day(state, now="2026-09-19T09:00:00")
    assert state.day == "2026-09-19"
    assert state.used_today == 0
    assert state.recovery_used_today == 0
    assert state.tier == 2
    assert state.blocked_pending is True


def test_pending_survives_the_rollover_and_still_blocks():
    state = _state(used_today=25, blocked_pending=True)
    db.roll_day(state, now="2026-09-19T09:00:00")
    assert db.plan_allowance(state, 15).allow == 0


# ---------------------------------------------------------------- 撞线

def test_a_block_downgrades_the_tier_and_holds_the_next_run():
    state = _state()
    db.note_block(state, kind="captcha", now="2026-09-18T10:00:00", offer_id="123")
    assert state.tier == 1
    assert state.budget == db.TIERS[1]
    assert state.blocked_total == 1
    assert state.blocked_pending is True
    verdict = db.plan_allowance(state, 20)
    assert verdict.allow == 0
    assert verdict.reason == db.REASON_BLOCKED_PENDING


def test_the_tier_never_goes_past_the_last_one():
    state = _state()
    for _ in range(10):
        db.note_block(state, kind="other", now="2026-09-18T10:00:00")
    assert state.tier == len(db.TIERS) - 1
    assert state.budget == db.TIERS[-1]


def test_only_a_person_can_relax_the_tier():
    """档位**只降不升** —— 放宽风险控制是人的判断，程序不自动恢复。"""
    state = _state(tier=3)
    db.note_loads(state, 1, now="2026-09-18T09:00:00")
    assert state.tier == 3
    db.reset_tier(state, now="2026-09-18T09:05:00", reason="人工确认")
    assert state.tier == 0
    assert state.history[-1]["event"] == "reset_tier"


# ---------------------------------------------------------------- 探测

def test_a_probe_counts_toward_the_daily_usage():
    """探测也是**一次真实的页面加载** —— 不计的话用量会虚低。"""
    state = _state()
    db.note_probe(state, kind="ok", now="2026-09-18T09:00:00")
    assert state.used_today == 1
    assert state.recovery_used_today == 0


def test_only_a_successful_probe_clears_pending():
    state = _state(blocked_pending=True)
    db.note_probe(state, kind="captcha", now="2026-09-18T11:00:00")
    assert state.blocked_pending is True
    db.note_probe(state, kind="ok", now="2026-09-18T11:05:00")
    assert state.blocked_pending is False


def test_a_probe_stays_available_even_when_the_daily_budget_is_gone():
    """★ 预算用完也必须能探 —— 否则 `blocked_pending` **永远解除不了**，
    而现场看起来像「功能坏了」（同 `runs.py` 那条僵尸 409 的毛病）。"""
    state = _state(used_today=25, blocked_pending=True)
    assert db.plan_allowance(state, 5).allow == 0
    probe = db.plan_allowance(state, 1, probe=True)
    assert probe.allow == 1
    assert probe.reason == db.REASON_RECOVERY_PROBE


def test_recovery_probes_are_capped_per_day():
    """挂起状态下每天最多探 N 次 —— 防的是**无人值守地反复去撞**。"""
    state = _state(blocked_pending=True)
    for index in range(db.RECOVERY_PROBES_PER_DAY):
        assert db.plan_allowance(state, 1, probe=True).allow == 1
        db.note_probe(state, kind="captcha", now=f"2026-09-18T1{index}:00:00")
    blocked = db.plan_allowance(state, 1, probe=True)
    assert blocked.allow == 0
    assert blocked.reason == db.REASON_RECOVERY_EXHAUSTED


def test_an_ordinary_probe_is_not_held_by_the_recovery_counter():
    """不挂起时的日常探测，不该被「恢复探测次数」挡 —— 那是两件事。"""
    state = _state()
    for index in range(db.RECOVERY_PROBES_PER_DAY + 3):
        assert db.plan_allowance(state, 1, probe=True).allow == 1
        db.note_probe(state, kind="ok", now=f"2026-09-18T0{index}:00:00")
    assert state.recovery_used_today == 0


# ---------------------------------------------------------------- 落盘

def test_state_round_trips_through_disk(tmp_path):
    path = tmp_path / db.BUDGET_FILENAME
    state = _state(used_today=7, tier=1, blocked_total=2, history=[{"event": "loads"}])
    db.save_state(path, state)
    again = db.load_state(path, now="2026-09-18T12:00:00")
    assert again.used_today == 7
    assert again.tier == 1
    assert again.blocked_total == 2
    assert again.history == [{"event": "loads"}]
    assert again.load_warning == ""


def test_saving_is_atomic_and_leaves_no_temp_file(tmp_path):
    """半途被杀不会留下残缺台账 —— 而残缺台账最坏的地方是它看起来像「从没撞过线」。"""
    path = tmp_path / db.BUDGET_FILENAME
    db.save_state(path, _state(used_today=3))
    assert path.exists()
    assert not list(tmp_path.glob("*.tmp"))


def test_a_missing_ledger_is_a_fresh_one_not_an_error(tmp_path):
    state = db.load_state(tmp_path / "nope.json", now="2026-09-18T09:00:00")
    assert state.used_today == 0
    assert state.blocked_pending is False
    assert state.load_warning == ""


def test_a_corrupt_ledger_fails_conservative_and_says_so(tmp_path):
    """★ 读不出来时**不许静默当「从没撞过线」** —— 那是放行方向。
    按挂起处理，并且**要有便宜的自愈出口**（探一件就解除）。"""
    path = tmp_path / db.BUDGET_FILENAME
    path.write_text("{ 这不是 json", encoding="utf-8")
    state = db.load_state(path, now="2026-09-18T09:00:00")
    assert state.blocked_pending is True
    assert state.load_warning
    assert db.plan_allowance(state, 10).allow == 0
    assert db.plan_allowance(state, 1, probe=True).allow == 1


@pytest.mark.parametrize("payload", ['"abc"', "[]", "123", "null"])
def test_a_non_object_ledger_is_also_conservative(tmp_path, payload):
    path = tmp_path / db.BUDGET_FILENAME
    path.write_text(payload, encoding="utf-8")
    state = db.load_state(path, now="2026-09-18T09:00:00")
    assert state.blocked_pending is True
    assert state.load_warning


def test_wrong_field_types_fall_back_and_are_reported(tmp_path):
    """`"3"` 不许变成 3、`True` 不许变成 tier=1（`bool` 是 `int` 的子类）。"""
    path = tmp_path / db.BUDGET_FILENAME
    path.write_text(
        json.dumps({
            "day": "2026-09-18",
            "used_today": "3",
            "tier": True,
            "history": "nope",
            "blocked_pending": "yes",
        }),
        encoding="utf-8",
    )
    state = db.load_state(path, now="2026-09-18T09:00:00")
    assert state.used_today == 0
    assert state.tier == 0
    assert state.history == []
    assert state.blocked_pending is True
    assert "used_today" in state.load_warning


def test_any_downgraded_field_also_holds_the_next_run(tmp_path):
    """★ 台账里**任何一项**不可信 → 都按「上次可能撞过线」处理。

    方向不能反：放行是危险方向，而解除只需要跑一次探测。
    这条覆盖的是「坏掉的字段不是 `blocked_pending` 本身」的情况 ——
    比如 `used_today` 静默归零会**直接放行**。
    """
    path = tmp_path / db.BUDGET_FILENAME
    path.write_text(json.dumps({"day": 123}), encoding="utf-8")
    state = db.load_state(path, now="2026-09-18T09:00:00")
    assert state.blocked_pending is True
    assert db.plan_allowance(state, 10).allow == 0


def test_unknown_keys_alone_do_not_hold_the_next_run(tmp_path):
    """只是多了个旧版本的键 → 那是**已知可信**的台账，不该白挡一次。"""
    path = tmp_path / db.BUDGET_FILENAME
    path.write_text(json.dumps({"day": "2026-09-18", "某些旧键": 1}), encoding="utf-8")
    state = db.load_state(path, now="2026-09-18T09:00:00")
    assert state.blocked_pending is False
    assert db.plan_allowance(state, 10).allow == 10


def test_unknown_keys_are_reported_but_do_not_break_loading(tmp_path):
    """旧版本留下的键不许把它炸掉 —— 但也不许**静默**丢掉。"""
    path = tmp_path / db.BUDGET_FILENAME
    path.write_text(json.dumps({"day": "2026-09-18", "某些旧键": 1}), encoding="utf-8")
    state = db.load_state(path, now="2026-09-18T09:00:00")
    assert state.used_today == 0
    assert "某些旧键" in state.load_warning


def test_history_is_bounded():
    """台账会一直长 —— 历史必须有界，否则它会变成一个新问题。"""
    state = _state()
    for index in range(db.HISTORY_LIMIT + 20):
        db.note_loads(state, 1, now=f"2026-09-18T09:{index % 60:02d}:00")
    assert len(state.history) == db.HISTORY_LIMIT


# ---------------------------------------------------------------- 记账纪律

def test_note_loads_ignores_zero_and_refuses_negative():
    state = _state()
    db.note_loads(state, 0)
    assert state.used_today == 0
    assert state.history == []
    with pytest.raises(ValueError):
        db.note_loads(state, -1)


def test_describe_mentions_what_the_operator_has_to_do():
    state = _state(used_today=20, tier=1, blocked_total=1, blocked_pending=True,
                   last_probe_at="2026-09-18T10:00:00", last_probe_kind="captcha")
    line = db.describe(state)
    assert "20/15" in line
    assert "probe-only" in line
    assert "captcha" in line
