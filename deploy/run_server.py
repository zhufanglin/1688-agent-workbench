"""服务端启动器：给 systemd 用的那个入口。

和二合一的 `backend/run_workbench.py` 有什么不同、为什么要另写一个：

  * **`session_required` 保持 True**。`run_workbench.py`（本机单机试用那个）
    **现在也是 True**，但它把 `login_username/password` 写死成 `admin`/`admin123`
    且只绑 `127.0.0.1` —— 那套凭据不该被当成"服务器也能用的口令"。
    服务器这边走 `.env`，`login_username` 为空 → 登录时验的是
    `INTERNAL_ACCESS_TOKEN`（随机长口令）。**两边都有门，但门不一样。**
  * **绑定地址可配**。默认 `127.0.0.1`，前面挂 nginx 反代 + HTTPS。
    只有当你知道自己在干什么（比如临时直连排查）才绑 `0.0.0.0`。
  * **单进程**。storage 里那把锁（Windows msvcrt / Linux fcntl）决定了
    同一份 storage_dir 只能跑一个进程 —— 所以这里不用 `--workers`，
    uvicorn 就在本进程里跑。
  * 启动前把该缺的东西一次性说清楚（前端产物、两个密钥、工作目录），
    而不是等 uvicorn 起来之后在某个请求上报 500。

用法（通常由 systemd 调用，不用手敲）：
    cd /opt/1688-agent/backend
    /opt/1688-agent/backend/.venv/bin/python ../deploy/run_server.py

自检（不启服务，只看配置对不对）：
    ... ../deploy/run_server.py --check
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
PLACEHOLDER_MARKERS = ("CHANGE_ME", "change_me", "your_", "xxxx")


def fail(message: str) -> int:
    print(f"[启动失败] {message}", file=sys.stderr)
    return 2


def check() -> int:
    """把"起来之后才会炸"的问题提前到现在说清楚。"""
    from app.config import Settings

    problems: list[str] = []
    notes: list[str] = []

    settings = Settings()
    dist = Path(settings.frontend_dist_dir)
    if not (dist / "index.html").is_file():
        problems.append(
            f"前端产物缺失：{dist / 'index.html'}。"
            f"把本机 build 出来的 dist/ 一起同步上来（见 deploy/README-部署.md 第 3 步）")

    for name in ("internal_access_token", "safety_hash_secret"):
        value = getattr(settings, name, None)
        secret = value.get_secret_value() if value is not None else ""
        if not secret:
            problems.append(f"{name.upper()} 是空的 —— 它没有默认值，缺了服务起不来")
        elif any(marker in secret for marker in PLACEHOLDER_MARKERS):
            problems.append(f"{name.upper()} 看起来还是 .env 模板里的占位值，必须换掉")

    if not settings.session_required:
        problems.append(
            "SESSION_REQUIRED=false：服务端不能这样跑（等于没有门禁）。"
            "它只在本机单机试用时有意义")

    port = int(settings.listing_browser_cdp_port or 0)
    if port:
        notes.append(f"执行器已启用，会在 127.0.0.1:{port} 找 Chrome（必须是同一台机器）")
    else:
        notes.append("LISTING_BROWSER_CDP_PORT=0：执行器关闭，只能整理资料、不能写草稿")

    if settings.ark_api_key is None:
        notes.append("没配 ARK_API_KEY：AI 润色/识图、类目属性核对会不可用（不影响其它功能）")

    for note in notes:
        print(f"[提示] {note}")
    for problem in problems:
        print(f"[问题] {problem}", file=sys.stderr)

    payload = {
        "ok": not problems,
        "dist": str(dist),
        "session_required": bool(settings.session_required),
        "cdp_port": port,
        "problems": problems,
        "notes": notes,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if not problems else 1


def serve(host: str, port: int, log_level: str) -> int:
    import uvicorn

    from app.config import Settings
    from app.main import create_app

    settings = Settings()
    if not settings.session_required:
        # 再拦一次：--check 是"看一眼"，这里是"真的要对外服务了"。
        return fail("SESSION_REQUIRED=false，拒绝在服务端以无门禁方式启动")

    app = create_app(settings)
    # 不用 --workers：storage 里那把锁只允许一个进程。
    # access log 交给 systemd/journal 收集。
    uvicorn.run(app, host=host, port=port, log_level=log_level, workers=1)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="只自检，不启动")
    parser.add_argument("--host", default=os.environ.get("WORKBENCH_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("WORKBENCH_PORT", "8131")))
    parser.add_argument("--log-level", default=os.environ.get("WORKBENCH_LOG_LEVEL", "info"))
    args = parser.parse_args()

    # .env 是相对路径读的，所以工作目录必须是 backend/。
    # uvicorn 起来之后还会以这个目录为基准找 ./data 与 ../dist。
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))

    if args.check:
        return check()
    if (code := check()) != 0:
        return code
    return serve(args.host, args.port, args.log_level)


if __name__ == "__main__":
    raise SystemExit(main())
