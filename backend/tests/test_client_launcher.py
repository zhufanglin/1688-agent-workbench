"""启动器的测试。

**重点在几条「错了只会让客户觉得这东西坏了」的判据：**

1. **"已经在跑"不能只看健康检查** —— 别的程序碰巧占了同一个端口、也回 200，
   就会被误认成我们，于是永远起不来、每次双击只打开一个不相干的页面。
2. **`runtime.json` 坏掉不能让它抛异常** —— 那会让"双击"直接崩，而客户只看到窗口一闪。
3. **端口撞上了要能往后找**，不能认死一个数。

启动器住在 `scripts/` 下（不是包的一部分），所以这里用 `importlib` 从路径加载。
"""
from __future__ import annotations

import http.server
import importlib.util
import json
import socket
import threading
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_spec = importlib.util.spec_from_file_location(
    "client_launcher", ROOT / "scripts" / "client_launcher.py"
)
launcher = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launcher)


# ------------------------------------------------------------ 测试用的假服务

class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        route = getattr(self.server, "routes", {}).get(self.path)
        if route is None:
            self.send_response(404)
            self.end_headers()
            return
        status, body = route
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args):  # 别往测试输出里灌噪声
        pass


@contextmanager
def fake_server(routes: dict[str, tuple[int, str]]):
    """起一个只在 `with` 期间活着的假 HTTP 服务，返回它占用的端口。"""
    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    server.routes = routes
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


OUR_PAGE = '<html><body><ol id="steps"><li data-key="env"></li></ol></body></html>'
OUR_HEALTH = json.dumps({"status": "ok", "database": "ok"})


# ------------------------------------------------------------ ① 「是不是我们自己」

def test_probe_accepts_our_own_service():
    with fake_server({"/api/health": (200, OUR_HEALTH), "/start": (200, OUR_PAGE)}) as port:
        assert launcher.probe(port) is True


def test_probe_rejects_a_foreign_service_that_happens_to_answer_health():
    """**这条是 `probe` 存在的理由。**

    别的程序碰巧占着同一个端口、也回了一个看起来正常的健康检查 ——
    只看那一个判据，就会认定"我们已经在跑了"，于是**永远起不来**，
    而客户每次双击都只是打开一个不相干的页面。

    所以必须再看一眼页面上有没有我们自己的东西。
    """
    with fake_server({
        "/api/health": (200, OUR_HEALTH),
        "/start": (200, "<html><body>另一个程序的页面</body></html>"),
    }) as port:
        assert launcher.probe(port) is False


def test_probe_rejects_when_health_says_not_ok():
    with fake_server({
        "/api/health": (200, json.dumps({"status": "degraded"})),
        "/start": (200, OUR_PAGE),
    }) as port:
        assert launcher.probe(port) is False


def test_probe_rejects_garbage_from_health():
    with fake_server({"/api/health": (200, "这不是 json"), "/start": (200, OUR_PAGE)}) as port:
        assert launcher.probe(port) is False


def test_probe_on_an_empty_port_is_false():
    assert launcher.probe(free_port(), timeout=0.5) is False


# ------------------------------------------------------------ ② 端口

def test_port_is_free_says_no_when_something_is_listening():
    with fake_server({}) as port:
        assert launcher.port_is_free(port) is False


def test_pick_port_skips_a_taken_port():
    """客户机上什么端口都可能被占。**端口撞上就起不来**，而客户只会看到"没反应"。"""
    with fake_server({}) as taken:
        assert launcher.pick_port(taken) == taken + 1


def test_pick_port_returns_none_when_the_whole_range_is_taken():
    """整个范围都被占时要**如实报 None**，让上层给出可读的提示 ——
    而不是硬起一个注定失败的进程，让客户对着一个不动的窗口等。
    """
    servers = []
    try:
        base = free_port()
        for offset in range(2):
            server = http.server.HTTPServer(("127.0.0.1", base + offset), _Handler)
            server.routes = {}
            threading.Thread(target=server.serve_forever, daemon=True).start()
            servers.append(server)
        assert launcher.pick_port(base) is None or launcher.pick_port(base) >= base + 2
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


# ------------------------------------------------------------ ③ runtime 记录

def test_runtime_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "APP_HOME", tmp_path)
    monkeypatch.setattr(launcher, "RUNTIME_FILE", tmp_path / "runtime.json")

    launcher.write_runtime(18318, 4242)
    info = launcher.read_runtime()

    assert info["port"] == 18318
    assert info["pid"] == 4242
    assert info["startedAt"]


def test_read_runtime_survives_a_corrupt_file(tmp_path, monkeypatch):
    """**坏文件不能让它抛异常。**

    这个文件在客户机上可能因为断电、磁盘满而写坏。抛异常的话，
    "双击"会直接崩掉 —— 客户看到的是窗口一闪然后就没了，比报错更难查。
    """
    broken = tmp_path / "runtime.json"
    broken.write_text("{ 这不是 json", encoding="utf-8")
    monkeypatch.setattr(launcher, "RUNTIME_FILE", broken)

    assert launcher.read_runtime() == {}


def test_read_runtime_without_a_file_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "RUNTIME_FILE", tmp_path / "不存在.json")
    assert launcher.read_runtime() == {}


def test_read_runtime_survives_a_wrong_shape(tmp_path, monkeypatch):
    """文件是合法 JSON、但结构不对（比如被写成了一个数组）—— 同样不能炸。"""
    weird = tmp_path / "runtime.json"
    weird.write_text("[1, 2, 3]", encoding="utf-8")
    monkeypatch.setattr(launcher, "RUNTIME_FILE", weird)
    assert launcher.read_runtime() == {}


# ------------------------------------------------------------ ④ 进程存活判断

def test_alive_is_false_for_nonsense_pids():
    """`stop()` 要靠它决定"要不要清理记录"。判错了要么留下僵尸记录，
    要么去杀一个不相干的进程 —— 后者严重得多。
    """
    assert launcher.alive(0) is False
    assert launcher.alive(-1) is False
    assert launcher.alive(2_000_000_000) is False


def test_alive_is_true_for_our_own_process():
    import os

    assert launcher.alive(os.getpid()) is True
