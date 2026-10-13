"""探针用的浏览器小工具：开页 / 读页 / 撞风控就停。

**为什么单独一个模块**：探针脚本不止一个（搜索页、后台入口……），
"怎么开一个页""撞到拦截怎么判"这两件事必须**只有一处实现** ——
各写一份的话，风控判据会在不同脚本里慢慢漂开，而风控判据漂开的后果是有人照着错的判据继续跑。
"""
from __future__ import annotations

from typing import Callable

from app.services.listing_browser import cdp
from app.services.listing_browser.drivers import RiskControlDetected, classify_risk


class RefusedByPlatform(RuntimeError):
    """平台明确拒了这次访问（截页 / 登录页 / 明确的拦截话术）。

    **不是失败，是不该重试。** 撞上它要停手，而不是换个姿势再来 ——
    风控是按频率与可疑度加码的。
    """


TAB_PROBE_JS = r"""
(() => {
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  return {
    href: String(location.href || '').slice(0, 300),
    title: String(document.title || '').slice(0, 160),
    nodes: document.querySelectorAll('*').length,
    body_text: norm(document.body ? document.body.innerText : '').slice(0, 400),
  };
})()
"""


def find_or_open_tab(port: int, url: str, *, match: Callable[[str], bool] | None = None) -> dict:
    """只有**已经有一个页正好停在目标地址上**时才复用它；否则新开一个。

    为什么不"复用任意一个同域名页"：那会读到**错的那一页** ——
    比如复用到一个商品详情页，却在里面找首页的导航，读出来的候选全是错的，
    而且不报错、看起来就像「平台改版了」。这种错最难查。

    为什么不复用之后就导航过去：导航会把那个页从原来的位置带走，
    而它可能是人正在看的现场。**可以新开页，不可以动已有的页。**
    """
    wanted = url.rstrip("/")
    for target in cdp.list_targets(port=port):
        if target.get("type") != "page":
            continue
        current = str(target.get("url") or "").rstrip("/")
        if current == wanted or (match is not None and match(current)):
            return target
    return cdp.open_tab(port=port, url=url)


def read_page(session) -> dict:
    """读一次页面基本信息。读不到就返回空 dict —— 观察失败不该变成一次新故障。"""
    try:
        state = session.evaluate(TAB_PROBE_JS)
    except Exception:  # noqa: BLE001
        return {}
    return state if isinstance(state, dict) else {}


def guard_against_block(session, *, what: str) -> dict:
    """读页面；如果落在拦截页 / 登录页上，**停手并说清楚**，返回现场。

    判据复用驱动里那套 `classify_risk`：只认**具体**信号（地址、已知容器、明确话术）。
    另外补一条驱动里没有的：`punish` / `Access denied` 这种**整页拒绝** ——
    2026-09-16 实测服务器 IP 打开买家侧前台时落到的就是它（`cloud_ip_bl`）。
    """
    state = read_page(session)
    href = str(state.get("href") or "")
    title = str(state.get("title") or "")
    body = str(state.get("body_text") or "")
    nodes = int(state.get("nodes") or 0)

    if "bixi.alicdn.com/punish" in href or "action=deny" in href:
        raise RefusedByPlatform(
            f"{what}：平台直接拒了这次访问（落到了 punish/deny 页）。\n"
            f"  URL  ：{href[:160]}\n"
            f"  标题 ：{title}\n"
            f"  正文 ：{body[:160]}\n"
            f"  这是 IP / 网络层面的拒绝，**不是登录态问题也不是频率问题** —— "
            f"重试与换姿势都不会有用。现场留着，别关标签页。"
        )
    if nodes and nodes < 60:
        # 页面几乎是空的，但又不是已知的拦截页 —— 多半是被换成了别的壳，露出来。
        state["suspicious_empty"] = True

    verdict = classify_risk({
        "href": href, "title": title, "markers": [], "hints": [],
        "overlay": None,
    })
    if verdict is not None:
        raise RefusedByPlatform(f"{what}：{verdict[1]}\n  URL：{href[:160]}")
    return state


__all__ = [
    "RefusedByPlatform",
    "RiskControlDetected",
    "find_or_open_tab",
    "guard_against_block",
    "read_page",
]
