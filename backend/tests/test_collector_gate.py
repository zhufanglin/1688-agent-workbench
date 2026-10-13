"""采集配额闸门。

判据不是"限速能跑通"，而是**风控面前它不添乱**：
  * 风控异常必须原样穿过去，一次重试都不能发生
    （`test_risk_control_passes_through_driver_retry_untouched` 是这一条的证据）；
  * 配额到顶要是**正常结束**，不是异常
    （用异常表达会让人去修一个没坏的东西）。
"""
from __future__ import annotations

import random

import pytest

from app.services.collector.gate import (
    NEEDS_HUMAN,
    CollectorGate,
    Decision,
    StopReason,
    gate_from_settings,
)
from app.services.listing_browser.drivers import BrowserDriverError, RiskControlDetected


class FakeClock:
    """可推进的时钟 + 会记账的睡眠 —— 不用真的等一小时就能验配额。"""

    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def make_gate(clock: FakeClock | None = None, **overrides):
    clock = clock or FakeClock()
    params = {
        "max_items": 5,
        "interval_min_seconds": 2.0,
        "interval_max_seconds": 4.0,
        "max_run_seconds": 1000.0,
        "items_before_rest": 3,
        "rest_seconds": 30.0,
        "clock": clock.time,
        "sleep": clock.sleep,
        "rng": random.Random(20260916),
    }
    params.update(overrides)
    return CollectorGate(**params), clock


def test_stops_at_the_item_ceiling():
    gate, clock = make_gate(max_items=3)
    assert [gate.before_each() for _ in range(3)] == [Decision.GO] * 3
    assert gate.before_each() is Decision.STOP_QUOTA
    report = gate.finish()
    assert report.taken == 3
    assert report.stop_reason is StopReason.QUOTA
    assert report.status == "OK", "配额到顶是正常结束，不是故障"


def test_stops_when_time_runs_out():
    gate, clock = make_gate(max_items=999, max_run_seconds=20.0, items_before_rest=999)
    decisions = []
    for _ in range(999):
        decision = gate.before_each()
        decisions.append(decision)
        if decision is not Decision.GO:
            break
    assert decisions[-1] is Decision.STOP_TIME
    assert gate.finish().stop_reason is StopReason.TIME
    # 到顶不是因为条数，而是因为时间 —— 两种上限缺一不可
    assert gate.report.taken < 999


def test_first_item_does_not_wait_but_later_ones_do():
    gate, clock = make_gate()
    gate.before_each()
    assert clock.slept == [], "第一条之前不该干等"
    gate.before_each()
    assert len(clock.slept) == 1


def test_intervals_are_random_inside_the_configured_range():
    """间隔必须是散的。定值节奏本身就是机器特征。"""
    gate, clock = make_gate(max_items=40, items_before_rest=999, max_run_seconds=10_000)
    for _ in range(40):
        if gate.before_each() is not Decision.GO:
            break
    gaps = [s for s in clock.slept]
    assert len(gaps) >= 30
    assert all(2.0 <= g <= 4.0 for g in gaps)
    assert len(set(gaps)) > 1, "每次都一样长就不叫随机了"


def test_rest_is_taken_every_n_items():
    gate, clock = make_gate(max_items=7, items_before_rest=3, rest_seconds=30.0)
    for _ in range(7):
        gate.before_each()
    assert 30.0 in clock.slept
    assert gate.report.rests == 2  # 第 3 条后、第 6 条后


def test_rest_never_double_counts_as_a_gap():
    """休息那一次的等待不该同时被算成一条普通间隔 —— 否则报告里的间隔统计会失真。"""
    gate, clock = make_gate(max_items=4, items_before_rest=3, rest_seconds=30.0)
    for _ in range(4):
        gate.before_each()
    assert clock.slept.count(30.0) == 1
    assert len(clock.slept) == 3  # 3 条普通间隔 + 1 次休息 = 4 次等待


def test_finish_does_not_guess_whether_it_was_truncated():
    """闸门不知道后面还有没有东西，所以不许猜"是不是被配额截断"。

    `taken == max_items` 既可能是取满被截断，也可能是刚好就这么多。
    猜错会让报告说假话，而这份报告是要拿来回填配置的。
    """
    gate, _ = make_gate(max_items=3)
    for _ in range(3):
        gate.before_each()
    gate.finish()
    assert gate.report.stop_reason is StopReason.FINISHED

    # 调用方知道自己还有剩余时，可以显式告诉它
    other, _ = make_gate(max_items=3)
    for _ in range(3):
        other.before_each()
    other.finish(reason=StopReason.QUOTA)
    assert other.report.stop_reason is StopReason.QUOTA


def test_report_carries_the_numbers_needed_to_refill_the_config():
    gate, _ = make_gate(max_items=3)
    for _ in range(3):
        gate.before_each()
    gate.before_each()  # 第 4 次调用才会给出配额裁决
    gate.finish()
    payload = gate.report.as_dict()
    for key in ("taken", "rests", "elapsed_seconds", "wait_min", "wait_max", "wait_avg",
                "stop_reason", "status"):
        assert key in payload
    assert payload["stop_reason"] == "quota"
    assert payload["taken"] == 3


# ---- 风控：这一段是本次任务的重点 -----------------------------------------

def test_risk_control_stops_the_run_and_marks_needs_human():
    gate, _ = make_gate()
    gate.before_each()
    with pytest.raises(RiskControlDetected):
        with gate.guard():
            raise RiskControlDetected("captcha", "页面出现滑块验证", {"url": "sec.1688.com"})
    assert gate.needs_human
    assert gate.report.status == NEEDS_HUMAN
    assert gate.report.stop_reason is StopReason.RISK_CONTROL
    assert gate.report.taken == 1, "现场要留下「已经取到第几条」—— 这是人接手时的第一句话"


def test_risk_control_passes_through_driver_retry_untouched():
    """**本次任务的核心证据。**

    驱动里有二十多处这种"失败就再试一次"的循环，它们捕获的是 `BrowserDriverError`。
    风控异常刻意不继承它，所以会自动穿过去 —— 一次重试都不发生。
    这里用一段模仿驱动写法的重试循环来证明：只要那个继承关系被谁改了，
    或者闸门里有人加了一个宽泛的 except，这条测试立刻红。
    """
    attempts = 0

    def driver_like_retry(action, attempts_allowed=5):
        nonlocal attempts
        for _ in range(attempts_allowed):
            attempts += 1
            try:
                return action()
            except BrowserDriverError:
                continue  # 驱动里到处都是这一句
        raise AssertionError("重试次数用尽")

    gate, _ = make_gate()
    gate.before_each()
    with pytest.raises(RiskControlDetected):
        with gate.guard():
            driver_like_retry(
                lambda: (_ for _ in ()).throw(
                    RiskControlDetected("captcha", "滑块", {})
                )
            )

    assert attempts == 1, "风控被重试了 —— 那条'不继承 BrowserDriverError'的设计被拆了"
    assert gate.report.status == NEEDS_HUMAN
    assert not isinstance(RiskControlDetected("x", "y", {}), BrowserDriverError)


def test_risk_control_is_not_masked_by_a_later_quota_stop():
    """风控之后再走一次配额判定，真原因不能被覆盖成 quota。"""
    gate, _ = make_gate(max_items=1)
    gate.before_each()
    with pytest.raises(RiskControlDetected):
        with gate.guard():
            raise RiskControlDetected("punish", "访问受限", {})
    assert gate.before_each() is Decision.STOP_QUOTA
    assert gate.report.stop_reason is StopReason.RISK_CONTROL
    assert gate.report.status == NEEDS_HUMAN


def test_other_errors_still_propagate_but_are_not_marked_needs_human():
    """闸门只对风控特殊处理；别的异常照常抛，但不该被误标成人来接管。"""
    gate, _ = make_gate()
    with pytest.raises(BrowserDriverError):
        with gate.guard():
            raise BrowserDriverError("选择器写错了")
    assert not gate.needs_human
    assert gate.report.status == "OK"


# ---- 配置 ----------------------------------------------------------------

def test_illegal_config_is_rejected_at_construction():
    for bad in (
        {"max_items": 0},
        {"interval_min_seconds": -1},
        {"interval_max_seconds": 1.0, "interval_min_seconds": 5.0},
        {"max_run_seconds": 0},
        {"items_before_rest": 0},
        {"rest_seconds": -1},
    ):
        with pytest.raises(ValueError):
            make_gate(**bad)


def test_settings_defaults_are_the_measured_pending_small_values():
    """1.4 量出边界之前，默认值必须偏小。

    这条会**在有人把默认值调大时失败** —— 那是故意的：调大之前请先把
    `docs/采集-风控边界实测报告.md` 里的数字贴出来。
    """
    from app.config import Settings

    settings = Settings(
        _env_file=None,
        internal_access_token="t",
        safety_hash_secret="s",
    )
    assert settings.collector_max_items_per_run <= 60
    assert settings.collector_interval_min_seconds >= 5
    assert settings.collector_interval_max_seconds >= settings.collector_interval_min_seconds * 2, (
        "上下限太接近就等于定值节奏 —— 那正是要被避免的"
    )
    assert settings.collector_items_before_rest < settings.collector_max_items_per_run


def test_gate_from_settings_uses_the_configured_numbers():
    from app.config import Settings

    settings = Settings(
        _env_file=None,
        internal_access_token="t",
        safety_hash_secret="s",
        collector_max_items_per_run=7,
        collector_interval_min_seconds=1.0,
        collector_interval_max_seconds=3.0,
        collector_max_run_seconds=60.0,
        collector_items_before_rest=2,
        collector_rest_seconds=5.0,
    )
    gate = gate_from_settings(settings)
    assert gate.max_items == 7 and gate.rest_seconds == 5.0
    overridden = gate_from_settings(settings, max_items=1)
    assert overridden.max_items == 1 and overridden.interval_min_seconds == 1.0
