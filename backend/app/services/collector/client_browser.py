"""客户端形态下「起浏览器 + 管登录态」这一层。

## 为什么会有这个模块

用户是**服务商**，系统最终要**部署到每个客户的电脑上**（不是集中在一台服务器）。
在这个形态下，每个客户接入时**唯一必做的动作**就是**登录一次 1688** ——
所以这一步顺不顺，直接决定客户愿不愿意用。

## 与服务器版（`deploy/scripts/start-chrome.py`）的差别

| 服务器 | 客户端（本模块） |
|---|---|
| Xvfb 虚拟屏（没显示器） | **不需要** —— 客户有真桌面，直接起有头 Chrome |
| x11vnc + SSH 隧道看画面 | **不需要** —— 浏览器就在客户眼前 |
| 人靠 VNC 扫码 | **靠 CDP 截图**（更短：不用让客户装 VNC 客户端） |
| profile 固定在 `/var/lib/1688-agent/` | **每个客户一份**，放客户本机数据目录 |

**能搬的直接搬**：持久 profile、CDP 只绑回环、二维码判据（尺寸 / 过期字样 / 滑块要「可见」才算）。
**不能搬的**：Xvfb / x11vnc —— Windows 上不存在，也不需要。

## 登录态怎么判（两级，缺一不可）

**一级（便宜）**：读 cookie。1688/淘系的关键登录 cookie 是 `cookie2` + `_tb_token_`，
而且**都是 HttpOnly** —— 页面里的 `document.cookie` **读不到**，必须走 CDP 的 `Network.getCookies`。

**二级（准）**：cookie 在 ≠ 还有效（过期了 cookie 也可能还留着）。
所以最终判据是**打开一个需要登录的页面，看它落在哪**：
  * 落在 `login.1688.com` / 含 `signin` → 没登录（或已过期）
  * 落在 `work.1688.com` 这类已登录域 → 登录有效

**为什么必须分两级**：一级很便宜（一次 CDP 调用），可以先用它决定「要不要弹二维码」；
二级贵（要导航 + 等页面），只在需要确认时跑。
**但绝不能只用一级就宣布「已登录」** —— 那会让客户看到「已登录」，然后后面每一步操作都失败。

## 本模块**不做**的事（沿用项目铁律）

**不代做登录，不代过滑块。** 只负责「把二维码截出来给人看」和「判断登没登上」。
账号密码与滑块**永不自动化** —— 那条线从项目第一天起就没动过。
"""
from __future__ import annotations

import base64
import hashlib
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from app.services.listing_browser import cdp

# ---------------------------------------------------------------- 常量

DEFAULT_CDP_PORT = 19223
"""客户端默认端口。

**刻意避开 9222**：那是「本机那个跑着的 Chrome」的惯用口，而客户电脑上很可能
真有一个他自己在用的 9222（或别的程序占着）。撞口会让我们的实例起不来，
更坏的情况是**连上了客户的浏览器**去操作 —— 那是绝不能发生的事。
"""

DEFAULT_PROFILE_ROOT = Path.home() / ".1688-agent" / "clients"
"""客户 profile 的**根目录**（每个租户一个子目录，见 `default_profile_dir`）。

放在用户目录而不是代码目录：客户形态下程序可能装在没有写权限的地方，
而且登录态跟着程序目录走，卸载/更新时就容易被一起删掉。
（之前这个常量长在 `onboarding` 里 —— 但启动浏览器这件事不再只有首次配置
一个入口，路径常量就该跟着「谁在用它」挪到这一层来。）
"""

LOGIN_HOST_HINT = "login.1688.com"
LOGIN_PATH_HINTS = ("signin", "login")
TARGET_URL = "https://work.1688.com/"
"""探测登录态用的目标页。**它必须是一个「登录才能看」的页** —— 判据成立全靠这一点。"""

LOGIN_URL = "https://login.1688.com/member/signin.htm"
"""登录页。注意**实际打开时常会跳去 `login.taobao.com`**（淘系统一登录），
所以别用「URL 是否等于它」来判断有没有到登录页 —— 那永远不成立。
判断用 `looks_like_login_page()`。"""

# 平台拦截页的特征。
#
# **必须单独认出来，否则会误判成「已登录」** —— 实测过：被拦时 cookie 可能还留着，
# 而页面已经不是登录页了，于是「不在登录页 + cookie 齐」两条同时成立。
# 这正是本项目踩过的坑（把 SPA fallback 当成风控 / 反过来也一样）：
# **判据要落到内容上，不能只看「像不像登录页」。**
BLOCKED_HOST_HINTS = ("bixi.alicdn.com",)
BLOCKED_PATH_HINTS = ("punish", "cloud_ip_bl", "captcha")

COOKIE_PROBE_URLS = (
    "https://1688.com",
    "https://work.1688.com",
    "https://sycm.1688.com",
)

KEY_LOGIN_COOKIES = ("cookie2", "_tb_token_")
# ⚠️ **它们不是登录凭证 —— 只是「这台机器访问过 1688」的痕迹。**
#
# 真机实测（2026-09-17）：在一个**全新、从未登录过的** profile 里，
# `cookie2` 和 `_tb_token_` **已经存在**（会话级，未登录就会下发）。
#
# 我最初在这里写的是「`_tb_token_` 是登录后才下发的 token」—— **那是猜的，被真机读数当场证伪**。
# 所以这两个名字现在的用途只有一个：**诊断输出**（打印出来给人看现场），
# **不参与任何判定**。判断登录与否一律看落地域名（见 judge_login_state）。

QR_EXPIRE_HINTS = ("失效", "已过期", "过期", "重新获取", "点击刷新", "刷新二维码")
SLIDER_SELECTORS = "[id^=nc_], .nc-container, .nc_scale, .nc_wrapper"

# Windows 上 Chrome/Edge 的常见安装位置。**顺序即优先级**：Chrome 优先。
# Edge 是 Chromium 内核、CDP 兼容，能兜底 —— 但**它是否和真 Chrome 一样不被风控区别对待，未验证**，
# 所以标成次选，并且在结果里把用的是哪一个**如实报出来**（不要让人以为「都一样」）。
_WINDOWS_BROWSER_CANDIDATES = (
    (r"C:\Program Files\Google\Chrome\Application\chrome.exe", "chrome"),
    (r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe", "chrome"),
    (r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe", "chrome"),
    (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "edge"),
    (r"C:\Program Files\Microsoft\Edge\Application\msedge.exe", "edge"),
)

_MACOS_BROWSER_CANDIDATES = (
    ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "chrome"),
    ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "edge"),
)

_LINUX_BROWSER_CANDIDATES = (
    ("/usr/bin/google-chrome-stable", "chrome"),
    ("/usr/bin/google-chrome", "chrome"),
    ("/usr/bin/chromium-browser", "chromium"),
    ("/usr/bin/microsoft-edge", "edge"),
)


class LoginState(str, Enum):
    """登录态。**四类，不是布尔** —— 因为它们对应的动作完全不同。"""

    LOGGED_IN = "logged_in"
    """确认可用（二级判据通过了）。"""

    LOGGED_OUT = "logged_out"
    """确认没登录 / 已过期 → 该弹二维码了。"""

    NEEDS_HUMAN = "needs_human"
    """有人必须亲自处理的东西（滑块 / 二维码过期没刷出来 / 账号异常）。
    **不是失败** —— 重跑一百次也一样，该做的是把画面给人看。"""

    UNKNOWN = "unknown"
    """判不出来（页面没加载完 / 网络不通 / 出口被拦）。
    **不许当成 logged_in，也不许当成 logged_out** —— 猜错两边都坏：
    当已登录 → 后面每步都失败；当未登录 → 让人白扫一次码。"""


@dataclass
class LoginProbe:
    state: LoginState
    reason: str
    """给**排障**看的：为什么是这个结论。可以有技术细节。"""
    action_hint: str = ""
    """给**客户**看的：现在该做什么。

    **由判据层给，不让上层去猜关键词** —— 理由里写的是「出口被拦」还是「有滑块」，
    如果拿去按关键词 if/else，等哪天文案一改就静默失效
    （这个仓库栽过：靠匹配报错文案来分类）。**结构化的东西就该是个字段。**
    """
    cookies_seen: list[str] = field(default_factory=list)
    landed_url: str = ""
    page_note: str = ""

    @property
    def ok(self) -> bool:
        return self.state is LoginState.LOGGED_IN


# ---------------------------------------------------------------- 纯函数（可测）

def looks_like_login_page(url: str) -> bool:
    """URL 看起来是不是登录页。

    **只认具体特征，不认「像不像」**：项目里吃过「判据太宽 → 每次稳定误报」的亏。
    """
    lowered = (url or "").lower()
    if LOGIN_HOST_HINT in lowered:
        return True
    path_and_query = lowered.split("://")[-1]
    return any(hint in path_and_query for hint in LOGIN_PATH_HINTS)


def looks_like_blocked_page(url: str) -> bool:
    """URL 看起来是不是平台的**拦截页**（既不是登录页，也不是正常页）。"""
    lowered = (url or "").lower()
    if any(hint in lowered for hint in BLOCKED_HOST_HINTS):
        return True
    return any(hint in lowered for hint in BLOCKED_PATH_HINTS)


def judge_login_state(url: str, cookie_names: Iterable[str] = ()) -> LoginProbe:
    """**核心判据（纯函数）**：给定**落地 URL**（cookie 名只作诊断）判断登录态。

    ## ★ 判据是 URL，不是 cookie

    **为什么不能靠 cookie**：真机实测（2026-09-17）—— 在一个**全新、从未登录过的** profile 里，
    `cookie2` 和 `_tb_token_` **已经存在**（会话级，未登录就会下发）。
    所以「关键 cookie 都在」这句话**什么也证明不了**。
    （我最初在注释里写它们是「登录后才下发」—— 那是猜的，被真机读数当场证伪。）

    ## 为什么 URL 就够

    我们探的目标页（`work.1688.com` 卖家工作台）**必须登录才能看**，于是：
      * 落在登录页 → 服务端**把我们送过来了** → 未登录（**服务端说的，不是猜的**）
      * 落在业务域 → 服务端**放行了** → 已登录

    ⚠️ **这个推理的前提是「目标页必须登录」**。所以 `TARGET_URL` 不能随手换成一个
    游客也能看的页面（那会让「落在业务域」不再等于「已登录」）。

    ## 顺序（拦截页必须最前）

    被拦时 cookie 还在、页面又不像登录页 —— 后面几条判据会**一起指向「已登录」**，
    于是客户看到「登录正常」而每一步操作都失败，真正的病因（出口被拦）永远查不出来。
    """
    seen = sorted(
        {str(name).lower() for name in cookie_names} & {c.lower() for c in KEY_LOGIN_COOKIES}
    )

    if not url:
        return LoginProbe(
            LoginState.UNKNOWN, "拿不到落地地址",
            action_hint="页面还没准备好，正在重试…", cookies_seen=seen,
        )

    if looks_like_blocked_page(url):
        return LoginProbe(
            LoginState.NEEDS_HUMAN,
            f"落在平台拦截页（{url[:80]}）—— 这不是登录问题，是**出口/IP 被拦**。"
            "cookie 此时可能还留着，所以千万不能当成「已登录」",
            action_hint="当前网络环境被平台拦截了，这件事在你这边解决不了 —— 请联系你的服务方",
            cookies_seen=seen,
            landed_url=url,
        )

    if looks_like_login_page(url):
        return LoginProbe(
            LoginState.LOGGED_OUT,
            f"落在登录页（{url[:80]}）—— **是服务端把我们送过来的**，这是未登录的确凿证据",
            action_hint="需要登录：请用手机上的 1688 或淘宝 App 扫浏览器窗口里的二维码",
            cookies_seen=seen,
            landed_url=url,
        )

    if looks_like_business_host(url):
        return LoginProbe(
            LoginState.LOGGED_IN,
            f"落在 1688 业务域（{url[:80]}）—— 而目标页必须登录才能看，服务端放行了",
            cookies_seen=seen,
            landed_url=url,
        )

    return LoginProbe(
        LoginState.UNKNOWN,
        f"落在既不是登录页、也不是 1688 业务域的地方（{url[:80]}）—— 判不出来。"
        "不许当已登录（后续每步都会失败），也不许当未登录（可能只是还没跳转完）",
        action_hint="页面还没稳定，正在重试…",
        cookies_seen=seen,
        landed_url=url,
    )


def _expand(path: str, environment: dict) -> str:
    """展开 `%LOCALAPPDATA%` / `$HOME` 这类变量。

    **用自己的实现而不是 `os.path.expandvars`**：后者读的是真实环境变量，
    测试里就没办法注入。判据必须能注入才测得动 —— 这是这个仓库的既有习惯。
    """
    expanded = path
    for key, value in environment.items():
        expanded = expanded.replace(f"%{key}%", str(value)).replace(f"${{{key}}}", str(value))
        if expanded.startswith(f"${key}/"):
            expanded = str(value) + expanded[len(key) + 1:]
    return expanded


def judge_cookies_only(cookie_names: Iterable[str]) -> LoginProbe:
    """**初筛：只能证明「没登录」，不能证明「登录了」。**

    ⚠️ 真机实测（2026-09-17）：**全新、从未登录过的** profile 里就已经有 `cookie2` / `_tb_token_`。
    所以「关键 cookie 都在」这个方向**永远是 UNKNOWN**（它什么也证明不了）。

    唯一还有价值的是**反过来**：一个都没有 → 这台机器大概从没访问过 1688 → 可以直接弹二维码，
    省掉一次导航 + 等待。
    """
    seen = sorted(
        {str(name).lower() for name in cookie_names} & {c.lower() for c in KEY_LOGIN_COOKIES}
    )
    if not seen:
        return LoginProbe(
            LoginState.LOGGED_OUT,
            "初筛：一个关键 cookie 都没有 —— 这台机器大概还没访问过 1688，可以直接弹二维码",
        )
    return LoginProbe(
        LoginState.UNKNOWN,
        f"初筛：看到 {', '.join(seen)}，但这**什么也证明不了**（实测未登录时它们也存在）"
        " → 必须跑完整判据（看落地域名）才算数",
        cookies_seen=seen,
    )


def find_browser_executable(
    candidates: Sequence[tuple[str, str]] | None = None,
    *,
    exists: Callable[[str], bool] = os.path.isfile,
    which: Callable[[str], str | None] = shutil.which,
    env: dict | None = None,
) -> tuple[str, str] | None:
    """找可用的浏览器，返回 `(路径, 种类)`；找不到返回 `None`。

    `exists` / `which` / `env` 都可注入 —— 单元测试不用真的在磁盘上摆一个 Chrome。
    **这条不是洁癖**：判据如果要靠"这台机器上恰好装着什么"才能测，
    那它在别的机器上就是没测过的。
    """
    environment = dict(os.environ) if env is None else env

    if candidates is None:
        if sys.platform.startswith("win"):
            candidates = _WINDOWS_BROWSER_CANDIDATES
        elif sys.platform == "darwin":
            candidates = _MACOS_BROWSER_CANDIDATES
        else:
            candidates = _LINUX_BROWSER_CANDIDATES

    for raw_path, kind in candidates:
        path = _expand(raw_path, environment)
        if exists(path):
            return path, kind

    # 最后再试一次 PATH（有些人是绿色版 / 自定义安装）
    for name, kind in (("chrome", "chrome"), ("google-chrome", "chrome"),
                       ("msedge", "edge"), ("chromium", "chromium")):
        found = which(name)
        if found:
            return found, kind
    return None


def qr_probe_script() -> str:
    """读登录页状态的页面内脚本。

    判据三条**全部继承自服务器版**（`scripts/remote_chrome_shot.py`），
    因为它们都是花钱买来的：
      ① **二维码尺寸**：真二维码是 100px 以上的方块；光「有 canvas」不算 ——
         二维码**过期后 canvas 还在**，扫不出东西，人只会以为是自己手机的问题。
      ② **过期字样**：页面明说失效了就别让人白扫。
      ③ **滑块要「可见」才算数**：淘系登录页会把风控滑块容器**预先加载在 DOM 里但隐藏着**，
         只查存在性会 100% 误报 —— 每条都喊「有滑块」，人很快就学会无视提示了。
    """
    return """
(() => {
  const body = document.body ? document.body.innerText : '';
  const shown = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 4 && r.height > 4 && el.offsetParent !== null;
  };
  const qr = document.querySelector('canvas, img[src*="qrcode"], img[src*="qr"]');
  let qrBox = null;
  if (qr) {
    const r = qr.getBoundingClientRect();
    qrBox = {tag: qr.tagName, w: Math.round(r.width), h: Math.round(r.height)};
  }
  const sliderNode = [...document.querySelectorAll('%s')].find(shown);
  return JSON.stringify({
    url: location.href.slice(0, 160),
    title: document.title,
    qrBox: qrBox,
    qrLooksReal: !!(qrBox && qrBox.w >= 100 && qrBox.h >= 100),
    expired: /%s/.test(body),
    sliderVisible: shown(sliderNode),
    hint: body.replace(/\\s+/g, ' ').slice(0, 200),
  });
})()
""" % (SLIDER_SELECTORS, "|".join(QR_EXPIRE_HINTS))


# ---------------------------------------------------------------- 浏览器进程

def cdp_alive(port: int, timeout: float = 2.0) -> dict | None:
    """这个端口上有没有一个活着的、可调试的浏览器？"""
    try:
        return cdp.browser_version(port=port, timeout=timeout)
    except Exception:  # noqa: BLE001  —— 连不上就是连不上，不关心具体异常类型
        return None


def launch(
    profile_dir: str | Path,
    *,
    port: int = DEFAULT_CDP_PORT,
    headless: bool = False,
    wait_ready: float = 45.0,
    extra_args: Sequence[str] = (),
) -> dict:
    """起一个**独立 profile** 的浏览器并等 CDP 就绪。

    **幂等**：端口上已经有可调试实例就直接复用，不重复起 ——
    重复起会让客户桌面上出现一堆 Chrome 窗口，而且**两个实例抢同一个 profile 会互相弄坏登录态**。

    `headless` 默认 **False**：客户形态下要让人能**看见**登录页（扫码、必要时自己滑滑块）。
    无头模式在这里没有意义，反而会让人以为「程序没反应」。

    返回 `{"pid", "port", "kind", "reused", "profile"}`。
    """
    existing = cdp_alive(port)
    if existing:
        return {
            "pid": None,
            "port": port,
            "kind": existing.get("Browser", "unknown"),
            "reused": True,
            "profile": str(profile_dir),
        }

    found = find_browser_executable()
    if not found:
        raise RuntimeError(
            "在这台机器上找不到 Chrome / Edge。"
            "客户端形态下必须有一个**真实**的 Chromium 系浏览器 —— "
            "内置的无头内核会被风控拦住，滑块怎么都过不去。"
        )
    executable, kind = found

    # ⚠️ **必须 resolve 成绝对路径再交给 Chrome。**
    #
    # 相对路径会随「谁在调它」而变：脚本跑时相对项目根、服务跑时相对 `backend/`，
    # 而 Chrome 自己解析相对 `--user-data-dir` 的基准又是它自己的工作目录 ——
    # 三者对不上时 Chrome 会**退回默认 profile**，于是撞上使用者自己开着的那个浏览器，
    # 表现成「启动后立刻退出（码 0）」。
    #
    # 这个错误跟真实原因**毫无字面关系** —— 我照着它查了一轮才定位到路径上。
    # 所以修的不只是路径，还有下面那条错误信息里必须带上实际用的 profile。
    profile = Path(profile_dir).expanduser().resolve()
    profile.mkdir(parents=True, exist_ok=True)

    args = [
        executable,
        f"--remote-debugging-port={port}",
        # **只绑回环**：CDP 端口等于「能完全控制这个浏览器（含已登录的 1688 会话）」，绝不能对外开。
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-dev-shm-usage",
        "--disable-features=Translate,OptimizationHints",
        "--window-size=1440,900",
        "--window-position=0,0",
    ]
    if headless:
        args.append("--headless=new")
    args.extend(extra_args)
    args.append("about:blank")

    creationflags = 0
    if sys.platform.startswith("win"):
        # 不要弹控制台窗口（否则客户会看到一个黑框弹出来，以为是病毒）
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    process = subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )

    deadline = time.time() + wait_ready
    while time.time() < deadline:
        if cdp_alive(port):
            return {
                "pid": process.pid,
                "port": port,
                "kind": kind,
                "reused": False,
                "profile": str(profile),
            }
        if process.poll() is not None:
            raise RuntimeError(
                f"浏览器起来了又立刻退出（码 {process.returncode}），profile={profile}。"
                "最常见的原因是**这个 profile 正被另一个实例占用** —— "
                "同一个 profile 不能同时开两个实例（Chrome 会把请求转给已有实例、然后自己退出）。"
                "先关掉之前开着的浏览器窗口再试；顺便确认上面这个路径是不是你预期的那个。"
            )
        time.sleep(0.5)

    raise RuntimeError(f"{wait_ready:.0f} 秒内 CDP 没就绪（端口 {port}）。")


def shutdown(port: int = DEFAULT_CDP_PORT) -> bool:
    """关掉**这个端口上那个由我们起的实例**（走 CDP 的 `Browser.close`，优雅退出）。

    **只关这个端口** —— 别的浏览器（尤其使用者在用的那个）一根手指都不碰。
    这也是它不用 `taskkill` / `kill` 的原因：按端口精确关，杀不到别人。

    关不掉就返回 `False`，**不抛异常** —— 它可能本来就没了，那不是错误。
    """
    version = cdp_alive(port)
    if not version:
        return False
    ws_url = version.get("webSocketDebuggerUrl")
    if not ws_url:
        return False
    try:
        session = cdp.CdpSession(ws_url, timeout=10.0)
        try:
            session.send("Browser.close", {})
        finally:
            try:
                session.close()
            except Exception:  # noqa: BLE001  已经断开是正常情况
                pass
        return True
    except Exception:  # noqa: BLE001  —— 连不上/已关闭都归为「没关成」
        return False


# ---------------------------------------------------------------- 登录态探测

def active_page_target(port: int = DEFAULT_CDP_PORT) -> dict | None:
    """拿当前那个**已经在的**标签页。**不新开、不导航。**

    优先挑地址落在淘系域名上的页 —— 那才是正在被操作的那一页；
    都没有就退回第一个非 devtools 的 page。
    """
    pages = [
        item for item in cdp.list_targets(port=port)
        if item.get("type") == "page"
        and not str(item.get("url") or "").startswith("devtools://")
    ]
    if not pages:
        return None
    hints = BUSINESS_HOST_HINTS + ("login.1688.com", "login.taobao.com")
    for page in pages:
        url = str(page.get("url") or "").lower()
        if any(hint in url for hint in hints):
            return page
    return pages[0]


def open_login_page(port: int = DEFAULT_CDP_PORT) -> dict:
    """把登录页弄到眼前。**已经在登录页就不动它。**

    「不动它」很重要：当前这一页很可能**就是客户正在扫的那一页** ——
    再开一个只会让屏幕上出现两个二维码，客户不知道该扫哪个。

    而「是不是登录页」要用 `looks_like_login_page()` 判，**不能拿 URL 和 `LOGIN_URL` 比**：
    实际落地常是 `login.taobao.com`（淘系统一登录），比相等永远不成立。
    """
    current = active_page_target(port)
    if current and looks_like_login_page(str(current.get("url") or "")):
        return current

    from app.services.collector.browser import find_or_open_tab

    return find_or_open_tab(port, LOGIN_URL)


def read_current_page_login(
    port: int = DEFAULT_CDP_PORT,
    *,
    read_cookies: bool = False,
) -> LoginProbe:
    """读**当前页**的登录态。**不导航、不新开标签页。**

    这是**轮询专用**的读法。为什么不能用 `probe_login(navigate=True)` 轮询，
    见 `wait_for_login` 的说明 —— 那个错误的代价是「客户的二维码扫到一半被换掉」。

    `read_cookies=False` 是默认：cookie **不参与判定**（真机实测过，见 `judge_login_state`），
    轮询又是个高频动作，没必要每轮都多跑一次 CDP 往返。
    """
    target = active_page_target(port)
    if not target:
        return LoginProbe(
            LoginState.UNKNOWN,
            "当前没有可读的标签页 —— 浏览器可能被关掉了",
        )
    ws_url = target.get("webSocketDebuggerUrl")
    if not ws_url:
        return LoginProbe(LoginState.UNKNOWN, "拿不到标签页的调试地址")

    session = cdp.CdpSession(ws_url, timeout=30.0)
    try:
        names: list[str] = []
        if read_cookies:
            try:
                names = _read_cookie_names(session)
            except Exception:  # noqa: BLE001  cookie 只是诊断信息，读不到不影响判定
                names = []
        page = _read_page_state(session)
        return conclude_from_page(page, names)
    finally:
        session.close()


def _read_cookie_names(session: "cdp.CdpSession") -> list[str]:
    """读 cookie **名**。

    必须走 CDP：1688 的关键 cookie（`cookie2` / `_tb_token_`）是 **HttpOnly**，
    页面里的 `document.cookie` 拿不到 —— 这是最容易想当然踩空的一处。
    """
    session.send("Network.enable", {})
    result = session.send("Network.getCookies", {"urls": list(COOKIE_PROBE_URLS)})
    return [str(item.get("name") or "") for item in (result.get("cookies") or [])]


def _read_page_state(session: "cdp.CdpSession") -> dict:
    """一次 `evaluate` 把判断登录态需要的页面信息全拿到。

    **刻意只看页面「是什么」，不看它「反常不反常」** —— 这两件事的判据不同，混用会互相误导
    （见 `probe_login` 的说明）。
    """
    import json as _json

    raw = session.evaluate(qr_probe_script())
    if isinstance(raw, str) and raw:
        try:
            return _json.loads(raw)
        except ValueError:
            pass
    return {}


BUSINESS_HOST_HINTS = ("1688.com", "taobao.com")
# 「业务域」—— 不是登录页、也不是拦截页的淘系域名。
# **判断顺序上它必须排在 login 之后**：`login.taobao.com` 同时含 `taobao.com`。


def looks_like_business_host(url: str) -> bool:
    """URL 是不是落在淘系业务域上（既不是登录页，也不是拦截页）。"""
    lowered = (url or "").lower()
    return any(hint in lowered for hint in BUSINESS_HOST_HINTS)


def conclude_from_page(page: dict, cookie_names: Iterable[str]) -> LoginProbe:
    """从「页面状态 + cookie」得出结论。

    **这是 `probe_login` 的全部判断逻辑，单独抽出来就是为了能测** ——
    「未登录被报成需要人处理」这个坑是真机才暴露的，
    但它不该只能靠真机再暴露一次（下次可能就没人跑那一步了）。
    """
    probe = judge_login_state(str(page.get("url") or ""), cookie_names)
    probe.page_note = str(page.get("hint") or "")[:200]

    # 页面上有**可见的**滑块 → 这一步必须人来拖。
    # 「可见」两个字是关键（见 qr_probe_script）：淘系把滑块容器预加载但隐藏着，
    # 只查存在性会 100% 误报 —— 每次都喊「有滑块」，人很快就学会无视这条提示。
    if page.get("sliderVisible") and probe.state is not LoginState.LOGGED_IN:
        probe.state = LoginState.NEEDS_HUMAN
        probe.reason = (
            "登录页上有**可见的**滑块 —— 这一步必须人来拖，截图那条路走不通"
            f"（原判据：{probe.reason}）"
        )
        probe.action_hint = "请在浏览器窗口里把滑块拖一下，完成验证后会自动继续"
    return probe


def probe_login(
    port: int = DEFAULT_CDP_PORT,
    *,
    wait: float = 6.0,
    navigate: bool = True,
) -> LoginProbe:
    """探测登录态（两级判据，见模块 docstring）。

    `navigate=False` 时只跑一级（读 cookie），用于**便宜的初筛** ——
    比如装完先探一下，没 cookie 就直接弹二维码，不用先导航一次白等几秒。

    ## ⚠️ 这里**不能**用 `guard_against_block`

    第一版用了它，结果真机验收当场打脸：**未登录落到登录页被报成「需要人处理」**。

    原因是两者的语义**正好相反**：
      * `guard_against_block` 是给**采集**用的 —— 那时本该是登录态，
        突然落到登录页 = 反常信号，要停下来交人；
      * 而**登录探测**里，落到登录页**就是答案本身**（未登录），不是异常。

    **同一个信号在两个语境下含义相反。** 拿采集的异常判据来判断登录状态，
    会让每一次「未登录」都变成「需要人处理」—— 客户看到的是错的话术，
    该扫码的时候被告知「需要人处理」。
    （项目里那条「比对项要与当前语义对齐」说的就是这个：永远在报警的证据等于没有证据。）
    """
    from app.services.collector.browser import find_or_open_tab

    target = find_or_open_tab(port, TARGET_URL if navigate else "about:blank")
    ws_url = target.get("webSocketDebuggerUrl")
    if not ws_url:
        return LoginProbe(LoginState.UNKNOWN, "拿不到标签页的调试地址")

    session = cdp.CdpSession(ws_url, timeout=40.0)
    try:
        try:
            names = _read_cookie_names(session)
        except Exception as error:  # noqa: BLE001
            return LoginProbe(
                LoginState.UNKNOWN,
                f"读 cookie 失败：{type(error).__name__}: {str(error)[:120]}",
            )

        if not navigate:
            # 初筛：只回答「要不要弹二维码」。**它的 LOGGED_IN 不是确认结果**，
            # 所以这里不直接把它当最终结论还回去 —— 那样调用方会以为已经验过了。
            # 这里**不再拼「要跑完整判据」那句话** —— `judge_cookies_only` 的 reason
            # 里已经说过了。说两遍的坏处不是啰嗦，是**把真正的结论淹在冗余里**，
            # 读的人会先看到重复的那句、以为这就是全部信息。
            quick = judge_cookies_only(names)
            if quick.state is LoginState.LOGGED_OUT:
                return quick
            return LoginProbe(
                LoginState.UNKNOWN,
                quick.reason,
                cookies_seen=quick.cookies_seen,
            )

        if wait:
            time.sleep(wait)

        page = _read_page_state(session)
        return conclude_from_page(page, names)
    finally:
        session.close()


# ---------------------------------------------------------------- 二维码

def capture_login_qr(port: int = DEFAULT_CDP_PORT, *, out: str | Path | None = None) -> dict:
    """把登录页截出来（给人扫），顺带报出**页面上到底是什么情况**。

    **只截图，不代扫。** 账号密码与滑块永不自动化 —— 这是项目铁律，本模块照旧遵守。

    返回：`{"png": bytes 或 None, "path": ..., "qr_looks_real": bool,
             "expired": bool, "slider_visible": bool, "note": str}`
    """
    import json as _json

    from app.services.collector.browser import find_or_open_tab

    from app.services.listing_browser.drivers import RiskControlDetected

    try:
        target = find_or_open_tab(port, LOGIN_URL)
    except RiskControlDetected:
        # ⚠️ **绝不吞**：风控异常必须原样穿透（项目铁律）——
        # 它刻意不继承通用浏览器错误，为的就是自动穿过一堆重试/兜底逻辑。
        # 用一个宽泛 except 把它一起接住，等于把那条设计拆掉，而且拆得很隐蔽。
        raise
    except Exception as error:  # noqa: BLE001  只兜「连不上浏览器」这一类
        return {
            "png": None,
            "note": (
                f"连不上浏览器（{type(error).__name__}）—— 它可能还没启动。"
                f"先跑一遍首次配置，或确认端口 {port} 上的实例还在。"
            ),
        }

    ws_url = target.get("webSocketDebuggerUrl")
    if not ws_url:
        return {"png": None, "note": "拿不到标签页的调试地址"}

    session = cdp.CdpSession(ws_url, timeout=40.0)
    try:
        time.sleep(5.0)
        raw = session.evaluate(qr_probe_script())
        info = _json.loads(raw) if isinstance(raw, str) and raw else {}
        png = session.screenshot()
    finally:
        session.close()

    path = None
    if out is not None:
        out_path = Path(out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(png)
        path = str(out_path)

    notes = []
    if info.get("expired"):
        notes.append("页面上写着二维码失效/过期 —— 需要点一下刷新再截")
    if info.get("slider_visible"):
        notes.append("页面上有**可见的**滑块 —— 这一步必须人来拖，截图这条路走不通")
    if info.get("qrLooksReal") is False and not info.get("expired"):
        notes.append("没看到尺寸像样的二维码 —— 可能还没渲染出来，等一下再截")

    return {
        "png": png,
        "path": path,
        "qr_looks_real": bool(info.get("qrLooksReal")),
        "expired": bool(info.get("expired")),
        "slider_visible": bool(info.get("sliderVisible")),
        "landed_url": info.get("url", ""),
        "note": "；".join(notes) or "二维码看着正常，可以扫",
    }


def wait_for_login(
    port: int = DEFAULT_CDP_PORT,
    *,
    timeout: float = 180.0,
    interval: float = 4.0,
    on_tick: Callable[[float, LoginProbe], None] | None = None,
) -> LoginProbe:
    """等人扫完码，轮询到登录成功为止。

    **超时不是失败** —— 返回的还是当前真实状态（多半是 `LOGGED_OUT`），
    让调用方决定「再等一轮」还是「把人叫回来」。硬编一个 `TimeoutError` 会让人去修没坏的东西。
    """
    deadline = time.time() + timeout
    started = time.time()
    last = LoginProbe(LoginState.UNKNOWN, "还没开始探")
    while time.time() < deadline:
        # ⚠️ **轮询必须用 `read_current_page_login`，不能用 `probe_login(navigate=True)`。**
        #
        # 后者每轮都会 `find_or_open_tab(TARGET_URL)`，而客户此刻正停在**登录页**上 ——
        # 那个页不在 TARGET_URL 上，于是每轮**新开一个标签页**（轮询 30 次＝30 个页），
        # 而且可能把**正在被扫的二维码**导航走。
        # 这个坑是从「客户实际会看到什么」推出来的，代码本身跑不出异常 —— 它只会让体验崩掉。
        last = read_current_page_login(port)
        if on_tick is not None:
            on_tick(time.time() - started, last)
        if last.state is LoginState.LOGGED_IN:
            return last
        if last.state is LoginState.NEEDS_HUMAN:
            return last
        time.sleep(interval)
    return LoginProbe(
        last.state if last.state is not LoginState.UNKNOWN else LoginState.LOGGED_OUT,
        f"{timeout:.0f} 秒内没等到登录（最后状态：{last.reason}）",
        cookies_seen=last.cookies_seen,
        landed_url=last.landed_url,
    )


def default_profile_dir(root: str | Path, tenant: str) -> Path:
    """每个客户一份 profile。

    **必须按租户隔离**：同一个 profile 不能同时开两个实例，
    而且混用会让 A 客户的登录态出现在 B 客户机器上 —— 那是最严重的一类事故。
    """
    if not tenant or not tenant.strip():
        raise ValueError("tenant 不能为空 —— 登录态必须按客户隔离，混用是事故")
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in tenant.strip())
    return Path(root) / "chrome-profiles" / safe


# ---------------------------------------------------------------- 通行证快照

def _iso(timestamp: float) -> str:
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(timestamp))
    except (OverflowError, OSError, ValueError):
        return ""


def summarize_cookies(cookies: Iterable[Any], *, at: str | None = None) -> dict:
    """CDP 拿到的 cookie 列表 → 快照。**纯函数，不碰网络，所以能测。**

    ★ **不存 cookie 的值，只存值的哈希。** 我们要它只是为了做 diff
    （哪几个变了、哪几个没了），而 cookie 是凭据 —— 落盘存明文没有收益、
    风险却是实打实的。
    """
    stamp = at or time.strftime("%Y-%m-%dT%H:%M:%S")
    entries: list[dict] = []
    for item in cookies or ():
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "")
        if not name:
            continue
        raw = item.get("value")
        expires = item.get("expires")
        if isinstance(expires, bool) or not isinstance(expires, (int, float)):
            expires = -1
        persistent = expires > 0
        entries.append({
            "name": name,
            "expires": expires,
            "expires_at": _iso(expires) if persistent else "",
            "session_level": not persistent,
            "value_sha": (
                hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:16]
                if isinstance(raw, str) and raw
                else ""
            ),
            "value_len": len(raw) if isinstance(raw, str) else 0,
            "http_only": bool(item.get("httpOnly")),
        })
    entries.sort(key=lambda entry: entry["name"])
    persistent = [entry for entry in entries if entry["expires_at"]]
    earliest = min(persistent, key=lambda entry: entry["expires"]) if persistent else None
    return {
        "captured_at": stamp,
        "count": len(entries),
        "names": [entry["name"] for entry in entries],
        "cookies": entries,
        "session_level": [entry["name"] for entry in entries if entry["session_level"]],
        "earliest_expiry_name": earliest["name"] if earliest else "",
        "earliest_expiry_at": earliest["expires_at"] if earliest else "",
        "note": (
            "★ 这不是「通行证有效期」。两层原因：① `expires` 只是**浏览器侧声称**的，"
            "平台可以在 cookie 没到期前就作废会话；② **通行到底是不是挂在 cookie 上，"
            "还没验证过**（也可能是 IP + 设备指纹层面的记忆）。"
            "它的用途是**基线**：等哪天真失效了再取一张 diff，就能定位是哪个 cookie 在承载。"
        ),
    }


def passport_snapshot(port: int = DEFAULT_CDP_PORT) -> dict:
    """读一遍 cookie 快照（**只读**：只做 `Network.getCookies`，不导航、不改状态）。

    为什么必须走 CDP：1688 的关键 cookie 是 **HttpOnly**，页面里的
    `document.cookie` 读不到 —— 这是最容易想当然踩空的一处。
    """
    target = active_page_target(port)
    if not target:
        snapshot = summarize_cookies([])
        snapshot["error"] = f"CDP 上没有页面（端口 {port}）—— 浏览器没起？"
        return snapshot
    ws_url = target.get("webSocketDebuggerUrl")
    if not ws_url:
        snapshot = summarize_cookies([])
        snapshot["error"] = "拿不到标签页的调试地址"
        return snapshot
    session = cdp.CdpSession(ws_url, timeout=30.0)
    try:
        session.send("Network.enable", {})
        result = session.send("Network.getCookies", {"urls": list(COOKIE_PROBE_URLS)})
        return summarize_cookies(result.get("cookies") or [])
    except Exception as exc:  # noqa: BLE001  诊断信息，读不到不该把整个探测弄挂
        snapshot = summarize_cookies([])
        snapshot["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        return snapshot
    finally:
        session.close()
