"""专用浏览器的**一键启动与状态** —— 给「连不上浏览器」一个能自救的入口。

## 为什么要有这个接口

页面路的补录、平台查类目、上架执行器，全都依赖**本机那个专用 Chrome**
（独立 profile、调试端口 19223，见 `client_browser.DEFAULT_CDP_PORT`）。
它没起的时候，各处只会报「连不上」—— 人看得懂问题，却不知道怎么救，
只能去翻启动脚本。这个接口把「救」变成一次点击：

* `GET  /api/browser/status` —— 轻量：端口上有没有一个活着的可调试浏览器；
* `POST /api/browser/launch` —— 幂等启动：活着直接复用，没起就拉起来，
  并顺手探一次登录态，让人知道**下一步该干嘛**（扫码 / 过滑块 / 直接补录）。

## 三条边界（两条都写在 onboarding 那边、这里同样适用）

* **留在会话墙后** —— 不进 `PUBLIC_API_PATHS`，未登录调不到；
* **只许本机直连**（`_require_loopback`）—— 它能启动浏览器；服务器形态下
  被 nginx 反代进来的外部请求一律 403。**判据不能只看来源是不是 127.0.0.1**：
  经反代时来源就是 127.0.0.1，还必须同时没有 `X-Forwarded-For` / `X-Real-IP`；
* **幂等** —— `launch()` 端口活着就直接复用。重复起会让两个实例抢同一个
  profile、互相弄坏登录态（见 `client_browser.launch` 的说明）。

它**刻意不碰 9222**：那是「本机那个跑着的 Chrome」的惯用口，撞上等于
拿别人正在用的浏览器去干活（见 `client_browser.DEFAULT_CDP_PORT` 的注释）。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.api.onboarding import _require_loopback
from app.services.collector import client_browser as cb

router = APIRouter()


def _note_for(probe: cb.LoginProbe | None, port: int) -> str:
    """给界面直接显示的一句话。**必须回答「下一步干嘛」**，不停在「起来了」。"""
    if probe is None:
        return (
            f"浏览器已在端口 {port} 就绪，但登录态没判出来 —— "
            "打开那个窗口看一眼再补录。"
        )
    if probe.state is cb.LoginState.LOGGED_IN:
        return "浏览器已就绪，登录态正常 —— 可以直接补录。"
    if probe.state is cb.LoginState.LOGGED_OUT:
        return (
            "浏览器已就绪，但还没登录 —— "
            "用手机上的 1688 或淘宝 App 扫那个窗口里的二维码。"
        )
    if probe.state is cb.LoginState.NEEDS_HUMAN:
        return (
            "浏览器已就绪，但页面停在要人工处理的地方（滑块或拦截页）—— "
            "在那个窗口里自己过一次，程序永远不代过。"
        )
    return (
        f"浏览器已就绪（端口 {port}），页面还没稳定 —— "
        "稍等几秒再试补录。"
    )


@router.get("/status")
def browser_status(port: int = cb.DEFAULT_CDP_PORT) -> dict:
    """轻量探测：端口上有没有一个**活着的、可调试的**浏览器。"""
    version = cb.cdp_alive(port)
    return {
        "browser_available": version is not None,
        "port": port,
        "version": (version or {}).get("Browser", ""),
    }


@router.post("/launch")
def launch_browser(
    request: Request,
    tenant: str = "local",
    port: int = cb.DEFAULT_CDP_PORT,
) -> dict:
    """幂等地把专用浏览器拉起来，并探一次登录态。

    返回体里 **`note` 是给界面直接显示的**，回答「下一步干嘛」；
    `login` 是结构化的判据结论（state / reason / action_hint），
    界面想自己组织文案时用它，别去猜 note 的关键词。
    """
    _require_loopback(request)

    # tenant 为空在 `default_profile_dir` 里是 ValueError —— 到那里才炸就是 500，
    # 而它明明是调用方的参数问题。在这里拦成 422，和「机器上没有浏览器」分得开。
    tenant = (tenant or "").strip()
    if not tenant:
        raise HTTPException(status_code=422, detail={
            "code": "bad_tenant",
            "message": "tenant 不能为空 —— 登录态必须按客户隔离，混用是事故。",
        })

    # **幂等的第一道闸在本层**：端口活着就根本不碰 launch —— 双保险
    # （launch() 自己也会复用，但在本层拦掉，让「绝不起第二个实例」是外部可验证的）。
    alive = cb.cdp_alive(port)
    if alive:
        result = {
            "pid": None,
            "port": port,
            "kind": alive.get("Browser") or "unknown",
            "reused": True,
            "profile": str(cb.default_profile_dir(cb.DEFAULT_PROFILE_ROOT, tenant)),
        }
    else:
        found = cb.find_browser_executable()
        if not found:
            raise HTTPException(status_code=409, detail={
                "code": "no_browser",
                "message": "这台电脑上找不到 Chrome / Edge，补录浏览器起不来。",
                "details": {"hint": "装一个 Chrome 后重试；Edge 也能兜底，但风控表现未验证。"},
            })
        try:
            result = cb.launch(
                cb.default_profile_dir(cb.DEFAULT_PROFILE_ROOT, tenant), port=port,
            )
        except Exception as error:  # noqa: BLE001  起不来要给人看得懂的原因，不能静默
            raise HTTPException(status_code=500, detail={
                "code": "launch_failed",
                "message": f"浏览器启动失败：{type(error).__name__}: {str(error)[:200]}",
            }) from error

    # 登录态探测**允许失败**：探不出来不影响「浏览器已就绪」这个事实，
    # note 会如实说"没判出来"。这里任何异常都不能把一次成功的启动变成报错。
    probe: cb.LoginProbe | None = None
    try:
        probe = cb.probe_login(port=port, wait=8.0, navigate=True)
    except Exception:  # noqa: BLE001
        probe = None

    return {
        "browser_available": True,
        "reused": result["reused"],
        "port": result["port"],
        "kind": result["kind"],
        "pid": result["pid"],
        "profile": result["profile"],
        "login": (
            None if probe is None else {
                "state": probe.state.value,
                "reason": probe.reason,
                "action_hint": probe.action_hint,
            }
        ),
        "note": _note_for(probe, result["port"]),
    }
