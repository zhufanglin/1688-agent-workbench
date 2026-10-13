"""前端客户端 × 真实 HTTP 的验收：加载页面同一份客户端代码，打到真实监听端口。

历史：这个位置原本跑的是 `runninghub-clone/tests/support/frontend-http-acceptance.mjs`
——一个**已停用原型**的探针。它调 `api.createMemory`（实现在原型自己的 backendClient.js 里，
请求 `POST /api/memories`），而该模块在本仓库早已移除，实测 405；还依赖
`/pages/generator.html`、`/legacy/` 这些本项目没有的路径。它长期"通过"只是因为启动等待
窗口只有 3 秒、起不来就跳过，于是时跳时跑。

现在换成本仓库自己的探针（`tests/support/frontend-http-acceptance.mjs`）：加载
`src/services/` 下**页面实际使用**的客户端模块，打真实 HTTP，走完整条链路：
会话 → 上传两张真实 PNG → 建离线资料任务 → 读回校验 → 预演 → 申请执行 →
未审批执行必须被拒 → 审批 → 执行（无浏览器时必须 BLOCKED 且不发布）。
"""
import os
from pathlib import Path
import shutil
import socket
import subprocess
from threading import Thread
import time

from PIL import Image
import pytest
import uvicorn

from app.config import Settings
from app.main import create_app
from app.services.session_service import COOKIE_NAME, create_session_cookie

PROBE = Path(__file__).resolve().parents[2] / "tests" / "support" / "frontend-http-acceptance.mjs"


def _write_sample(path: Path, color: str) -> Path:
    Image.new("RGB", (900, 900), color).save(path, format="PNG")
    return path


def _node_binary() -> str | None:
    return os.environ.get("WORKBENCH_NODE") or shutil.which("node")


def test_frontend_client_to_real_http_listing_flow(tmp_path):
    if not PROBE.is_file():
        pytest.skip(f"前端 HTTP 验收探针不存在：{PROBE}")
    node = _node_binary()
    if not node:
        pytest.skip("找不到 node，无法运行前端客户端探针")

    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'acceptance.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=tmp_path / "dist",
        internal_access_token="isolated-frontend-only",
        safety_hash_secret="isolated-frontend-secret",
        session_required=True,
        # 0 = 不启用浏览器：这条验收只跑真实 HTTP 契约，不碰任何页面。
        listing_browser_cdp_port=0,
    )
    app = create_app(settings, model_gateway_factory=lambda _session: (_ for _ in ()).throw(
        AssertionError("前端契约验收不应访问模型")))

    main_png = _write_sample(tmp_path / "probe-main.png", "white")
    side_png = _write_sample(tmp_path / "probe-side.png", "#336699")

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            # 等到 20 秒：原来只有 3 秒，机器上有别的进程（dev server / 浏览器 / 工作台）时
            # uvicorn 起得慢一点就被判成"沙箱不允许监听"，于是这条覆盖时跑时跳——
            # 一个跳掉的端到端探针等于没有覆盖。
            deadline = time.time() + 20
            while time.time() < deadline and not server.started:
                time.sleep(0.1)
            if not server.started:
                pytest.skip("20 秒内未能在 127.0.0.1 启动真实监听服务，需在普通桌面环境执行")

            # 建表与 pilot 用户由应用启动时的 lifespan 完成，这里不必也不该自己插。
            env = dict(os.environ)
            env["WORKBENCH_COOKIE"] = (
                f"{COOKIE_NAME}={create_session_cookie(settings, 'pilot')}"
            )
            env["WORKBENCH_SAMPLE_PNG_MAIN"] = str(main_png)
            env["WORKBENCH_SAMPLE_PNG_SIDE"] = str(side_png)
            result = subprocess.run(
                [node, str(PROBE), f"http://127.0.0.1:{port}"],
                capture_output=True, text=True, encoding="utf-8", timeout=180,
                env=env, cwd=str(PROBE.parents[2]),
            )
            assert result.returncode == 0, result.stdout + result.stderr
            assert "PASS: actual frontend client" in result.stdout, result.stdout
            # 探针的逐条断言只在失败时全量回放；通过时留一行，便于在日志里看到断言条数。
            print(result.stdout.strip().splitlines()[-1])
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()
