"""采集配额闸门。

**闸门管什么，不管什么**

管：一次任务能取多少条、总时长多久、每条之间等多久、每 N 条休息多久。
不管：怎么采（那是 1.3/1.5）、采什么（那由行业包决定）。
也**不管风控** —— 风控的检测挂在驱动那三个咽喉上（`wait_until` /
`_wait_tolerating_navigation` / `_click_when_present`），本模块只负责
"命中之后不要把它吞掉"。

**为什么这四类上限必须一起存在**

* 只限总量不限时长 → 页面卡住时任务会一直挂着，人不知道它还在不在跑；
* 只限时长不限总量 → 卡顿恢复后会在剩余时间里猛冲，把频率顶上去；
* 只限条数管间隔 → 一百条连着冲，等于没限；
* 间隔写成**定值** → 定值本身就是机器特征（人的点击间隔是散开的）。
  所以间隔用区间随机，并且从**外界注入随机源**，好让测试能复现。

**为什么这个模块里一条 `except Exception` 都不该有**

`RiskControlDetected` 刻意**不继承** `BrowserDriverError`，为的是自动穿过驱动里
二十多处重试循环 —— 风控是按频率加码的，"点不动就再点一次"每重试一次就更紧一分。
所以本模块凡是要 catch，都只能 catch 明确列出的类型；写一个宽泛的 except
就等于在闸门上开了个洞，把那条设计拆掉。

**配额到顶不是故障**

取满、超时都是**正常结束**，用 `Decision.STOP_*` 表达，不抛异常。
把它做成异常会让人去"修"一个没坏的东西。
"""
from __future__ import annotations

import random
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from app.services.listing_browser.drivers import RiskControlDetected

# 风控命中时的运行状态。**不是 FAILED** —— FAILED 会被人当成"再跑一次"。
NEEDS_HUMAN = "NEEDS_HUMAN"


class Decision(Enum):
    """取下一条之前得到的裁决。"""

    GO = "go"
    STOP_QUOTA = "stop_quota"
    STOP_TIME = "stop_time"


class StopReason(Enum):
    QUOTA = "quota"
    TIME = "time"
    FINISHED = "finished"
    RISK_CONTROL = "risk_control"


@dataclass
class GateReport:
    """给回执用的现场记录 —— 这些数字是要写进报告、也是要用来回填配置的。"""

    taken: int = 0
    rests: int = 0
    elapsed_seconds: float = 0.0
    waits: list[float] = field(default_factory=list)
    stop_reason: StopReason | None = None

    @property
    def status(self) -> str:
        """风控命中 → `NEEDS_HUMAN`；其余都算跑完了（配额到顶也是跑完了）。"""
        return NEEDS_HUMAN if self.stop_reason is StopReason.RISK_CONTROL else "OK"

    def as_dict(self) -> dict:
        waits = self.waits or [0.0]
        return {
            "taken": self.taken,
            "rests": self.rests,
            "elapsed_seconds": round(self.elapsed_seconds, 1),
            "wait_min": round(min(waits), 2),
            "wait_max": round(max(waits), 2),
            "wait_avg": round(sum(waits) / len(waits), 2),
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
            "status": self.status,
        }


class CollectorGate:
    """配额与节奏。用完即弃（一次任务一个实例）。

    时钟、睡眠、随机源都可以注入 —— 测试里把 `sleep` 换掉就能在毫秒内
    验证"一千条会被拦在第 51 条"，而不用真的等一小时。
    """

    def __init__(
        self,
        *,
        max_items: int,
        interval_min_seconds: float,
        interval_max_seconds: float,
        max_run_seconds: float,
        items_before_rest: int,
        rest_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        if max_items < 1:
            raise ValueError("max_items 至少是 1 —— 0 条的任务不该被创建，那是空跑")
        if interval_min_seconds < 0 or interval_max_seconds < interval_min_seconds:
            raise ValueError("间隔区间不合法：需要 0 ≤ min ≤ max")
        if max_run_seconds <= 0:
            raise ValueError("max_run_seconds 必须为正 —— 不限时长的任务会挂着不动")
        if items_before_rest < 1:
            raise ValueError("items_before_rest 至少是 1；不想要休息就把它设成超过 max_items")
        if rest_seconds < 0:
            raise ValueError("rest_seconds 不能为负")

        self.max_items = max_items
        self.interval_min_seconds = interval_min_seconds
        self.interval_max_seconds = interval_max_seconds
        self.max_run_seconds = max_run_seconds
        self.items_before_rest = items_before_rest
        self.rest_seconds = rest_seconds

        self._clock = clock
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._started_at: float | None = None
        self._taken = 0
        self._since_rest = 0
        self._report = GateReport()

    # ---- 主流程 ----------------------------------------------------------

    def before_each(self) -> Decision:
        """取下一条**之前**调用：返回 GO 就表示"可以取了，该等的已经等过"。

        第一条不等待 —— 任务刚开始就干等十几秒没有意义，而且第一条之前
        通常就是那次打开搜索页的导航本身。
        """
        self._start()
        self._report.elapsed_seconds = self._elapsed()

        if self._taken >= self.max_items:
            self._stop(StopReason.QUOTA)
            return Decision.STOP_QUOTA
        if self._report.elapsed_seconds >= self.max_run_seconds:
            self._stop(StopReason.TIME)
            return Decision.STOP_TIME

        if self._taken > 0:
            if self._since_rest >= self.items_before_rest:
                self._wait(self.rest_seconds)
                self._since_rest = 0
                self._report.rests += 1
            else:
                self._wait(self._rng.uniform(self.interval_min_seconds, self.interval_max_seconds))

        self._taken += 1
        self._since_rest += 1
        self._report.taken = self._taken
        self._report.elapsed_seconds = self._elapsed()
        return Decision.GO

    def finish(self, *, reason: StopReason = StopReason.FINISHED) -> GateReport:
        """正常收尾：把实际用时写进报告。

        **它不猜"是不是被配额截断"。** 闸门只知道取了几条，不知道后面还有没有东西 ——
        `taken == max_items` 既可能是"取满了被截断"，也可能是"刚好就这么多"。
        猜错会让报告说假话，而这份报告是要拿来回填配置的。
        所以默认记 `FINISHED`，调用方如果知道自己被截断了（列表还有剩余），
        显式传 `reason=StopReason.QUOTA`。
        """
        self._start()
        self._report.elapsed_seconds = self._elapsed()
        if self._report.stop_reason is None:
            self._report.stop_reason = reason
        return self._report

    # ---- 风控 ------------------------------------------------------------

    @contextmanager
    def guard(self):
        """把风控异常变成"立即停 + 交人"，并且**绝不做任何重试**。

        它只做两件事：记下现场（已经取了多少条），然后**把异常原样抛出去**。
        "原样"是关键 —— 这个异常不继承 `BrowserDriverError`，正是为了自动穿过
        驱动里二十多处重试循环。这里若把它包成别的类型，那层设计就被拆了。
        """
        try:
            yield
        except RiskControlDetected:
            self._stop(StopReason.RISK_CONTROL)
            raise

    @property
    def report(self) -> GateReport:
        return self._report

    @property
    def needs_human(self) -> bool:
        return self._report.stop_reason is StopReason.RISK_CONTROL

    # ---- 内部 ------------------------------------------------------------

    def _start(self) -> None:
        if self._started_at is None:
            self._started_at = self._clock()

    def _elapsed(self) -> float:
        if self._started_at is None:
            return 0.0
        return self._clock() - self._started_at

    def _wait(self, seconds: float) -> None:
        if seconds > 0:
            self._sleep(seconds)
        self._report.waits.append(seconds)

    def _stop(self, reason: StopReason) -> None:
        # 只记第一个原因：风控之后可能还会因为配额到顶再进来一次，
        # 那时"风控"才是真原因，不能被后面的覆盖。
        if self._report.stop_reason is None or reason is StopReason.RISK_CONTROL:
            self._report.stop_reason = reason


def gate_from_settings(settings, **overrides) -> CollectorGate:
    """按 Settings 建闸门。参数可覆盖（1.4 量出边界之后就靠这里回填）。"""
    params = {
        "max_items": settings.collector_max_items_per_run,
        "interval_min_seconds": settings.collector_interval_min_seconds,
        "interval_max_seconds": settings.collector_interval_max_seconds,
        "max_run_seconds": settings.collector_max_run_seconds,
        "items_before_rest": settings.collector_items_before_rest,
        "rest_seconds": settings.collector_rest_seconds,
    }
    params.update(overrides)
    return CollectorGate(**params)
