"""首次配置：从「刚装好」到「可以开始干活」。

## 为什么单独一层

客户装完之后看到的**第一个东西**就是这个流程。它只需要回答三个问题：

1. 现在在干什么？
2. 需要我做什么？
3. 好了没有？

写成一层独立的东西，而不是散在 CLI 里，是因为它将来还要接到网页上 ——
**流程逻辑只有一份，界面可以换**。

## 为什么是生成器

每走一步 `yield` 一个 `Progress`，而不是一次跑完再返回结果：

* CLI 可以逐行打出来（客户看得见进度，而不是对着一个卡住的窗口）；
* **以后接 Web / SSE 用的是同一份流程**（这个项目里 SSE 是既定的推送方式）；
* 换界面不用重写流程 —— 也就不会出现「CLI 版和网页版行为不一样」这种最难查的问题。

## 两套话术（这是客户看的第一个界面，别搞混）

* `Progress.message` —— **给客户看**。不能出现 cookie / CDP / profile 这些词。
* `Progress.detail`  —— **给你排障看**。可以有技术细节，客户界面默认不显示。

混在一起的后果是双向的：要么客户看不懂，要么你查不出问题。

## 客户形态下**不需要**「截图给人扫」

浏览器是**有头的**，窗口就在客户眼前 —— 他直接扫屏幕上的二维码。
`capture_login_qr` 是给**服务器**（没有显示器）准备的兜底，
这里只在「窗口被挡住 / 走远程桌面」时才用得上，所以它是**可选的**。

## 它**不**做的事

**不代登录、不代过滑块。** 只负责「把该看的摆到客户眼前」+「判断好了没有」。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Iterator

from app.services.collector import client_browser as cb


_DEFAULT_PROFILE_ROOT = cb.DEFAULT_PROFILE_ROOT
"""每个客户的数据放**用户目录**，不放代码目录。

为什么不放代码目录：客户形态下这个程序可能被装在 `Program Files` 这类
**没有写权限**的地方；而且把登录态放进程序目录，卸载或更新时很容易一起删掉。
`~/.1688-agent/` 才是这类「程序的数据」该待的地方。

（常量本体挪到了 `client_browser.DEFAULT_PROFILE_ROOT` —— 启动浏览器的入口
不止首次配置一个了，路径跟着「谁在用它」走。这里保留别名，老引用不动。）
"""


START_PAGE = Path(__file__).resolve().parent / "web" / "start.html"
"""引导页的 HTML 文件。

**路径常量放在这一层，不放 api 层**：这个页面属于「首次配置」这件事本身，
api 层只是把它端出去而已。**路径跟着内容走，别跟着「谁在用它」走** ——
否则将来换个入口（比如做成桌面窗口）时，文件位置就变成了误导。
"""


class Step(str, Enum):
    CHECK_ENV = "check_env"
    LAUNCH = "launch"
    PROBE = "probe"
    WAIT_SCAN = "wait_scan"
    DONE = "done"
    BLOCKED = "blocked"


@dataclass
class Progress:
    step: Step
    message: str
    """给**客户**看的一句话。"""
    detail: str = ""
    """给**排障**看的。客户界面默认不显示。"""
    action_hint: str = ""
    """客户现在该做什么。直接取自判据层（`LoginProbe.action_hint`），不在这里猜。"""
    percent: int = 0
    waited: float = 0.0
    probe: cb.LoginProbe | None = None

    @property
    def finished(self) -> bool:
        return self.step in (Step.DONE, Step.BLOCKED)

    @property
    def ok(self) -> bool:
        return self.step is Step.DONE


@dataclass
class Deps:
    """可注入的依赖。

    **全部有默认值** —— 生产代码不用管；测试里换成假的，就能在毫秒内跑完整流程，
    包括「等了 5 分钟没扫码」这种真机要等 5 分钟的分支。
    """
    find_browser: Callable[[], tuple[str, str] | None] = cb.find_browser_executable
    launch: Callable[..., dict] = cb.launch
    probe: Callable[..., cb.LoginProbe] = cb.probe_login
    read_current: Callable[..., cb.LoginProbe] = cb.read_current_page_login
    open_login: Callable[[int], dict] = cb.open_login_page
    profile_dir: Callable[[str | Path, str], Path] = cb.default_profile_dir
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic


def first_run(
    *,
    tenant: str,
    port: int = cb.DEFAULT_CDP_PORT,
    profile_root: str | Path = _DEFAULT_PROFILE_ROOT,
    headless: bool = False,
    scan_timeout: float = 300.0,
    poll_interval: float = 4.0,
    probe_wait: float = 6.0,
    deps: Deps | None = None,
) -> Iterator[Progress]:
    """跑一遍首次配置。**每一步 yield 一次**。

    `tenant` 是必填的：登录态必须按客户隔离（见 `cb.default_profile_dir`）。

    ⏱ `scan_timeout` 默认 5 分钟 —— 够了：真人在跟前扫码一般 30 秒内完成，
    留这么久是给「手机不在手边、去找手机」这种情况的余量。
    """
    deps = deps or Deps()

    # ---------------------------------------------------------- ⓪ 租户
    #
    # **自己校验租户，不依赖 `deps.profile_dir`。**
    # 第一版把这条护栏放在 `default_profile_dir()` 里 —— 那是**别人的实现**，
    # 测试里换成假路径之后，护栏就**静默消失**了（测试当场抓到的）。
    # 而「租户不能为空」是这一层的职责：**空租户 = 所有客户共用一个登录态**，
    # 在多客户形态下这是最严重的一类事故。
    if not tenant or not tenant.strip():
        yield Progress(
            Step.BLOCKED, "配置有问题，暂时没法继续。",
            detail="租户标识是空的 —— 空租户会让不同客户共用一个登录态",
            action_hint="请联系你的服务方",
            percent=100,
        )
        return

    # ---------------------------------------------------------- ① 环境
    yield Progress(Step.CHECK_ENV, "正在检查运行环境…", percent=5)

    found = deps.find_browser()
    if not found:
        yield Progress(
            Step.BLOCKED,
            "这台电脑上没找到 Chrome 或 Edge，需要先装一个浏览器。",
            detail="find_browser_executable() 返回 None（Windows 常见路径与 PATH 都找过了）",
            action_hint="装一个 Google Chrome（推荐）或使用系统自带的 Edge，然后重新打开本程序",
            percent=100,
        )
        return

    executable, kind = found
    # **如实报出用的是哪个**：Edge 是否和真 Chrome 一样不被风控区别对待，我们**没验过** ——
    # 悄悄当成 Chrome 报上去，等于把一个未验证的假设伪装成事实。
    kind_note = "Chrome" if kind == "chrome" else f"{kind}（能用，但 Chrome 更稳）"
    yield Progress(
        Step.CHECK_ENV, f"浏览器：{kind_note}",
        detail=executable, percent=15,
    )

    # ---------------------------------------------------------- ② 起浏览器
    yield Progress(Step.LAUNCH, "正在启动浏览器…", percent=25)

    try:
        profile = deps.profile_dir(profile_root, tenant)
    except ValueError as error:   # 空租户名 —— 必须当场炸，不能默默共用目录
        yield Progress(
            Step.BLOCKED, "配置有问题，暂时没法继续。",
            detail=f"default_profile_dir 拒绝了这个租户名：{error}",
            action_hint="请联系你的服务方",
            percent=100,
        )
        return

    try:
        info = deps.launch(profile, port=port, headless=headless)
    except RuntimeError as error:
        yield Progress(
            Step.BLOCKED, "浏览器没能启动。",
            detail=str(error),
            action_hint="先关掉所有 Chrome 窗口，再重新打开本程序试一次",
            percent=100,
        )
        return

    reused = info.get("reused")
    yield Progress(
        Step.LAUNCH,
        "浏览器已就绪。" if reused else "浏览器已启动。",
        detail=f"pid={info.get('pid')} port={info.get('port')} profile={info.get('profile')}",
        percent=40,
    )

    # ---------------------------------------------------------- ③ 登录态
    yield Progress(Step.PROBE, "正在检查登录状态…", percent=45)

    # 先跑**便宜的一级**：初筛能确定「没登录」就不用先导航一次白等几秒。
    quick = deps.probe(port, navigate=False)
    if quick.state is cb.LoginState.LOGGED_OUT:
        verdict = quick
    else:
        verdict = deps.probe(port, wait=probe_wait, navigate=True)
        if verdict.state is cb.LoginState.UNKNOWN:
            # UNKNOWN 多半只是「页面还没跳完」。再给一次机会再下结论 ——
            # 直接报 BLOCKED 会让客户看到一个本可以自愈的错误。
            yield Progress(
                Step.PROBE, "页面还没稳定，再确认一次…",
                detail=verdict.reason, percent=50,
            )
            deps.sleep(3.0)
            verdict = deps.probe(port, wait=probe_wait, navigate=True)

    if verdict.state is cb.LoginState.LOGGED_IN:
        yield Progress(
            Step.DONE, "已经登录好了，可以直接开始。",
            detail=verdict.reason, percent=100, probe=verdict,
        )
        return

    if verdict.state is cb.LoginState.NEEDS_HUMAN:
        # 注意：这里**不是失败**。重跑一百次也一样 —— 该做的是把该看的摆到人眼前。
        yield Progress(
            Step.BLOCKED, "有一步需要你来处理，现在没法继续。",
            detail=verdict.reason,
            action_hint=verdict.action_hint,
            percent=100, probe=verdict,
        )
        return

    if verdict.state is cb.LoginState.UNKNOWN:
        yield Progress(
            Step.BLOCKED, "没能确认登录状态，先停在这里（可以重试）。",
            detail=verdict.reason,
            action_hint=verdict.action_hint or "稍后再试一次；如果一直这样，请联系你的服务方",
            percent=100, probe=verdict,
        )
        return

    # ---------------------------------------------------------- ④ 扫码
    deps.open_login(port)
    hint = verdict.action_hint or "请用手机上的 1688 或淘宝 App，扫浏览器窗口里的二维码"
    yield Progress(
        Step.WAIT_SCAN, "请扫码登录 —— 浏览器窗口已经打开。",
        detail=verdict.reason,
        action_hint=hint,
        percent=60, probe=verdict,
    )

    started = deps.monotonic()
    deadline = started + scan_timeout
    last = verdict

    while deps.monotonic() < deadline:
        deps.sleep(poll_interval)
        # ⚠️ 轮询只读**当前页**，绝不导航、绝不新开标签页 ——
        # 客户此刻正在那个页面上扫码，动它等于把二维码换掉（见 cb.wait_for_login 的说明）。
        last = deps.read_current(port)
        waited = deps.monotonic() - started

        if last.state is cb.LoginState.LOGGED_IN:
            yield Progress(
                Step.DONE, "登录成功，可以开始了。",
                detail=f"耗时 {waited:.0f} 秒 | {last.reason}",
                percent=100, waited=waited, probe=last,
            )
            return

        if last.state is cb.LoginState.NEEDS_HUMAN:
            yield Progress(
                Step.BLOCKED, "这一步需要你来处理。",
                detail=last.reason,
                action_hint=last.action_hint,
                percent=100, waited=waited, probe=last,
            )
            return

        yield Progress(
            Step.WAIT_SCAN, f"等待扫码…（已等 {waited:.0f} 秒）",
            detail=last.reason,
            action_hint=hint,
            percent=min(95, 60 + int(waited / 10)),
            waited=waited, probe=last,
        )

    yield Progress(
        Step.BLOCKED, "等了一会儿还没等到扫码完成，先停在这里。",
        detail=f"超过 {scan_timeout:.0f} 秒（最后状态：{last.reason}）",
        action_hint="再试一次就行；如果二维码显示不出来，换个网络或让服务方看看",
        percent=100, waited=scan_timeout, probe=last,
    )


def render_progress(progress: Progress, *, verbose: bool = False) -> str:
    """把一步进度渲染成给人看的文本。

    **纯函数** —— 所以「客户看到的那句话对不对」是能测的，不用起终端去肉眼验。
    """
    if progress.step is Step.DONE:
        icon = "✓"
    elif progress.step is Step.BLOCKED:
        icon = "✗"
    else:
        icon = "·"

    lines = [f"{icon} {progress.message}"]
    if progress.action_hint:
        lines.append(f"     → {progress.action_hint}")
    if verbose and progress.detail:
        lines.append(f"     [详情] {progress.detail}")
    return "\n".join(lines)


def run_to_completion(**kwargs) -> Progress:
    """把流程跑到底，只返回最后一步。

    给「不关心过程、只要结论」的调用方（脚本、测试）用。
    CLI 和网页应该用 `first_run` 拿逐步进度 —— 那才是客户要看的。
    """
    last: Progress | None = None
    for progress in first_run(**kwargs):
        last = progress
    assert last is not None, "first_run 至少要 yield 一次"
    return last
