"""1688 开放平台（`open.1688.com`）客户端。

## 这是什么

与 `ai_shopkeeper.py`（`ainext.1688.com/1688claw/*`，用 AK 认证）**不是一回事**。
这是官方的另一条通道：`gw.open.1688.com`，用 **appKey + secretKey + access_token**。

## ★ 签名规则：**已用官方测试向量验证过，不是猜的**

来源：<https://open.1688.com/doc/signature.htm>（2026-09-18 实读）。

1. `urlPath` = 从协议名开始截到 `?` 为止，例如
   `param2/1/system/currentTime/1000000`；
2. 参数拼装：把每个参数的 **key 和 value 直接连起来**（`b=2` → `b2`），
   **按 key 升序排序**后依次相接（`b2`,`a1` → 排成 `a1`,`b2` → `a1b2`）；
3. 待签名串 `s` = `urlPath` + 上一步的拼接串；
4. `signature = upper(hex(hmac_sha1(s, secretKey)))`。

**官方给了两个测试向量，本模块都能逐字复现**（见 `tests/test_open_api.py`）：

| | 待签名串 | secret | 期望签名 |
|---|---|---|---|
| API 调用 | `param2/1/system/currentTime/1000000a1b2` | `test123` | `33E54F4F7B989E3E0E912D3FBD2F1A03CA7CCE88` |
| 授权请求 | `client_id10000redirect_urihttp://localhost:8888sitechinastatetest` | `abcd` | `CA538FE6B2180496B77EB46D0EBB5A2EA7A2418B` |

⚠️ **我们自己的调研文档 `docs/采集-数据来源调研-官方API与开源工具.md` 里写的是
「MD5，AppSecret 前后各拼一次」—— 那是错的**（旧 TOP/淘宝那套）。
网上大量第三方博客也抄了 MD5 的说法，**别照抄博客，以官方文档 + 测试向量为准**。

## ⚠️ 两个还没验证的地方（写在这里，免得被当成已确认）

1. **参数值需要 URL 编码时怎么办** —— 官方文档的例子里参数值都不含特殊字符。
   本模块**按原文照做：不编码**（`k` 和 `v` 直接拼）。真遇到需要编码的值时要实测，
   **别想当然**。
2. **`alibaba.product.get` 查不了竞品** —— 官方文档原文：
   「由商品ID获取商品详细信息，请注意：**只能查询自己所有的产品**。」
   所以它对"竞品采集"这个用途**没有价值**（哪怕它返回起订量/价格区间）。
   能查**任意商品**的候选是 `product.search.*` 那一族（词搜 / 商详 / 图搜），
   但它们挂在**跨境 / 分销解决方案**下，**是否需要订购、是否需要资质、是否收费，
   都没验证过**。**在拿到真实返回体之前不许下结论。**
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import httpx

GATEWAY = "https://gw.open.1688.com"
"""★ 网关域名。官方示例用的是 `gw.open.1688.com`。

（计划表与附录A 原来写 `gw.api.1688.com` —— **那个域名解析不了**：
`socket.gethostbyname` 直接 `gaierror`，而 `gw.open.1688.com` 正常解析且 HTTP 200。
**以 `gw.open.1688.com` 为准**，它也与官方调用示例一致。）
"""
API_VERSION = "param2"
"""请求协议格式。`param2` 是当前的形式（老 `param` 不带签名段）。"""

DEFAULT_TIMEOUT = 30.0

# 凭据从环境读（放在 `backend/.env`）。**三个都要**：
#   · appKey / secretKey —— 在 open.1688.com 创建应用时拿到；
#   · access_token —— 还要走一次 OAuth 由某个 1688 账号授权（商品类 API 必填）。
ENV_APP_KEY = "ALI_1688_APP_KEY"
ENV_APP_SECRET = "ALI_1688_APP_SECRET"
ENV_ACCESS_TOKEN = "ALI_1688_ACCESS_TOKEN"


class OpenApiError(RuntimeError):
    """开放平台调用失败（网络层之上、业务层之下的错）。"""


class MissingCredentials(OpenApiError):
    """凭据没配齐。

    ★ 单独一个类型，是因为它**不是故障**，而是"还没做前置步骤" ——
    报出来时要直接告诉人**去哪一步做什么**，而不是丢一个 KeyError。
    """


@dataclass(frozen=True)
class Credentials:
    app_key: str
    app_secret: str
    access_token: str = ""

    @property
    def ready(self) -> bool:
        return bool(self.app_key and self.app_secret)

    def missing(self) -> list[str]:
        gaps = []
        if not self.app_key:
            gaps.append(ENV_APP_KEY)
        if not self.app_secret:
            gaps.append(ENV_APP_SECRET)
        return gaps


# ---------------------------------------------------------------- 签名（纯函数）

def signature_payload(url_path: str, params: Mapping[str, Any]) -> str:
    """拼出**待签名串** `s`（第 1~3 步）。单独暴露出来，便于对着官方向量核对。

    `url_path` 要**不含前导斜杠**：从协议名（`param2`）开始。
    """
    return url_path + "".join(f"{k}{params[k]}" for k in sorted(params))


def sign(url_path: str, params: Mapping[str, Any], app_secret: str) -> str:
    """`upper(hex(hmac_sha1(待签名串, secretKey)))`。

    ★ **签名错了是这类接口最常见的失败**，而且它的报错通常只是一句
    「签名验证失败」，看不出是排序错了还是算法错了 —— 所以这里配了两个
    官方测试向量锁着（见 `tests/test_open_api.py`）。
    """
    if not app_secret:
        raise MissingCredentials(f"{ENV_APP_SECRET} 是空的 —— 没法签名")
    payload = signature_payload(url_path, params)
    digest = hmac.new(app_secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1)
    return digest.hexdigest().upper()


def url_path_for(namespace: str, api: str, app_key: str, *,
                 version: str = API_VERSION) -> str:
    """`param2/1/{namespace}/{api}/{appKey}`。

    注意 `1` 是 **API 版本位**（官方的 URL 结构是 `/api version/api namespace/api name`），
    不是接口自身的版本号 `-1` / `-2`（那个在文档站的 id 里，不进路径）。
    """
    version_segment = version.replace("param", "") or "2"
    return f"param2/{version_segment}/{namespace}/{api}/{app_key}"


def build_url(namespace: str, api: str, params: Mapping[str, Any], *,
              credentials: Credentials) -> str:
    """拼出带签名的完整请求 URL。**不编码参数值**（见模块头的未验证说明）。"""
    if not credentials.app_key:
        raise MissingCredentials(f"{ENV_APP_KEY} 是空的 —— 没法拼 URL")
    path = url_path_for(namespace, api, credentials.app_key)
    query = dict(params)
    if credentials.access_token:
        query["access_token"] = credentials.access_token
    query["_aop_timestamp"] = str(int(time.time() * 1000))
    signed = sign(path, query, credentials.app_secret)
    # ★ 查询串按 key 排序：签名用的就是排序后的拼装，查询串也照同样顺序排 ——
    #   这样同一个请求的 URL 是**确定**的（"同参数两次调用逐字一致"才验得了）。
    body = "&".join(f"{k}={query[k]}" for k in sorted(query))
    return f"{GATEWAY}/openapi/{path}?{body}&_aop_signature={signed}"


# ---------------------------------------------------------------- 调用

@dataclass
class CallResult:
    url: str
    status: int
    text: str
    model: Any = None
    error: str = ""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300 and not self.error


def call(namespace: str, api: str, params: Mapping[str, Any], *,
         credentials: Credentials | None = None,
         timeout: float = DEFAULT_TIMEOUT,
         transport: httpx.BaseTransport | None = None) -> CallResult:
    """POST 调用。**原样保留响应正文** —— 探通路阶段要的就是原文。"""
    creds = credentials or read_credentials()
    url = build_url(namespace, api, params, credentials=creds)
    try:
        # `transport` 只为测试注入（MockTransport）；生产走默认传输。
        with httpx.Client(timeout=timeout, transport=transport) as client:
            response = client.post(url)
    except httpx.HTTPError as error:
        raise OpenApiError(f"请求没发出去：{type(error).__name__}: {error}") from error

    result = CallResult(url=url, status=response.status_code, text=response.text)
    if response.headers.get("content-type", "").startswith("application/json"):
        try:
            result.model = json.loads(response.text)
        except ValueError:
            result.error = "返回体的 content-type 说是 JSON，但解析不了"
    return result


def read_credentials(env_file: str | Path | None = None) -> Credentials:
    """从环境（或 `.env`）读三个凭据。**读不到就返回空值，由调用方决定怎么办**。"""
    if env_file:
        path = Path(env_file)
        if not path.is_file():
            raise OpenApiError(f"找不到 {path}")
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return Credentials(
        app_key=os.environ.get(ENV_APP_KEY, "").strip(),
        app_secret=os.environ.get(ENV_APP_SECRET, "").strip(),
        access_token=os.environ.get(ENV_ACCESS_TOKEN, "").strip(),
    )


def setup_hint(creds: Credentials) -> str:
    """把"还缺什么、去哪做"讲清楚 —— 这是给人看的，不是给日志看的。"""
    gaps = creds.missing()
    if gaps:
        return (
            "还缺开放平台凭据：" + "、".join(gaps) + "\n"
            "  步骤：① 用你的阿里巴巴中国站账号登录 open.1688.com → 注册开发者；\n"
            "        ② 创建应用（自用型即可）→ 拿到 appKey / secretKey；\n"
            "        ③ 商品类接口还需要 access_token（要由某个 1688 账号授权一次）；\n"
            f"        ④ 把三者写进 backend/.env：{ENV_APP_KEY} / {ENV_APP_SECRET} / {ENV_ACCESS_TOKEN}\n"
            "  ⚠️ 门槛（个人实名够不够、要不要订购解决方案）**两边说法矛盾、都没实调验证过**，\n"
            "     所以第 ① 步本身就是要顺带验的事。"
        )
    if not creds.access_token:
        return (
            f"有 appKey/secretKey，但缺 {ENV_ACCESS_TOKEN} —— 商品类接口的系统级参数里\n"
            "  `access_token` 标着「必须」（官方文档实读）。要由某个 1688 账号授权一次才能拿到。"
        )
    return "凭据齐了。"
