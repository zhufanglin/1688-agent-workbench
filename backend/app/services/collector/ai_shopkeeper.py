"""1688 官方「AI 店长 / Claw」通道客户端。

## 这是什么

1688 除了 `open.1688.com`（开放平台，走 `gw.api.1688.com` 网关）之外，
**还有一条官方通道**：`ainext.1688.com`，路径前缀 `/1688claw/*`，
认证用「AK」（从 `clawhub.1688.com` 登录后点钥匙图标取得）。

⚠️ **开放平台那条的门槛「未实调验证」** —— 两处说法互相矛盾，**别当结论用**：
  · 本注释原先写「要企业主体 + 开发者入驻」；
  · `docs/同行采集与策略闭环-计划表.md` 的 R5 已**纠正**为「阿里巴巴中国站账号 +
    个人实名支付宝即可，个人开发者也调得到商品搜索/详情」。
**两边都是推断，都没真的调过一次**（截至 2026-09-18，代码里从未调用 `gw.api.1688.com`）。
要接之前，先按纪律拿到**真实返回体**再下结论 —— 而它的商品详情**很可能**带
起订量 / 价格区间这类 B2B 核心字段，那正是 claw 通道给不了、1.5 一直缺的几栏。

本模块是**按协议自己实现**的调用层 ——
参考了官方 Skill 仓库（`next-1688/1688-shopkeeper`）**公开的接口协议**，
但**没有复制它的代码**（那个仓库没有 LICENSE，默认保留所有权利）。

## 为什么值得单独做一个模块

1. 它**不经过被 `cloud_ip_bl` 拦的买家前台**，也不要求企业主体 —— 这是它最大的价值。
2. 返回的字段里有 **30 天销量 / 好评率 / 复购率 / 铺货数 / 揽收率 / 类目 / 上架时间**，
   正好是「前排画像」要的东西。
3. **AK 会过期**（官方 FAQ 明说要在 APP / 网页里重新取），所以错误处理里
   `401` 必须是「**要人重新取 AK**」而不是「重试」—— 见 `AuthError` 的说明。

## 签名协议（照官方文档实现，两个易错点写在 `build_string_to_sign` 里）

请求头是一组自定义 `x-csk-*` + 一个 HMAC-SHA256 签名。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Mapping

import httpx

BASE_URL = "https://ainext.1688.com"
"""官方网关。**实测存在**：不带签名 POST 返回 `msgCode:401`，域名解析到阿里内部网关。"""

SKILL_VERSION = "1.0.1"
"""`x-csk-version` 头的值。**这个值要跟官方当前版本一致** —— 它参与签名。

取不到的后果是 401，而 401 在本模块里会被判成「AK 失效」→ 会把排查方向带偏。
所以它单独拎出来做常量并注明来源（官方 Skill 仓库 v1.0.1）。
"""

DEFAULT_TIMEOUT = 30.0


# --------------------------------------------------------------------------- 异常


class AiShopkeeperError(RuntimeError):
    """本通道的错误基类。

    **刻意不复用 `RiskControlDetected`** —— 那一个的语义是「撞上平台风控，立即停并交人」，
    而这条通道是**官方 API**，不存在"浏览风控"那回事。
    把两者混成一个类型，会让上层分不清"要不要交人"。
    """


class AuthError(AiShopkeeperError):
    """AK 无效或已过期。

    ⚠️ **不要重试。** AK 过期是**确定性的**，重试一百次也是同一个结果，
    只会浪费配额并掩盖真相。上层应该把它翻成「请重新取一次 AK」的提示 ——
    这件事**只有人能办**（要去 `clawhub.1688.com` 登录）。
    """


class RateLimitError(AiShopkeeperError):
    """被限流。**这个是可重试的**（跟 `AuthError` 正好相反）。"""


class ParamError(AiShopkeeperError):
    """参数不合法。重试无意义，是调用方写错了。"""


class ServiceError(AiShopkeeperError):
    """服务端异常或返回结构异常。"""


# --------------------------------------------------------------------------- AK


def read_ak_from_env(env_file: str | Path | None = None) -> str | None:
    """读 AK：先看环境变量，再看 `.env` 文件。**读不到返回 `None`。**

    ★ **放在这里，不放各调用方** —— 探针、采集编排、以后的接口都要读它；
    每个脚本自己写一份，早晚会出现"N 份实现、其中一份少读了环境变量"这种事。
    （这正是本项目栽过的那个模式：把职责寄存在别人的实现里。）

    **绝不回显值** —— 调用方要报告就读 `len()`，别打印内容。
    """
    import os
    from pathlib import Path as _Path

    from_env = os.environ.get("ALI_1688_AK", "").strip()
    if from_env:
        return from_env

    path = _Path(env_file) if env_file else _Path(__file__).resolve().parents[3] / ".env"
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("ALI_1688_AK="):
            value = line.split("=", 1)[1].strip()
            return value or None
    return None


def extract_ak_keys(raw: str) -> tuple[str | None, str | None]:
    """把一串 AK 解析成 `(key_id, key_secret)`。

    **格式（照官方实现）**：`secret` 在前 32 个字符，`key_id` 是剩下的部分。
    整串也可能是 **base64url 编码**过的，先尝试解码。

    返回值刻意**不写进日志、不拼进错误信息** —— AK 泄露的后果是别人能拿你的身份调接口。
    """
    if not raw:
        return None, None

    text = raw.strip()
    try:
        decoded = base64.urlsafe_b64decode(text).decode("utf-8")
        if decoded:
            text = decoded
    except Exception:  # noqa: BLE001  不是 base64 很正常，按长度切分即可
        pass

    if len(text) < 32:
        return None, None

    secret = text[:32]
    key_id = text[32:]
    if not key_id:
        return None, None
    return key_id, secret


# --------------------------------------------------------------------------- 签名


def content_md5(body: str) -> str:
    """body 的 MD5，**base64 编码**（不是十六进制 —— 这是第一个易错点）。"""
    if not body:
        return ""
    return base64.b64encode(hashlib.md5(body.encode("utf-8")).digest()).decode("utf-8")


def canonicalize_headers(headers: Mapping[str, str]) -> str:
    """把 `x-csk-*` 头拼成待签名的一串。

    **易错点**：① key 要**全小写**；② 按 key 的 ASCII 升序；③ **每一行（含最后一行）都要以 `\\n` 结尾**。
    漏掉最后那个换行，签名就对不上 —— 而错误表现只是一个 401，很容易被误判成 AK 有问题。
    """
    out = []
    for key in sorted(headers.keys()):
        out.append(f"{key.lower()}:{str(headers[key]).strip()}\n")
    return "".join(out)


def canonicalize_resource(uri: str) -> str:
    """规范化资源路径。

    本模块用的都是**无 query** 的路径（如 `/1688claw/skill/searchoffer`），
    所以这里就是原样返回。**带 query 时的排序规则没有实现** ——
    与其写一个没验证过的分支，不如让它在真需要时显式暴露出来（`ValueError`）。
    """
    if "?" in uri:
        raise ValueError(
            "本实现只支持无 query 的路径。要支持带参数的路径，"
            "需要先照官方规则实现「参数名 ASCII 升序 + 百分号编码」，并补一条测试。"
        )
    return uri


def build_string_to_sign(
    *,
    method: str,
    uri: str,
    content_type: str,
    timestamp: str,
    canonical_headers: str,
    content_md5_value: str,
) -> str:
    """拼待签名串。**顺序不能错，每一项都不能少**：

    ```
    METHOD\\n
    content_md5\\n          ← base64(MD5(body))
    content_type\\n
    timestamp\\n
    canonical_headers      ← 本身已带结尾换行
    canonical_resource
    ```
    """
    return (
        method.upper() + "\n"
        + content_md5_value + "\n"
        + content_type + "\n"
        + timestamp + "\n"
        + canonical_headers
        + canonicalize_resource(uri)
    )


def sign(secret: str, string_to_sign: str) -> str:
    """HMAC-SHA256 再 base64。"""
    digest = hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


@dataclass
class SignedRequest:
    """一次签名后的请求。把 headers 和 body 分开装，方便测试与排障。"""

    url: str
    headers: dict[str, str]
    body: str
    string_to_sign: str = ""
    """**排障用**。它里面**不含** AK secret（secret 只作为 HMAC 的密钥，不进明文），
    所以打印它是安全的 —— 但 `x-csk-ak` 在 headers 里，那个要遮。"""


def build_signed_request(
    path: str,
    body: Mapping[str, Any] | None = None,
    *,
    ak: str,
    timestamp: str | None = None,
    nonce: str | None = None,
    content_type: str = "application/json",
    base_url: str = BASE_URL,
) -> SignedRequest:
    """构造一个已签名的请求。

    `timestamp` / `nonce` **可注入** —— 签名是纯计算，注入之后就能在单测里
    断言"同样的输入必须得到同样的签名"，而不用真的发请求。
    （不可注入的话，这类代码就只能靠"跑一次看看通不通"来验，那是碰运气。）
    """
    key_id, secret = extract_ak_keys(ak)
    if not key_id or not secret:
        raise ParamError("AK 格式不对：按官方规则解析不出 key_id / secret（可能是复制时漏了字符）")

    # ⚠️ **body 的序列化方式必须跟官方一致**（默认参数：中文转义 + 逗号冒号后带空格）。
    #
    # 为什么这件事会要命：`content-md5` 是**对 body 算的**，而签名又基于这个 md5。
    # 如果服务端是「解析 body → 用它自己的规则重新序列化 → 再算 md5」，
    # 那客户端发什么格式都行不通 —— 只要序列化规则不一致，签名就永远对不上，
    # 而报错只是 `401 Invalid or expired token`，**看起来完全像"AK 过期"**。
    # 我第一版用的就是紧凑格式（separators=(",",":")），结果 401；改成官方格式后见分晓。
    body_str = json.dumps(dict(body or {}))
    ts = timestamp if timestamp is not None else str(int(time.time()))
    nc = nonce if nonce is not None else uuid.uuid4().hex[:8]
    md5_value = content_md5(body_str)

    csk_headers = {
        "x-csk-ak": key_id,
        "x-csk-time": ts,
        "x-csk-nonce": nc,
        "x-csk-content-md5": md5_value,
        "x-csk-version": SKILL_VERSION,
    }
    canonical_headers = canonicalize_headers(csk_headers)
    sts = build_string_to_sign(
        method="POST",
        uri=path,
        content_type=content_type,
        timestamp=ts,
        canonical_headers=canonical_headers,
        content_md5_value=md5_value,
    )

    headers = {
        "Content-Type": content_type,
        "x-csk-sign": sign(secret, sts),
        **csk_headers,
    }
    return SignedRequest(url=base_url + path, headers=headers, body=body_str, string_to_sign=sts)


def redact(headers: Mapping[str, str]) -> dict[str, str]:
    """把请求头里**能当凭证用的字段**遮掉，用于日志/排障输出。

    只遮 `x-csk-ak` 与 `x-csk-sign`：前者是身份标识，后者虽然是一次性的，
    但它跟当前 body/timestamp 绑定，泄漏了在时间窗内仍然可用。
    """
    out = {}
    for k, v in headers.items():
        if k.lower() in ("x-csk-ak", "x-csk-sign"):
            out[k] = (str(v)[:4] + "…" + str(v)[-4:]) if len(str(v)) > 10 else "***"
        else:
            out[k] = v
    return out


# --------------------------------------------------------------------------- 调用


@dataclass
class CallResult:
    """一次调用的结果。刻意把「HTTP 层」与「业务层」分开记，排障时能分清是谁的问题。"""

    ok: bool
    model: dict = field(default_factory=dict)
    http_status: int = 0
    msg_code: str = ""
    msg_info: str = ""
    raw_text: str = ""
    """原始响应体（**证据**）。落盘时用它，不要用解析后的结构 —— 解析会丢信息。"""


def call(
    path: str,
    body: Mapping[str, Any] | None = None,
    *,
    ak: str,
    timeout: float = DEFAULT_TIMEOUT,
    base_url: str = BASE_URL,
    transport: httpx.BaseTransport | None = None,
) -> CallResult:
    """发一次请求。

    **错误映射照官方实现**（`success=false` 时从 `msgCode` 里认 400/401/429/500），
    因为那是服务端真实的返回形状，不是我猜的。

    `transport` 可注入 —— 单测里换成 `httpx.MockTransport` 就能把
    "401 必须抛 AuthError 而不是 ServiceError" 这类**分支**测掉，
    不用真的打网络、也不用真的把 AK 弄失效。
    """
    req = build_signed_request(path, body, ak=ak, base_url=base_url)

    with httpx.Client(timeout=timeout, transport=transport) as client:
        resp = client.post(req.url, headers=req.headers, content=req.body.encode("utf-8"))

    text = resp.text
    try:
        payload = json.loads(text)
    except ValueError:
        raise ServiceError(
            f"返回的不是 JSON（HTTP {resp.status_code}，前 200 字：{text[:200]}）"
        ) from None

    status = resp.status_code
    if status == 401:
        raise AuthError("AK 无效或已过期 —— 需要重新取一次（这一步只有人能办）")

    if payload.get("success") is False:
        code = str(payload.get("msgCode") or "")
        info = str(payload.get("msgInfo") or "")
        if "401" in code:
            raise AuthError(f"AK 无效或已过期（{info}）—— 需要重新取一次")
        if "429" in code:
            raise RateLimitError(f"被限流（{info}）—— 这个可以退避重试")
        if "400" in code:
            raise ParamError(f"参数不合法（{info}）")
        raise ServiceError(f"官方服务返回失败：{code} {info}".strip())

    model = payload.get("model")
    if not isinstance(model, dict):
        raise ServiceError(f"返回结构异常：model 不是对象（{text[:200]}）")

    return CallResult(
        ok=True,
        model=model,
        http_status=status,
        msg_code=str(payload.get("msgCode") or ""),
        msg_info=str(payload.get("msgInfo") or ""),
        raw_text=text,
    )


# --------------------------------------------------------------------------- 业务封装


def search_offers(
    query: str,
    *,
    ak: str,
    channel: str = "",
    timeout: float = DEFAULT_TIMEOUT,
    transport: httpx.BaseTransport | None = None,
) -> CallResult:
    """按关键词搜商品。

    `query` 支持**自然语言**（官方文档示例：「帮我找 1688 上支持一件代发包邮的露营椅，100 元以内」）。

    `channel` 是"准备铺到哪个下游平台"（`douyin` / `taobao` / `pinduoduo` / `xiaohongshu`）。
    **我们研究竞品时留空** —— 传了会让平台按那个渠道的偏好筛选，引入我们不需要的偏差。
    """
    if not query or not query.strip():
        raise ParamError("query 不能为空")
    return call(
        "/1688claw/skill/searchoffer",
        {"query": query.strip(), "channel": channel},
        ak=ak,
        timeout=timeout,
        transport=transport,
    )


def workflow(
    code: str,
    biz_params: Mapping[str, Any] | None = None,
    *,
    ak: str,
    timeout: float = DEFAULT_TIMEOUT,
    transport: httpx.BaseTransport | None = None,
) -> CallResult:
    """通用工作流端点。已知的 `code`：

    * `offer_detail` —— 商品详情（`bizParams={"item_id": [...]}`）
    * `offer_hot` —— **趋势洞察**（`bizParams={"query": "..."}`）
    * `offer_opportunity` —— 商机热榜
    * `shop_daily` —— 店铺经营日报
    """
    if not code:
        raise ParamError("code 不能为空")
    return call(
        "/1688claw/skill/workflow",
        {"code": code, "bizParams": dict(biz_params or {})},
        ak=ak,
        timeout=timeout,
        transport=transport,
    )


# --------------------------------------------------------------------------- 响应解析


@dataclass
class OfferCard:
    """搜索返回里的一个商品。

    **`position` 必须保留**（从 1 开始）—— 它是后面所有「前排 vs 后排」统计的关键变量。
    哪怕别的字段全缺，位置也要在。这是项目里早就定下的口径。
    """

    position: int
    item_id: str
    title: str = ""
    price: str = ""
    image: str = ""
    url: str = ""
    stats: dict = field(default_factory=dict)

    @property
    def category(self) -> str:
        return str(self.stats.get("categoryListName") or "")


# ---------------------------------------------------------------- 数值解析
#
# 下面这两个函数，都是被**真实返回体**打出来才写的 —— 光看文档推不出来。

@dataclass(frozen=True)
class CountValue:
    """一个「约数」的解析结果。

    平台给的销量/订单量**不是精确数字**，有四种形态（全部来自实读）：

        '900+'      → 至少 900
        '3.8万+'    → 至少 38000
        '<10'       → 不到 10
        '-' / None  → 不知道

    ★★ **绝不能把它当精确值用。** 把 `'900+'` 当成"正好 900"去算销量分布，
    结论会整体偏低，而且**看起来完全正常** —— 没有任何东西会报错。
    所以这里返回带 `bound` 的结构，并且 `raw` 永远留着：
    **报告里显示原值，不显示解析值。**

    `bound` 的取值：`exact`（就是它）／`at_least`（下界）／`at_most`（上界）／`unknown`。
    """

    raw: str
    value: float | None
    bound: str

    @property
    def usable_in_average(self) -> bool:
        """能不能参与求平均。**只有 `exact` 能。**"""
        return self.bound == "exact" and self.value is not None


_COUNT_UNITS = {"万": 10_000.0, "亿": 100_000_000.0}


def parse_count(raw: Any) -> CountValue:
    """把平台那种「约数」文本解析成 `CountValue`。

    支持的形态（都以真实读数为准）：
        '200+' / '3.8万+' / '30万+'   → at_least
        '<10'                         → at_most
        '900'                         → exact
        '-' / None / '' / 无法识别     → unknown（**不猜、不填 0**）
    """
    if raw is None:
        return CountValue("", None, "unknown")

    text = str(raw).strip()
    if not text or text in {"-", "--", "null", "None"}:
        return CountValue(text, None, "unknown")

    unit = 1.0
    for sign, scale in _COUNT_UNITS.items():
        if sign in text:
            unit = scale
            text = text.replace(sign, "")
            break

    # 判定边界类型（先判「不到」再判「至少」：'<10' 里没有 '+'，顺序其实无所谓，
    # 但写清楚是为了以后加形态时不容易搞混）
    if text.startswith("<") or text.startswith("＜"):
        bound = "at_most"
        text = text.lstrip("<＜")
    elif text.endswith("+") or text.endswith("＋"):
        bound = "at_least"
        text = text.rstrip("+＋")
    else:
        bound = "exact"

    try:
        value = float(text) * unit
    except ValueError:
        # 认不出来就如实说不知道 —— **不许退化成 0**
        return CountValue(str(raw), None, "unknown")

    return CountValue(str(raw), value, bound)


# ★★ 「率」的量纲**同名字段都不一样** —— 这是实读出来的，不是猜的：
#     goodRates         = 100.0      ← float，**0-100 的百分数**
#     repurchaseRate    = '0.346…'   ← **字符串**，0-1 的小数
#     collectionRate24h = '1.0'      ← 字符串，0-1 的小数
# 同样是「率」，一个用百分数、一个用小数，**类型还不一样**。
# 所以量纲要**按字段显式声明**，不能靠"看值大不大"去猜 ——
# 猜的写法在 100% 和 1.0 之间必然出错，而且错得很像对的。
# 声明成「这个字段的值要除以几才是 0-1 小数」。
RATE_DIVISORS: dict[str, float] = {
    "goodRates": 100.0,           # 百分数
    "repurchaseRate": 1.0,        # 已经是小数
    "collectionRate24h": 1.0,     # 已经是小数
}


def read_ratio(stats: Mapping[str, Any], field: str) -> float | None:
    """把某个「率」读成 **0-1 的小数**；读不到返回 `None`（不猜、不填 0）。

    量纲来自 `RATE_DIVISORS`（显式声明），不要改成"看值大不大"——
    见上面那段说明。
    """
    if field not in RATE_DIVISORS:
        raise KeyError(f"{field} 没有声明量纲 —— 先读真实返回体确认，别猜")

    raw = stats.get(field)
    if raw is None:
        return None
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return value / RATE_DIVISORS[field]


def parse_search_result(model: Mapping[str, Any]) -> list[OfferCard]:
    """把 `searchoffer` 的返回解析成卡片列表。

    **宽容解析**：字段缺失一律留空，**绝不用 0 顶替** ——
    填 0 会让下游的"价格带""销量分布"里混进一批假零点，而那些零点看起来完全正常。
    """
    data = model.get("data")
    if not isinstance(data, Mapping):
        return []

    cards: list[OfferCard] = []
    for index, (item_id, item) in enumerate(data.items(), start=1):
        if not isinstance(item, Mapping):
            continue
        stats = item.get("stats")
        price = item.get("price")
        cards.append(
            OfferCard(
                position=index,
                item_id=str(item_id),
                title=str(item.get("title") or ""),
                price="" if price is None else str(price),
                image=str(item.get("image") or ""),
                url=f"https://detail.1688.com/offer/{item_id}.html",
                stats=dict(stats) if isinstance(stats, Mapping) else {},
            )
        )
    return cards
