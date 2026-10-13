"""首次配置流程的测试。

**全部用假依赖** —— 所以「等了 5 分钟没扫码」这种真机要等 5 分钟的分支，
在这里几毫秒就跑完了。这正是把 `Deps` 做成可注入的原因。

重点验三类东西：

1. **状态流转**：每种情况该走到哪个终态（DONE / BLOCKED），别把可自愈的当成死路。
2. **轮询不许动客户的页面**：不能导航、不能新开标签页 ——
   那会把客户正在扫的二维码换掉。这条是从「客户实际会看到什么」推出来的，
   代码本身跑不出异常，所以只能靠测试守着。
3. **两套话术**：给客户的那句话里不许出现技术词。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.services.collector import client_browser as cb
from app.services.collector import onboarding as onb


class FakeClock:
    """可控的假钟。`sleep` 会推进它 —— 于是超时分支不用真的等。"""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def _probe(state: cb.LoginState, reason: str = "假结论", action_hint: str = "") -> cb.LoginProbe:
    return cb.LoginProbe(state, reason, action_hint=action_hint)


def make_deps(**overrides) -> onb.Deps:
    """造一套假依赖。**默认全走顺利路径**（已登录），测试只改关心的那一两个。"""
    defaults = dict(
        find_browser=lambda: (r"C:\Program Files\Google\Chrome\Application\chrome.exe", "chrome"),
        launch=lambda profile, **_kw: {
            "pid": 4242, "port": 19223, "kind": "chrome",
            "reused": False, "profile": str(profile),
        },
        probe=lambda port, **_kw: _probe(cb.LoginState.LOGGED_IN, "落在业务域"),
        read_current=lambda port, **_kw: _probe(cb.LoginState.LOGGED_IN, "落在业务域"),
        open_login=lambda port: {},
        # 假路径：测试**不许往真实文件系统写**（尤其不许往用户的 home 目录写）
        profile_dir=lambda root, tenant: Path('/fake/profiles') / tenant,
        sleep=lambda _s: None,
        monotonic=FakeClock(),
    )
    defaults.update(overrides)
    return onb.Deps(**defaults)


# ------------------------------------------------------------ 顺利路径

def test_already_logged_in_goes_straight_to_done():
    steps = list(onb.first_run(tenant="kehu-1", deps=make_deps()))

    assert steps[-1].step is onb.Step.DONE
    assert steps[-1].percent == 100
    # **不该让客户白扫一次码**：已经登录了就别弹扫码那一步
    assert not any(p.step is onb.Step.WAIT_SCAN for p in steps)


def test_quick_probe_short_circuits_the_full_one():
    """初筛能确定「没登录」时，**不该再导航一次**去白等几秒。

    这不是抠性能 —— 那几秒里客户面对的是一个没反应的窗口。
    """
    seen: list[bool | None] = []

    def probe(port, **kw):
        seen.append(kw.get("navigate"))
        return _probe(cb.LoginState.LOGGED_OUT)

    steps = list(onb.first_run(tenant="t", deps=make_deps(
        probe=probe,
        read_current=lambda port, **_kw: _probe(cb.LoginState.LOGGED_IN),
    )))
    assert steps[-1].step is onb.Step.DONE
    assert seen == [False], f"完整判据不该被跑：{seen}"


def test_unlogged_then_scan_succeeds():
    clock = FakeClock()
    reads = {"n": 0}

    def read(port, **_kw):
        reads["n"] += 1
        state = cb.LoginState.LOGGED_IN if reads["n"] >= 3 else cb.LoginState.LOGGED_OUT
        return _probe(state)

    steps = list(onb.first_run(
        tenant="t", poll_interval=4.0,
        deps=make_deps(
            probe=lambda port, **_kw: _probe(cb.LoginState.LOGGED_OUT),
            read_current=read, sleep=clock.advance, monotonic=clock,
        ),
    ))

    assert steps[-1].step is onb.Step.DONE
    assert any(p.step is onb.Step.WAIT_SCAN for p in steps)
    assert "耗时" in steps[-1].detail


# ------------------------------------------------------------ ★ 轮询不许动客户的页面

def test_polling_never_reopens_or_navigates():
    """**这条是本模块最要紧的约束。**

    轮询若用 `probe(navigate=True)`，它每轮都会 `find_or_open_tab(TARGET_URL)`：
    客户此刻正停在**登录页**，那个页不在 TARGET_URL 上 →
    每轮**新开一个标签页**（轮询 30 次＝30 个页），还可能把**正在被扫的二维码**导航走。

    代码本身跑不出异常，只会让客户的体验崩掉 —— 所以只能靠这条测试守着。
    """
    calls = {"probe": 0, "read": 0}

    def probe(port, **_kw):
        calls["probe"] += 1
        return _probe(cb.LoginState.LOGGED_OUT)

    def read(port, **_kw):
        calls["read"] += 1
        state = cb.LoginState.LOGGED_IN if calls["read"] >= 3 else cb.LoginState.LOGGED_OUT
        return _probe(state)

    clock = FakeClock()
    steps = list(onb.first_run(
        tenant="t", poll_interval=4.0,
        deps=make_deps(probe=probe, read_current=read,
                       sleep=clock.advance, monotonic=clock),
    ))

    assert steps[-1].step is onb.Step.DONE
    assert calls["probe"] == 1, "初筛之后不该再调 probe（它会导航/新开页）"
    assert calls["read"] >= 3


# ------------------------------------------------------------ 各条死路

def test_missing_browser_tells_the_customer_what_to_install():
    last = onb.run_to_completion(tenant="t", deps=make_deps(find_browser=lambda: None))

    assert last.step is onb.Step.BLOCKED
    assert "Chrome" in last.action_hint


def test_launch_failure_blocks_instead_of_crashing():
    def boom(profile, **_kw):
        raise RuntimeError("profile 正被另一个实例占用")

    last = onb.run_to_completion(tenant="t", deps=make_deps(launch=boom))

    assert last.step is onb.Step.BLOCKED
    assert last.detail and "占用" in last.detail
    assert "Chrome" in last.action_hint


def test_empty_tenant_blocks_before_launching_anything():
    """空租户名必须**当场**拦住 —— 放过去等于所有客户共用一个 profile。"""
    launched = {"n": 0}

    def launch(profile, **_kw):
        launched["n"] += 1
        return {}

    last = onb.run_to_completion(tenant="   ", deps=make_deps(launch=launch))

    assert last.step is onb.Step.BLOCKED
    assert launched["n"] == 0, "连浏览器都不该起"


def test_needs_human_forwards_the_action_hint_verbatim():
    """客户的行动指引来自**判据层**，这一层只负责原样转发。

    如果这一层去猜关键词（理由里含「拦截」还是「滑块」），
    等哪天判据层的文案一改，就会静默失效 —— 这个仓库栽过这种。
    """
    hint = "当前网络环境被平台拦截了，这件事在你这边解决不了 —— 请联系你的服务方"
    deps = make_deps(probe=lambda port, **_kw: _probe(
        cb.LoginState.NEEDS_HUMAN, "落在平台拦截页", action_hint=hint))

    last = onb.run_to_completion(tenant="t", deps=deps)

    assert last.step is onb.Step.BLOCKED
    assert last.action_hint == hint
    assert last.probe is not None and last.probe.state is cb.LoginState.NEEDS_HUMAN


def test_unknown_gets_one_retry_before_giving_up():
    """UNKNOWN 多半只是「页面还没跳完」。直接报错会让客户看到一个本可以自愈的失败。"""
    calls = {"full": 0}

    def probe(port, **kw):
        if not kw.get("navigate"):
            return _probe(cb.LoginState.UNKNOWN, "初筛没结论")
        calls["full"] += 1
        if calls["full"] == 1:
            return _probe(cb.LoginState.UNKNOWN, "还没跳完")
        return _probe(cb.LoginState.LOGGED_IN, "落在业务域")

    last = onb.run_to_completion(tenant="t", deps=make_deps(probe=probe))

    assert last.step is onb.Step.DONE
    assert calls["full"] == 2


def test_unknown_twice_blocks_with_a_retryable_hint():
    last = onb.run_to_completion(
        tenant="t", deps=make_deps(probe=lambda port, **_kw: _probe(cb.LoginState.UNKNOWN, "没结论"))
    )

    assert last.step is onb.Step.BLOCKED
    assert last.action_hint


def test_scan_timeout_is_reported_as_retryable_not_as_failure():
    """超时**不是失败** —— 说成失败会让人去修一个没坏的东西。"""
    clock = FakeClock()
    last = onb.run_to_completion(
        tenant="t", scan_timeout=20.0, poll_interval=4.0,
        deps=make_deps(
            probe=lambda port, **_kw: _probe(cb.LoginState.LOGGED_OUT),
            read_current=lambda port, **_kw: _probe(cb.LoginState.LOGGED_OUT, "仍在登录页"),
            sleep=clock.advance, monotonic=clock,
        ),
    )

    assert last.step is onb.Step.BLOCKED
    assert "再试一次" in last.action_hint
    assert last.waited == pytest.approx(20.0)


def test_visible_slider_during_polling_blocks_immediately():
    clock = FakeClock()
    last = onb.run_to_completion(
        tenant="t", poll_interval=4.0,
        deps=make_deps(
            probe=lambda port, **_kw: _probe(cb.LoginState.LOGGED_OUT),
            read_current=lambda port, **_kw: _probe(
                cb.LoginState.NEEDS_HUMAN, "有可见滑块",
                action_hint="请在浏览器窗口里把滑块拖一下"),
            sleep=clock.advance, monotonic=clock,
        ),
    )

    assert last.step is onb.Step.BLOCKED
    assert "滑块" in last.action_hint
    # 撞上滑块就该停下交人，不该继续轮询到超时
    assert last.waited < 20


# ------------------------------------------------------------ 两套话术

JARGON = ("cookie", "Cookie", "COOKIE", "CDP", "cdp", "profile", "端口", "pid", "调试")


@ pytest.mark.parametrize("scenario", [
    "ok",
    "no_browser",
    "launch_fail",
    "needs_human",
    "unknown",
    "timeout",
])
def test_customer_facing_text_has_no_technical_jargon(scenario: str):
    """**给客户看的那句话里不许出现技术词。**

    客户在这个界面唯一要做的判断是「我该干嘛」。
    出现 cookie / CDP / 端口 这类词，他会开始怀疑自己要不要懂这些 ——
    而他不需要懂，那是我们的事。
    """
    clock = FakeClock()
    if scenario == "ok":
        deps = make_deps()
    elif scenario == "no_browser":
        deps = make_deps(find_browser=lambda: None)
    elif scenario == "launch_fail":
        deps = make_deps(launch=lambda profile, **_kw: (_ for _ in ()).throw(RuntimeError("炸")))
    elif scenario == "needs_human":
        deps = make_deps(probe=lambda port, **_kw: _probe(
            cb.LoginState.NEEDS_HUMAN, "拦截", action_hint="请联系你的服务方"))
    elif scenario == "unknown":
        deps = make_deps(probe=lambda port, **_kw: _probe(cb.LoginState.UNKNOWN, "没结论"))
    else:
        deps = make_deps(
            probe=lambda port, **_kw: _probe(cb.LoginState.LOGGED_OUT),
            read_current=lambda port, **_kw: _probe(cb.LoginState.LOGGED_OUT),
            sleep=clock.advance, monotonic=clock,
        )

    steps = list(onb.first_run(tenant="t", scan_timeout=8.0, poll_interval=4.0, deps=deps))
    assert steps

    for progress in steps:
        for word in JARGON:
            assert word not in progress.message, f"[{scenario}] message 里有技术词：{progress.message}"
            # action_hint 是直接给客户照做的，同样不能有
            assert word not in progress.action_hint, (
                f"[{scenario}] action_hint 里有技术词：{progress.action_hint}"
            )


def test_render_hides_detail_from_the_customer_by_default():
    progress = onb.Progress(
        onb.Step.BLOCKED, "有一步需要你来处理。",
        detail="落在平台拦截页（cloud_ip_bl）", action_hint="请联系你的服务方",
    )

    plain = onb.render_progress(progress)
    assert "请联系你的服务方" in plain
    assert "cloud_ip_bl" not in plain, "技术细节默认不给客户看"

    verbose = onb.render_progress(progress, verbose=True)
    assert "cloud_ip_bl" in verbose, "排障时要看得到"


def test_render_marks_done_and_blocked_differently():
    done = onb.Progress(onb.Step.DONE, "好了")
    blocked = onb.Progress(onb.Step.BLOCKED, "停住了")
    assert onb.render_progress(done).startswith("✓")
    assert onb.render_progress(blocked).startswith("✗")
