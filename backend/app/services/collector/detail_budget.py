"""详情页通道的**跨运行预算台账**。

## 为什么不把「50 条」当额度用

1.15 实测（2026-09-18 13:18）：一次过滑块之后**连读 58 次 / 50 件不同商品 / 0 次被拦**。
但那是一**次**观测 —— 同一天下午、同一个 profile、同一个出口 IP、间隔 5 秒。
换时间 / 换 IP / 换行为模式都可能不同。

★ 更要紧的是：**50 是主动停的地方，不是被拦的地方**（`blocked_times: 0`）。
第 51 件起**从没测过**，上限未知。而往上顶的代价是**不对称**的：

| 第 51 件可能的结果 | 代价 |
|---|---|
| 给挑战（滑块页） | 人拖一下就能续，**可恢复** |
| 直接打回（2KB 空壳） | **IP 级 · 不可逆** |

「50 次全 ok」对「第 51 次走哪条路」**零信息**，而且目前**没有「快撞线」的预警信号**
—— 唯一能发现拦截的方式就是撞上去。所以「把上限顶出来」不是多做几次测量，
是**拿一次不可逆赌注换一个会漂的数字**。

## 于是这个模块不测上限，它做三件事

1. **按自然日累计**：今天读了多少条（**跨运行累加** —— 每次归零等于没限）；
2. **撞线降档**：撞一次降一档，**档位持久**（25 → 15 → 10 → 5）；
3. **撞线未处理就挡住下一次**：`blocked_pending` 为真时不给任何额度，
   直到**一次探测证明通道又通了**（人过门了）。

→ 于是「上限到底在哪」**不再需要被回答**：用预算保证，不依赖一个会漂的判据。
（和 `archive.plan_detail_refresh` 那条「漏掉变更是静默的，所以靠预算保证不会有谁轮不到」
是同一个形状。）

## 它**不管**什么

不碰浏览器、不发请求、不判风控形态 —— **只记账**。读页面是 `detail_page.py` 的事，
探测是 CLI 的事。

## 两条刻意的设计

* **探测不受预算限制**（但计入用量）：否则预算一满，`blocked_pending` 就**永远解除不了**，
  人会以为「功能坏了」—— 这正是 `runs.py` 那条僵尸 409 的同一种毛病。
* **档位只降不升**：放宽风险控制是**人的判断**，不该由程序猜。要恢复走 `reset_tier()`。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------- 常量

TIERS: tuple[int, ...] = (25, 15, 10, 5)
"""预算档位。**起始 25** —— 1.15 实测的下界是 50，取约一半。

理由不是"保守"：观测到的 50 只是**保证测过的下界**，而踩线的代价不可逆，
所以预算必须落在**远低于观测值**的地方。撞一次降一档，**只降不升**。
"""

RECOVERY_PROBES_PER_DAY = 3
"""撞线未处理时，每天最多探几次「通道通了没」。

防的是无人值守地反复去撞 —— 探测本身也是真实的页面加载。
"""

HISTORY_LIMIT = 50
"""台账里保留多少条历史。**有界** —— 不然它会一直长。"""

BUDGET_FILENAME = "detail-page-budget.json"

REASON_OK = "ok"
REASON_BLOCKED_PENDING = "blocked_pending"
REASON_DAILY_BUDGET = "daily_budget"
REASON_RECOVERY_EXHAUSTED = "recovery_exhausted"
REASON_PROBE = "probe"
REASON_RECOVERY_PROBE = "recovery_probe"


def _today(now: str | None = None) -> str:
    """自然日（本地）。`now` 传的是 `%Y-%m-%dT%H:%M:%S` 形态的字符串，取前 10 位。"""
    return (now or time.strftime("%Y-%m-%d"))[:10]


def _int_or(
    value: Any, *, name: str = "", notes: list[str] | None = None, default: int = 0
) -> int:
    """要 int。**`bool` 要挡掉**（它是 `int` 的子类，`True` 会变成 1）。

    ★ **类型不对必须记进 `notes`，不许静默降级** —— 在 `used_today` 上静默降级等于
    「用量归零 → 放行」，而这不会报任何错。（这条是测试抓出来的真问题。）
    """
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        if notes is not None:
            notes.append(name or "?")
        return default
    return value


def _str_or(
    value: Any, *, name: str = "", notes: list[str] | None = None, default: str = ""
) -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        if notes is not None:
            notes.append(name or "?")
        return default
    return value


# ---------------------------------------------------------------- 状态

@dataclass
class BudgetState:
    """台账。**每一项都要能回答「它为什么在这」**，不放用不上的字段。"""

    day: str = ""
    """这份用量属于哪个自然日。日期一变，`used_today` 归零（档位与待处理状态**保留**）。"""

    used_today: int = 0
    """今天已加载的条数 —— **含探测**。跨运行累加，不是每次归零。"""

    tier: int = 0
    """档位索引（`TIERS` 的下标）。撞一次 +1，持久。"""

    blocked_pending: bool = False
    """上次撞线之后**还没被一次成功的探测验证恢复**。为真时不给额度。"""

    blocked_total: int = 0
    """累计撞线次数。用来回答「这条通道历史上翻过几次」。"""

    last_blocked_at: str = ""
    last_probe_at: str = ""
    last_probe_kind: str = ""
    """最近一次探测的三态（ok / captcha / other）—— **三态都要留**，
    因为「cookie 在但平台不认了」和「cookie 没了」处理方式相反。"""

    recovery_used_today: int = 0
    """今天用掉的「恢复探测」次数（只在 `blocked_pending` 为真时累加）。"""

    history: list[dict[str, Any]] = field(default_factory=list)
    load_warning: str = ""
    """载入时发现的问题（文件损坏 / 类型不对）。**不落盘**，但必须让调用方看见。"""

    @property
    def budget(self) -> int:
        return TIERS[min(max(self.tier, 0), len(TIERS) - 1)]

    @property
    def remaining(self) -> int:
        return max(0, self.budget - self.used_today)

    def as_dict(self) -> dict[str, Any]:
        """落盘用。`load_warning` **不写进去**（它是本次载入的现场，不是状态）。"""
        payload = {f.name: getattr(self, f.name) for f in fields(self)}
        payload.pop("load_warning", None)
        return payload


@dataclass
class Allowance:
    """取下一条之前的裁决。**配额到顶不是故障**（同 `gate.py` 那条口径）。"""

    allow: int
    reason: str
    note: str

    @property
    def ok(self) -> bool:
        return self.allow > 0


# ---------------------------------------------------------------- 纯函数

def roll_day(state: BudgetState, *, now: str | None = None) -> BudgetState:
    """跨天就把**当日用量**归零。**档位与 `blocked_pending` 不归零** ——
    它们描述的是通道状态，跟今天是几号无关。"""
    today = _today(now)
    if state.day != today:
        state.day = today
        state.used_today = 0
        state.recovery_used_today = 0
    return state


def plan_allowance(state: BudgetState, want: int, *, probe: bool = False) -> Allowance:
    """这次能读几条。

    **探测走单独的分支**：预算用完也必须能探 —— 否则 `blocked_pending`
    永远解除不了，而现场看起来像「功能坏了」。
    """
    if probe:
        if state.blocked_pending:
            if state.recovery_used_today >= RECOVERY_PROBES_PER_DAY:
                return Allowance(
                    0, REASON_RECOVERY_EXHAUSTED,
                    f"今天已探过 {state.recovery_used_today} 次仍未通 —— "
                    "别再自动探了，去看一眼那个页面现在长什么样（是滑块要人拖，还是被打回）。",
                )
            return Allowance(
                1, REASON_RECOVERY_PROBE,
                "上次撞线还没处理，这次只探 1 件确认通道通不通（**不自动重试**）。",
            )
        return Allowance(1, REASON_PROBE, "探 1 件：看通行证还在不在。")

    if state.blocked_pending:
        return Allowance(
            0, REASON_BLOCKED_PENDING,
            "上次撞线还没处理 —— 先用 `--probe-only` 探一件确认通道通了再批量读。",
        )
    if state.remaining <= 0:
        return Allowance(
            0, REASON_DAILY_BUDGET,
            f"今天已读 {state.used_today} 条（档位 {state.budget} 条/天）—— 明天再读。",
        )
    take = min(int(want), state.remaining)
    if take <= 0:
        return Allowance(0, REASON_DAILY_BUDGET, "这次没要读。")
    return Allowance(take, REASON_OK, f"今天还能读 {state.remaining} 条，这次取 {take} 条。")


def note_probe(
    state: BudgetState, *, kind: str, now: str | None = None, offer_id: str = ""
) -> BudgetState:
    """记一次探测。**`ok` 才解除 `blocked_pending`** —— 探测不过就说明通道还是不通。"""
    stamp = now or time.strftime("%Y-%m-%dT%H:%M:%S")
    was_pending = state.blocked_pending
    state.last_probe_at = stamp
    state.last_probe_kind = kind
    state.used_today += 1
    if was_pending:
        state.recovery_used_today += 1
    state.blocked_pending = kind != "ok"
    _append(
        state,
        {
            "at": stamp,
            "event": "probe",
            "kind": kind,
            "offer_id": offer_id,
            "was_pending": was_pending,
            "tier": state.tier,
        },
    )
    return state


def note_loads(state: BudgetState, count: int, *, now: str | None = None) -> BudgetState:
    """记一批成功读到的条数。**不包含探测**（探测走 `note_probe`，那里自己加）。"""
    if count < 0:
        raise ValueError("条数不能为负")
    if count == 0:
        return state
    stamp = now or time.strftime("%Y-%m-%dT%H:%M:%S")
    state.used_today += count
    _append(
        state,
        {
            "at": stamp,
            "event": "loads",
            "count": count,
            "used_today": state.used_today,
            "tier": state.tier,
        },
    )
    return state


def note_block(
    state: BudgetState, *, kind: str, now: str | None = None, offer_id: str = ""
) -> BudgetState:
    """记一次撞线：**挂起 + 降一档**。

    降档发生在撞线那一刻（不是等恢复了再降）—— 「踩到过边界」这件事已经发生了。
    """
    stamp = now or time.strftime("%Y-%m-%dT%H:%M:%S")
    before = state.tier
    state.blocked_pending = True
    state.blocked_total += 1
    state.last_blocked_at = stamp
    state.tier = min(state.tier + 1, len(TIERS) - 1)
    _append(
        state,
        {
            "at": stamp,
            "event": "blocked",
            "kind": kind,
            "offer_id": offer_id,
            "tier_before": before,
            "tier_after": state.tier,
        },
    )
    return state


def reset_tier(state: BudgetState, *, now: str | None = None, reason: str = "") -> BudgetState:
    """**放宽**回最高档 —— 这是人的判断，所以只提供显式入口，程序不自动恢复。"""
    stamp = now or time.strftime("%Y-%m-%dT%H:%M:%S")
    before = state.tier
    state.tier = 0
    _append(state, {"at": stamp, "event": "reset_tier", "from": before, "reason": reason})
    return state


def describe(state: BudgetState) -> str:
    """一行现状，给终端和回执用。"""
    parts = [f"今日 {state.used_today}/{state.budget} 条"]
    if state.tier:
        parts.append(f"档位第 {state.tier + 1} 档（撞过 {state.blocked_total} 次）")
    if state.blocked_pending:
        parts.append("⚠️ 上次撞线未处理 → 先 `--probe-only` 探一件")
    if state.last_probe_at:
        parts.append(f"最近探测 {state.last_probe_kind}@{state.last_probe_at}")
    return "｜".join(parts)


def _append(state: BudgetState, entry: dict[str, Any]) -> None:
    state.history.append(entry)
    if len(state.history) > HISTORY_LIMIT:
        del state.history[: len(state.history) - HISTORY_LIMIT]


# ---------------------------------------------------------------- 落盘

def load_state(path: str | Path, *, now: str | None = None) -> BudgetState:
    """读台账。**文件不存在 = 新台账**（第一次跑就是这种情况，不是错误）。

    ⚠️ 内容不对时**当新台账，但不许静默** —— 把问题写进 `load_warning`，
    因为「上次的撞线记录被吃掉了」会让人以为这条通道从没撞过线。
    """
    target = Path(path)
    if not target.exists():
        return roll_day(BudgetState(), now=now)
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        state = BudgetState(blocked_pending=True)
        state.load_warning = (
            f"台账读不出来（{type(exc).__name__}）→ **按「上次可能撞过线」处理**："
            "放行是危险方向。跑一次 `--probe-only` 探通就能解除。"
        )
        return roll_day(state, now=now)

    state, warning = _state_from_payload(payload)
    state.load_warning = warning
    return roll_day(state, now=now)


def _pending_or_conservative(value: Any, bad: list[str]) -> bool:
    """`blocked_pending` 只认布尔。

    ★ 类型不对时**取 True（保守）**，而其余字段一律取默认值 —— 这两个方向的代价不对称：
    误判成「没撞过线」是**直接放行**（危险）；误判成「撞过线」只需跑一次
    `--probe-only` 探通就解除（便宜，而且自动）。
    """
    if value is True:
        return True
    if value is False or value is None:
        # None = 键不存在（旧版本写出来的台账没有这个键），当 False。
        return False
    bad.append("blocked_pending")
    return True


def _state_from_payload(payload: Any) -> tuple[BudgetState, str]:
    """逐字段检类型。**类型不对就当那一项是默认值，并报出来** ——
    直接 `BudgetState(**payload)` 会被多余字段炸掉，也会让 `"3"` 变成 tier=3。"""
    if not isinstance(payload, dict):
        return (
            BudgetState(blocked_pending=True),
            f"台账顶层不是对象（{type(payload).__name__}）→ 按「上次可能撞过线」处理，"
            "探一件即可解除",
        )

    bad: list[str] = []
    known = {f.name for f in fields(BudgetState)} - {"load_warning"}

    # ★ `None`（键不存在）**不是类型错误** —— 旧版本写出来的台账没有这个键。
    #   把它当类型错误会把所有老台账判成"不可信" → 每次都无端挂起。
    raw_history = payload.get("history")
    if raw_history is None:
        history: list[dict[str, Any]] = []
    elif not isinstance(raw_history, list):
        history = []
        bad.append("history")
    else:
        history = [entry for entry in raw_history if isinstance(entry, dict)]
        if len(history) != len(raw_history):
            bad.append("history")

    state = BudgetState(
        day=_str_or(payload.get("day"), name="day", notes=bad),
        used_today=_int_or(payload.get("used_today"), name="used_today", notes=bad),
        tier=_int_or(payload.get("tier"), name="tier", notes=bad),
        blocked_pending=_pending_or_conservative(payload.get("blocked_pending"), bad),
        blocked_total=_int_or(payload.get("blocked_total"), name="blocked_total", notes=bad),
        last_blocked_at=_str_or(payload.get("last_blocked_at"), name="last_blocked_at", notes=bad),
        last_probe_at=_str_or(payload.get("last_probe_at"), name="last_probe_at", notes=bad),
        last_probe_kind=_str_or(payload.get("last_probe_kind"), name="last_probe_kind", notes=bad),
        recovery_used_today=_int_or(
            payload.get("recovery_used_today"), name="recovery_used_today", notes=bad
        ),
        history=history[-HISTORY_LIMIT:],
    )
    if bad:
        # ★ 台账里**有任何一项不可信 → 一律按「上次可能撞过线」处理**。
        #   方向不能反：放行是危险方向，而解除只需要跑一次探测（`--probe-only`）。
        state.blocked_pending = True

    unknown = sorted(set(payload) - known)
    notes = []
    if bad:
        notes.append("这几项类型不对、已按默认值处理：" + "、".join(sorted(set(bad))))
    if unknown:
        notes.append("台账里有现在用不到的键（可能是旧版本留下的）：" + "、".join(unknown))
    return state, "；".join(notes)


def save_state(path: str | Path, state: BudgetState) -> None:
    """落盘。**原子写**（先写 `.tmp` 再 `os.replace`）——
    半途被杀不会留下一个残缺台账，而残缺台账最坏的地方是它看起来像"从没撞过线"。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(
        json.dumps(state.as_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp, target)
