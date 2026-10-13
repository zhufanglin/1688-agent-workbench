"""首次配置的网页接口 —— 把 `first_run()` 那串进度推到网页上，而不是打在黑框里。

## 它是什么

`onboarding.first_run()` 是个生成器，每走一步 yield 一个 `Progress`。
黑框版把它打成文字；这里把它变成 **SSE 事件流**喂给网页。

**流程逻辑一行都没改** —— 这正是当初把它写成生成器的原因。

## ⚠️ 两条必须守住的边界（两条都踩过，方向相反）

### ① 必须加进 `main.py` 的 `public_api_paths`（免会话检查）

理由是**顺序**：客户第一次打开这个页面时**还没登录**。
如果它需要登录才能看，客户就卡在「要先登录才能登录」的死循环里 —— 而且是**第一屏**就卡住。

（这和 `/studio/api/` 必须**并入**保护范围是同一个机制、相反的方向。
两处都会写错，所以两处都写在注释里。）

### ② 必须只许「本机直连」访问

这个接口能**启动浏览器、把页面导航到登录页** —— 放到公网上，等于给别人一个
「远程操控这台机器浏览器」的入口。

客户端形态下服务本来就只绑回环，不受影响；**但服务器形态是 nginx 反代到公网的**，
不拦就是敞口。

**判据不能只看「来源是 127.0.0.1」**：经 nginx 反代时来源**就是** 127.0.0.1，
只看来源等于没拦。所以要**同时没有 `X-Forwarded-For` / `X-Real-IP`**
—— 有这两个头，说明是被人从外面代理进来的。
"""
from __future__ import annotations

import asyncio
import json
import threading
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse

from app.services.collector import client_browser as cb
from app.services.collector import onboarding

# 页面与接口**分开两个 router**：
#   * 页面要在 `/start`（客户要输入的地址，越短越好）—— 它不在 `/api/` 下，**天然免会话检查**；
#   * 接口统一在 `/api/onboarding/` 下，方便一次性把它们列进豁免名单。
# 如果合成一个 router 再统一加前缀，页面就会变成 `/api/onboarding/start` ——
# 那既难念，又把它推进了需要豁免的名单里（多一处要记得维护）。
page_router = APIRouter()
api_router = APIRouter(prefix="/api/onboarding")

_LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}


def _require_loopback(request: Request) -> None:
    """只许本机直连。见模块 docstring 的边界 ②。"""
    forwarded = request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip")
    client_host = (request.client.host if request.client else "") or ""
    if forwarded or client_host not in _LOOPBACK:
        raise HTTPException(
            status_code=403,
            detail=(
                "这个接口只能在运行本程序的那台电脑上打开。"
                f"（来源 {client_host!r}，代理头 {forwarded!r}）"
            ),
        )


def _payload(progress: onboarding.Progress, *, debug: bool) -> dict:
    """一步进度 → 给网页的 JSON。

    `detail` **默认不发**：那是给排障看的（可能有 cookie / 端口这类词），
    客户界面上不该出现。加 `?debug=1` 才带上。
    """
    return {
        "step": progress.step.value,
        "message": progress.message,
        "actionHint": progress.action_hint,
        "percent": progress.percent,
        "waited": round(progress.waited, 1),
        "finished": progress.finished,
        "ok": progress.ok,
        "detail": progress.detail if debug else "",
    }


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


@page_router.get("/start", response_class=HTMLResponse, include_in_schema=False)
async def start_page(request: Request) -> HTMLResponse:
    """引导页。**它本身不受会话保护**（不放 `/api/` 前缀下）。"""
    _require_loopback(request)
    if not onboarding.START_PAGE.exists():   # 缺了就说清楚，别返回一个空白页让人猜
        raise HTTPException(status_code=500, detail=f"引导页文件缺失：{onboarding.START_PAGE}")
    return HTMLResponse(onboarding.START_PAGE.read_text(encoding="utf-8"))


@api_router.get("/first-run/stream")
async def first_run_stream(
    request: Request,
    tenant: str = "local",
    port: int = cb.DEFAULT_CDP_PORT,
    headless: bool = False,
    scan_timeout: float = 300.0,
    debug: bool = False,
) -> StreamingResponse:
    """把首次配置的进度一路推给网页（SSE）。

    **为什么用 SSE 不用 WebSocket**：这是单向推送，SSE 够用，
    少一个连接状态要管（项目里已有这个决定）。
    """
    _require_loopback(request)

    # 生成器是**同步且阻塞**的（sleep + CDP 调用），直接在 async 里迭代会**卡住整个事件循环**
    # —— 而 `--workers 1` 是 storage 那把锁决定的、改不了，所以一卡就是全站卡。
    # 丢到一个线程里跑，用队列把结果搬回事件循环。
    queue: "asyncio.Queue[tuple[str, object]]" = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def worker() -> None:
        try:
            for progress in onboarding.first_run(
                tenant=tenant, port=port, headless=headless, scan_timeout=scan_timeout
            ):
                loop.call_soon_threadsafe(queue.put_nowait, ("progress", progress))
        except Exception as error:  # noqa: BLE001  任何意外都要让网页知道，不能静默卡住
            loop.call_soon_threadsafe(
                queue.put_nowait, ("error", f"{type(error).__name__}: {str(error)[:200]}")
            )
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, ("end", None))

    threading.Thread(target=worker, name="onboarding-first-run", daemon=True).start()

    async def event_stream():
        while True:
            if await request.is_disconnected():
                # 人把页面关了 —— 线程是 daemon，会自己结束，不用管
                return
            try:
                kind, payload = await asyncio.wait_for(queue.get(), timeout=15.0)
            except asyncio.TimeoutError:
                # 心跳：让中间的代理别把这条长连接掐掉
                yield ": keep-alive\n\n"
                continue

            if kind == "progress":
                yield _sse(_payload(payload, debug=debug))  # type: ignore[arg-type]
            elif kind == "error":
                yield _sse({"step": "blocked", "message": "程序内部出错了，先停在这里。",
                            "actionHint": "请联系你的服务方", "percent": 100,
                            "finished": True, "ok": False, "detail": str(payload)})
            else:
                yield _sse({"step": "__end__"})
                return

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # nginx 默认会缓冲响应体 —— 那会让 SSE 变成"攒一批再发"，
            # 网页上就是"进度半天不动、然后一次跳好几步"。显式关掉。
            "X-Accel-Buffering": "no",
        },
    )


@api_router.get("/qr", include_in_schema=False)
async def login_qr(request: Request, port: int = cb.DEFAULT_CDP_PORT) -> Response:
    """把登录页上的二维码截出来，直接画在网页上。

    客户端形态下浏览器是**有头的**，客户本可以直接看那个窗口。
    但那样屏幕上会有**两个窗口**（引导页 + 浏览器），客户不知道该看哪个 ——
    所以把二维码拿过来画在自己页面上，另一个窗口最小化到后台。
    """
    _require_loopback(request)
    result = await asyncio.to_thread(cb.capture_login_qr, port)
    png = result.get("png")
    if not png:
        raise HTTPException(status_code=503, detail=f"暂时取不到二维码：{result.get('note')}")
    return Response(
        content=png,
        media_type="image/png",
        # 二维码会过期，**绝不能被缓存** —— 缓存住的话客户会扫到一张已经失效的图，
        # 而且怎么刷新都是同一张（这个仓库栽过：静态壳子被缓存，怎么改都看不到新的）。
        headers={"Cache-Control": "no-store, max-age=0"},
    )
