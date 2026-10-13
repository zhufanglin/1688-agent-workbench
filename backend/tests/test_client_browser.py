"""客户端登录层的判据测试。

**重点不在覆盖率，在几条「猜错就出事故」的判据：**

* cookie 还留着、但页面已经回到登录页 → 必须判**未登录**
* 被平台拦截（punish / cloud_ip_bl）→ 既不能当已登录，也不能当未登录
* 判不出来（`UNKNOWN`）→ **不许被当成任何一边**
* 租户目录不许被 `../` 穿越 → 那会让一个客户的登录态落到别人机器上

这些错误形态都是**「看起来正常、实际是事故」**——
不会报错、不会崩，只会让客户在某个莫名其妙的地方失败。比抛异常难发现得多。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.collector import client_browser as cb

FULL_COOKIES = ["cookie2", "_tb_token_", "unb", "sgcookie"]

# 显式给候选，不依赖 `sys.platform` —— 否则测试的结论会随跑在哪个系统上而变。
TWO_BROWSERS = (
    (r"C:\Program Files\Google\Chrome\Application\chrome.exe", "chrome"),
    (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "edge"),
)


# ------------------------------------------------------------ 登录判据

def test_cookies_still_present_but_back_on_login_page_means_logged_out():
    """**本模块最重要的一条。**

    cookie 过期后仍留在浏览器里是常态，所以「cookie 在」根本不能证明还在登录。
    只看 cookie 就会宣布「已登录」，然后客户每一步操作都失败，而没有人知道问题在哪。
    """
    probe = cb.judge_login_state(
        "https://login.1688.com/member/signin.htm?from=work", FULL_COOKIES
    )
    assert probe.state is cb.LoginState.LOGGED_OUT
    assert "登录页" in probe.reason
    assert not probe.ok


def test_business_host_means_logged_in_even_without_any_cookie():
    """判据是 **URL**。

    服务端把工作台页面**放行了** —— 这比任何 cookie 都硬，
    因为它是服务端基于完整会话状态做出的决定，不是我们在客户端猜的。
    """
    probe = cb.judge_login_state("https://work.1688.com/", [])
    assert probe.state is cb.LoginState.LOGGED_IN
    assert probe.ok


def test_cookie_names_never_change_the_verdict():
    """**cookie 不参与判定。**

    这里以前写的是「关键 cookie 齐才算登录」——
    下一条（照抄真机读数）会说明为什么那个判据是错的。
    """
    url = "https://work.1688.com/"
    without = cb.judge_login_state(url, [])
    with_all = cb.judge_login_state(url, FULL_COOKIES)
    assert without.state is with_all.state is cb.LoginState.LOGGED_IN
    # 但仍然**如实记下来**，供排障时看现场 —— 记录和判定是两件事
    assert with_all.cookies_seen


def test_real_machine_reading_unlogged_profile_already_has_the_key_cookies():
    """**这条是照抄真机读数写的，别再删掉它。**

    2026-09-17 真机验收，对象是一个**全新、从未登录过**的 profile：
        `看到的关键 cookie：_tb_token_, cookie2`
    而同一个页面落在 `login.taobao.com` —— 明确是**未登录**。

    所以「关键 cookie 都在」**什么也证明不了**。
    我最初在常量注释里写「`_tb_token_` 是登录后才下发的 token」——
    **那是猜的，被这条读数当场证伪。**
    """
    probe = cb.judge_login_state(REAL_LANDING_WHEN_LOGGED_OUT, ["cookie2", "_tb_token_"])
    assert probe.state is cb.LoginState.LOGGED_OUT
    assert "cookie2" in probe.cookies_seen  # 记下来了，但不影响结论


def test_landing_somewhere_else_is_unknown_not_logged_in():
    """落在别的地方（还没跳转完 / 出错页）→ **不许猜**。

    猜成已登录：后面每步都失败；猜成未登录：让人白扫一次码。
    """
    for url in ("about:blank", "chrome-error://chromewebdata/", "https://example.com/"):
        assert cb.judge_login_state(url, FULL_COOKIES).state is cb.LoginState.UNKNOWN


def test_blocked_page_is_never_reported_as_logged_in():
    """**这条是补上去的洞。**

    被拦时 cookie 往往还在，而页面既不是登录页也不是正常页 ——
    不加这条，「不在登录页 + cookie 齐」会一起指向「已登录」，
    于是真正的病因（出口/IP 被拦）永远查不出来。
    """
    url = (
        "https://bixi.alicdn.com/punish/punish:resource:template:cbuSpace:"
        "default_38604715.html?action=deny&cloud_ip_bl=1"
    )
    probe = cb.judge_login_state(url, FULL_COOKIES)
    assert probe.state is cb.LoginState.NEEDS_HUMAN
    assert "出口" in probe.reason or "拦截" in probe.reason
    assert not probe.ok


def test_unknown_url_yields_unknown():
    assert cb.judge_login_state("", FULL_COOKIES).state is cb.LoginState.UNKNOWN


def test_quick_check_can_only_prove_logged_out():
    """初筛**只能证明「没登录」**：一个关键 cookie 都没有 → 这台机器大概没访问过 1688。"""
    assert cb.judge_cookies_only([]).state is cb.LoginState.LOGGED_OUT


def test_quick_check_seeing_cookies_proves_nothing():
    """看到 cookie 时它**必须**说「什么也证明不了」。

    否则调用方会拿它当「已登录」，而真机读数已经证明那个结论是错的 ——
    这正是把初筛和确认分开的原因。
    """
    probe = cb.judge_cookies_only(FULL_COOKIES)
    assert probe.state is cb.LoginState.UNKNOWN
    assert "什么也证明不了" in probe.reason


# ------------------------------------------------------------ URL 识别

@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://login.1688.com/member/signin.htm", True),
        ("https://login.1688.com/member/signin.htm?done=https%3A%2F%2Fwork.1688.com", True),
        ("https://work.1688.com/", False),
        ("https://work.1688.com/?_path_=sellerPro/jinrongfuwu/loanforgoods", False),
        ("https://sycm.1688.com/ms/home/home", False),
    ],
)
def test_login_page_detection(url, expected):
    assert cb.looks_like_login_page(url) is expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://bixi.alicdn.com/punish/x.html?action=deny", True),
        ("https://www.1688.com/punish/abc?cloud_ip_bl=1", True),
        ("https://work.1688.com/", False),
        ("https://login.1688.com/member/signin.htm", False),
    ],
)
def test_blocked_page_detection(url, expected):
    assert cb.looks_like_blocked_page(url) is expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://work.1688.com/", True),
        ("https://sycm.1688.com/ms/home/home", True),
        ("https://login.taobao.com/?x=1", True),  # 也含 taobao.com，所以**顺序**才关键
        ("https://example.com/", False),
        ("about:blank", False),
    ],
)
def test_business_host_detection(url, expected):
    assert cb.looks_like_business_host(url) is expected


def test_login_page_wins_over_business_host():
    """`login.taobao.com` **同时也**含 `taobao.com`。

    所以判断顺序里「登录页」必须排在「业务域」前面 ——
    否则「落在业务域 = 已登录」会把**未登录**判成已登录，
    而那正是最坏的一种错：客户看到「登录正常」，然后每一步都失败。
    """
    probe = cb.judge_login_state("https://login.taobao.com/?redirect_url=x", FULL_COOKIES)
    assert probe.state is cb.LoginState.LOGGED_OUT


# ------------------------------------------------------------ 浏览器查找

def _exists_only(*suffixes: str):
    def exists(path: str) -> bool:
        return any(path.endswith(s) for s in suffixes)
    return exists


def test_chrome_is_preferred_over_edge():
    """顺序即优先级：先用客户装的 Chrome —— 它是验证过不被风控区别对待的那个。"""
    found = cb.find_browser_executable(
        TWO_BROWSERS, exists=_exists_only("chrome.exe", "msedge.exe"),
        which=lambda _n: None, env={},
    )
    assert found is not None
    assert found[1] == "chrome"


def test_falls_back_to_edge_when_chrome_is_missing():
    """客户电脑上可能只有 Edge（Windows 自带）。

    **能兜底，但要如实报出用的是哪个** —— Edge 是否和真 Chrome 一样不被风控区别对待，
    我们**没验过**。把它悄悄当成 Chrome 报上去，等于把一个未验证的假设伪装成事实。
    """
    found = cb.find_browser_executable(
        TWO_BROWSERS, exists=_exists_only("msedge.exe"), which=lambda _n: None, env={},
    )
    assert found is not None
    assert found[1] == "edge"


def test_returns_none_when_nothing_installed():
    assert cb.find_browser_executable(
        TWO_BROWSERS, exists=lambda _p: False, which=lambda _n: None, env={},
    ) is None


def test_env_var_in_path_is_expanded():
    """`%LOCALAPPDATA%` 这类变量必须展开，否则最常见的那种安装位置永远找不到。"""
    seen: list[str] = []

    def exists(path: str) -> bool:
        seen.append(path)
        return False

    cb.find_browser_executable(
        candidates=((r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe", "chrome"),),
        exists=exists, which=lambda _n: None,
        env={"LOCALAPPDATA": r"C:\Users\someone\AppData\Local"},
    )
    assert r"C:\Users\someone\AppData\Local\Google\Chrome\Application\chrome.exe" in seen


def test_falls_back_to_path_lookup():
    found = cb.find_browser_executable(
        candidates=(), exists=lambda _p: False,
        which=lambda name: "/usr/bin/google-chrome" if name == "google-chrome" else None,
        env={},
    )
    assert found == ("/usr/bin/google-chrome", "chrome")


# ------------------------------------------------------------ 租户隔离

def test_profile_is_isolated_per_tenant(tmp_path):
    """每个客户一份 profile。

    混用的后果不是「串味」，是 **A 客户的登录态出现在 B 客户的机器上** ——
    多客户形态下最严重的一类事故。
    """
    first = cb.default_profile_dir(tmp_path, "yangcheng")
    second = cb.default_profile_dir(tmp_path, "kehu-002")
    assert first != second
    assert first.parent == second.parent


@pytest.mark.parametrize("empty", ["", "   ", "\t"])
def test_empty_tenant_is_rejected(empty):
    """空租户名必须**报错**，不能默默退回一个「默认目录」——
    那等于给所有客户开了同一个 profile。"""
    with pytest.raises(ValueError):
        cb.default_profile_dir("/tmp", empty)


@pytest.mark.parametrize("evil", ["../../etc/passwd", r"..\..\Windows", "a/b", r"a\b", ".."])
def test_tenant_cannot_escape_the_profiles_directory(tmp_path, evil):
    """租户名是外部输入，必须当成不可信数据。

    **判据是「最终路径确实落在 profiles 目录下」**，不是「名字被替换过」——
    前者才真正表达了「没穿出去」这件事。
    """
    path = cb.default_profile_dir(tmp_path, evil)
    root = (tmp_path / "chrome-profiles").resolve()
    assert path.resolve().is_relative_to(root), f"{evil!r} 穿出了 profiles 目录：{path}"
    assert ".." not in Path(path).parts


def test_different_tenants_with_similar_names_do_not_collide(tmp_path):
    """`a/b` 和 `a_b` 会被规范化成同一个名字 —— 这也能接受（同名就是同一个租户），
    但反过来，「两个不同的租户名必须给出两个目录」不能破。"""
    one = cb.default_profile_dir(tmp_path, "kehu A")
    two = cb.default_profile_dir(tmp_path, "kehu-B")
    assert one != two


# ------------------------------------------------------------ 页面状态 → 结论
#
# 这一段是**真机验收抓出来的**，不是设计时想出来的。
# 所以它必须变成测试 —— 下次谁改回「用采集的异常判据来判断登录态」，这里立刻红。

REAL_LANDING_WHEN_LOGGED_OUT = (
    "https://login.taobao.com/?redirect_url=https%3A%2F%2Flogin.1688.com%2Fmember%2Fjump.htm"
    "%3Ftarget%3Dhttps%253A%252F%252Fwork.1688.com%252F"
)


def test_unlogged_landing_on_login_page_is_logged_out_not_needs_human():
    """**这条是真机抓出来的坑。**

    第一版在登录探测里复用了 `guard_against_block` —— 那是**采集**用的异常判据：
    在采集语境下「本该是登录态、却突然落到登录页」确实是反常信号，该停下来交人。

    可在登录探测里，**落到登录页就是答案本身**。于是每一次「未登录」都被报成
    「需要人处理」：该请客户扫码的时候，界面告诉他「需要人处理」——
    话术错了，人做的事也就错了。
    """
    page = {"url": REAL_LANDING_WHEN_LOGGED_OUT, "hint": "请登录", "sliderVisible": False}
    probe = cb.conclude_from_page(page, [])
    assert probe.state is cb.LoginState.LOGGED_OUT


def test_visible_slider_escalates_to_needs_human():
    """滑块确实要交人 —— 但触发条件必须是「**看得见**」。"""
    page = {"url": "https://login.1688.com/member/signin.htm",
            "hint": "请按住滑块拖动", "sliderVisible": True}
    probe = cb.conclude_from_page(page, [])
    assert probe.state is cb.LoginState.NEEDS_HUMAN
    assert "滑块" in probe.reason


def test_hidden_slider_container_does_not_escalate():
    """淘系把滑块容器**预加载但隐藏**着。

    只查「存在性」会 100% 误报 —— 每次都喊「有滑块」，人很快就学会无视这条提示，
    然后真有滑块的那一次也没人看。**永远在报警的证据等于没有证据。**
    """
    page = {"url": "https://login.1688.com/member/signin.htm",
            "hint": "扫码登录", "sliderVisible": False}
    assert cb.conclude_from_page(page, []).state is cb.LoginState.LOGGED_OUT


def test_blocked_page_escalates_but_for_a_different_reason():
    """被拦页也报「需要人处理」，但**原因必须写对**。

    两者在界面上都叫「需要人处理」，可人要去做的事完全不同：
    一个是「你扫码」，另一个是「这个出口的 IP 被平台拦了」。
    原因写错，人就一直在做错的事。
    """
    page = {"url": "https://bixi.alicdn.com/punish/x.html?action=deny&cloud_ip_bl=1",
            "hint": "Access denied", "sliderVisible": False}
    probe = cb.conclude_from_page(page, FULL_COOKIES)
    assert probe.state is cb.LoginState.NEEDS_HUMAN
    assert "出口" in probe.reason


# ------------------------------------------------------------ 通行证快照

def _cookie(name: str, value: object = "v", expires: object = -1) -> dict:
    return {"name": name, "value": value, "expires": expires, "httpOnly": True,
            "domain": ".1688.com", "path": "/"}


def test_the_cookie_snapshot_never_stores_the_value_itself():
    """★ cookie 是**凭据**。落盘存明文没有任何收益（我们只要做 diff：谁变了、谁没了），
    风险却是实打实的。所以只存哈希 + 长度。"""
    snapshot = cb.summarize_cookies([_cookie("cookie2", "super-secret-value")])
    assert "super-secret-value" not in json.dumps(snapshot, ensure_ascii=False)
    entry = snapshot["cookies"][0]
    assert len(entry["value_sha"]) == 16
    assert entry["value_len"] == len("super-secret-value")


def test_the_cookie_snapshot_separates_session_level_from_persistent():
    """「会话级」和「有到期时间」是两件事 —— 前者关掉浏览器就没了。
    混在一起看，会把「重启后 cookie 没了」误读成「平台作废了会话」。"""
    snapshot = cb.summarize_cookies([
        _cookie("session_one", expires=-1),
        _cookie("persistent_one", expires=4102444800),
    ])
    assert snapshot["session_level"] == ["session_one"]
    assert snapshot["earliest_expiry_name"] == "persistent_one"
    assert snapshot["earliest_expiry_at"]


def test_the_cookie_snapshot_reports_the_earliest_persistent_expiry():
    snapshot = cb.summarize_cookies([
        _cookie("late", expires=4102444800),
        _cookie("soon", expires=1790000000),
    ])
    assert snapshot["earliest_expiry_name"] == "soon"


def test_the_cookie_snapshot_survives_junk():
    """它是**诊断信息** —— 为了它崩一次不值得。
    `expires: True` 尤其要挡住（`bool` 是 `int` 的子类，会被当成一个很早的时间戳）。"""
    snapshot = cb.summarize_cookies([
        None, "nope", {"name": ""}, 42,
        {"name": "ok", "value": 5, "expires": True},
    ])
    assert snapshot["names"] == ["ok"]
    assert snapshot["cookies"][0]["session_level"] is True
    assert snapshot["cookies"][0]["value_sha"] == ""


def test_an_empty_cookie_snapshot_is_honest():
    snapshot = cb.summarize_cookies([])
    assert snapshot["count"] == 0
    assert snapshot["earliest_expiry_name"] == ""
    assert snapshot["earliest_expiry_at"] == ""


def test_the_cookie_snapshot_says_what_it_is_not():
    """★ 这张快照**不是**「通行证有效期」。它必须自己说清楚 ——
    否则下一个人会拿 `earliest_expiry_at` 当「还能用到几号」，
    而那是把「浏览器侧声称的 cookie 到期」当成了「平台侧的实际有效期」。

    还有一个更根本的未验证点：**通行到底是不是挂在 cookie 上**（也可能是 IP + 设备指纹）。
    """
    snapshot = cb.summarize_cookies([_cookie("cookie2", expires=4102444800)])
    assert "不是" in snapshot["note"]
    assert "还没验证过" in snapshot["note"]
