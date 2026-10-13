"""Minimal Chrome DevTools Protocol client.

Written by hand on purpose: this package must not add a WebSocket dependency to
the workbench runtime, and the browser only listens on plain ws://127.0.0.1.

Two rules that are easy to get wrong and cost hours when they are:
  1. One reader thread owns the socket. Two threads calling recv() steal each
     other's frames, which surfaces as a bogus timeout on send().
  2. CDP rejects a handshake that carries an Origin header. We simply never send
     one; there is no suppression flag to get wrong.

Only ws:// (no TLS) is supported — which is all a local debugging port needs.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

DEFAULT_PORT = 9222

# 握手阶段的 socket 超时。**不能用 poll 那个节奏**：回环上握手是瞬时的，
# 所以 poll（0.5s）看着够用；一旦走 SSH 隧道（服务器那个 Chrome 就是经隧道连的），
# 握手慢过半秒就会抛 TimeoutError。实测在隧道上这个失败是必然的，
# 而 `_read()` 是容忍 socket.timeout 的 —— 两处不一致正是这个 bug 的来源。
HANDSHAKE_TIMEOUT = 15.0


class CdpError(RuntimeError):
    pass


def _endpoint(port: int, path: str, timeout: float = 3.0) -> Any:
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise CdpError(f"无法连接本机调试端口 {port}：{error}") from error


def browser_version(port: int = DEFAULT_PORT, timeout: float = 3.0) -> dict:
    return _endpoint(port, "/json/version", timeout)


def list_targets(port: int = DEFAULT_PORT, timeout: float = 3.0) -> list[dict]:
    return _endpoint(port, "/json", timeout)


def open_tab(port: int = DEFAULT_PORT, url: str = "about:blank",
             timeout: float = 20.0) -> dict:
    """通过调试端口新开一个标签页，返回它的 target 描述。

    不走 browser 级 CDP 的 `Target.createTarget`：那要再建一条连到 browser
    endpoint 的 WebSocket，而这里已经有 HTTP 调试端口可用，一条 PUT 就够。
    （新版 Chrome 要求 `/json/new` 用 PUT，GET 会被拒绝。）

    只负责开页，不负责等它就绪 —— 用什么探针判断"渲染好了"由调用方决定。
    """
    endpoint = f"http://127.0.0.1:{port}/json/new?{urllib.parse.quote(url, safe='')}"
    request = urllib.request.Request(endpoint, method="PUT")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise CdpError(f"无法新开标签页：{error}") from error


def pick_page(port: int = DEFAULT_PORT, url_contains: str = "") -> dict:
    for target in list_targets(port):
        if target.get("type") != "page":
            continue
        if url_contains and url_contains not in target.get("url", ""):
            continue
        return target
    raise CdpError(f"未找到匹配 {url_contains or '任意'} 的页面标签")


def pick_healthy_page(port: int, url_contains: str, probe: str,
                      timeout: float = 8.0) -> tuple[dict, "CdpSession"]:
    """Return the first matching page that also passes a readiness probe.

    Operators accumulate draft tabs, and a tab whose renderer wedged will accept
    a WebSocket yet never answer. Attaching to it looks like a mysterious
    "element not found", so unreachable or unrendered tabs are skipped here.
    """
    problems: list[str] = []
    candidates = [
        target for target in list_targets(port)
        if target.get("type") == "page" and url_contains in target.get("url", "")
    ]
    if not candidates:
        raise CdpError(f"未找到包含 {url_contains} 的页面标签")
    for target in candidates:
        session = None
        try:
            session = CdpSession(target["webSocketDebuggerUrl"], timeout=timeout)
            if session.evaluate(probe):
                return target, session
            problems.append(f"{target['id'][:8]} 未渲染表单")
        except CdpError as error:
            problems.append(f"{target['id'][:8]} {error}")
        if session is not None:
            session.close()
    raise CdpError("没有可用的草稿页：" + "；".join(problems[:4]))


class WebSocket:
    """Blocking text-only WebSocket client for CDP."""

    def __init__(self, ws_url: str, poll: float = 0.5) -> None:
        if not ws_url.startswith("ws://"):
            raise CdpError("仅支持 ws:// 调试端口")
        remainder = ws_url[len("ws://"):]
        authority, _, path = remainder.partition("/")
        host, _, port_text = authority.partition(":")
        self.host = host
        self.port = int(port_text or 80)
        self.path = "/" + path
        self._buffer = b""
        self._fragment = b""
        self._lock = threading.Lock()
        self._sock = socket.create_connection((self.host, self.port), timeout=5.0)
        self._sock.settimeout(poll)
        self._handshake()

    def _handshake(self) -> None:
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET {self.path} HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(request.encode("ascii"))
        # ★ 握手期间放宽 socket 超时，握完立刻恢复。放宽而不改 poll 是因为
        # 握手是一次性的长往返（走隧道时实测要将近 1 秒），而 _read() 依赖 poll 节奏
        # 才能及时响应 close()/心跳 —— 两者要的超时根本不是一回事，别共用。
        previous_timeout = self._sock.gettimeout()
        self._sock.settimeout(HANDSHAKE_TIMEOUT)
        head = b""
        try:
            while b"\r\n\r\n" not in head:
                chunk = self._sock.recv(4096)
                if not chunk:
                    raise CdpError("CDP 握手中断")
                head += chunk
        finally:
            self._sock.settimeout(previous_timeout)
        head, _, rest = head.partition(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0].decode("latin-1")
        if "101" not in status:
            raise CdpError(f"CDP 握手被拒绝：{status}")
        self._buffer = rest

    def _read(self, size: int) -> bytes:
        while len(self._buffer) < size:
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                raise CdpError("CDP 连接已关闭")
            self._buffer += chunk
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data

    def _write(self, opcode: int, payload: bytes) -> None:
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", length)
        mask = os.urandom(4)
        header += mask
        masked = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
        with self._lock:
            self._sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self._write(0x1, text.encode("utf-8"))

    def recv_text(self) -> str:
        while True:
            first, second = self._read(2)
            final = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if masked else b""
            data = self._read(length) if length else b""
            if mask:
                data = bytes(value ^ mask[index % 4] for index, value in enumerate(data))
            if opcode == 0x8:
                raise CdpError("CDP 连接被浏览器关闭")
            if opcode == 0x9:
                self._write(0xA, data)
                continue
            if opcode == 0xA:
                continue
            self._fragment += data
            if not final:
                continue
            text, self._fragment = self._fragment.decode("utf-8", "replace"), b""
            return text

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


class CdpSession:
    """One reader thread, request/response by message id, events kept aside."""

    def __init__(self, ws_url: str, timeout: float = 30.0) -> None:
        self.ws = WebSocket(ws_url)
        self.timeout = timeout
        self.events: list[dict] = []
        self._pending: dict[int, list] = {}
        self._identity = 0
        self._lock = threading.Lock()
        self._event_sink: Callable[[dict], None] | None = None
        self._alive = True
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def on_event(self, sink: Callable[[dict], None] | None) -> None:
        self._event_sink = sink

    def _read_loop(self) -> None:
        while self._alive:
            try:
                message = json.loads(self.ws.recv_text())
            except Exception:
                return
            identity = message.get("id")
            if identity is not None:
                with self._lock:
                    bucket = self._pending.pop(identity, None)
                # An empty list is falsy — `if bucket:` would silently drop every
                # reply and look exactly like a hung browser.
                if bucket is not None:
                    bucket.append(message)
                continue
            self.events.append(message)
            if self._event_sink is not None:
                try:
                    self._event_sink(message)
                except Exception:
                    pass

    @property
    def alive(self) -> bool:
        return self._reader.is_alive()

    def send(self, method: str, params: dict | None = None, timeout: float | None = None) -> dict:
        with self._lock:
            self._identity += 1
            identity = self._identity
            bucket: list = []
            self._pending[identity] = bucket
        self.ws.send_text(json.dumps({"id": identity, "method": method, "params": params or {}}))
        deadline = time.time() + (timeout or self.timeout)
        while time.time() < deadline:
            if bucket:
                message = bucket[0]
                if "error" in message:
                    raise CdpError(f"{method} 失败：{message['error']}")
                return message.get("result", {})
            if not self.alive:
                raise CdpError(f"{method} 期间 CDP 读到连接中断")
            time.sleep(0.01)
        raise CdpError(f"{method} 超时（{timeout or self.timeout}s）")

    def evaluate(self, expression: str, context_id: int | None = None,
                 await_promise: bool = False, timeout: float | None = None) -> Any:
        params: dict[str, Any] = {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": await_promise,
            "userGesture": True,
        }
        if context_id is not None:
            params["contextId"] = context_id
        try:
            result = self.send("Runtime.evaluate", params, timeout)
        except CdpError as error:
            # `returnByValue` 下把 DOM 节点当返回值传回来，会让 CDP 去序列化整棵 DOM，
            # 报 `Object reference chain is too long`。这个文案听起来像"页面太大 / 超时"，
            # 实际原因永远是**表达式本身写错了**（少了 `!!()` 或少了取 `el.value` 的那一层）。
            # 实测有人（我）因此把"表达式写错"误判成"页面结构变了"，白查了一轮。
            if "Object reference chain is too long" in str(error):
                raise CdpError(
                    "表达式返回了 DOM 节点（returnByValue 无法序列化整个 DOM）："
                    f"{expression.strip()[:120]}　"
                    "改成返回布尔（包一层 `!!(...)`）或取 `el.value` / `getBoundingClientRect()`"
                    " 这类纯数据") from error
            raise
        if result.get("exceptionDetails"):
            raise CdpError(str(result["exceptionDetails"])[:500])
        return result.get("result", {}).get("value")

    def click(self, x: float, y: float) -> None:
        for kind, button, buttons in (
            ("mouseMoved", "none", 0),
            ("mousePressed", "left", 1),
            ("mouseReleased", "left", 0),
        ):
            self.send("Input.dispatchMouseEvent", {
                "type": kind, "x": x, "y": y, "button": button,
                "buttons": buttons, "clickCount": 1,
            })
            time.sleep(0.05)

    def type_text(self, text: str, clear: bool = True) -> None:
        if clear:
            for kind in ("rawKeyDown", "keyUp"):
                self.send("Input.dispatchKeyEvent", {
                    "type": kind, "modifiers": 2, "key": "a", "code": "KeyA",
                    "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65,
                })
            for kind in ("rawKeyDown", "keyUp"):
                self.send("Input.dispatchKeyEvent", {
                    "type": kind, "key": "Backspace", "code": "Backspace",
                    "windowsVirtualKeyCode": 8, "nativeVirtualKeyCode": 8,
                })
        self.send("Input.insertText", {"text": text})
        time.sleep(0.3)

    def tap_tab(self) -> None:
        for kind in ("rawKeyDown", "keyUp"):
            self.send("Input.dispatchKeyEvent", {
                "type": kind, "key": "Tab", "code": "Tab",
                "windowsVirtualKeyCode": 9, "nativeVirtualKeyCode": 9,
            })

    def screenshot(self, timeout: float = 30.0) -> bytes:
        data = self.send("Page.captureScreenshot", {"format": "png"}, timeout)["data"]
        return base64.b64decode(data)

    def frames(self) -> dict:
        return self.send("Page.getFrameTree")

    def frame_id(self, url_contains: str) -> str | None:
        found: list[str] = []

        def walk(node: dict) -> None:
            frame = node["frame"]
            if url_contains in frame.get("url", ""):
                found.append(frame["id"])
            for child in node.get("childFrames", []) or []:
                walk(child)

        walk(self.frames()["frameTree"])
        return found[0] if found else None

    def wait_for_frame(self, url_contains: str, timeout: float = 25.0,
                       interval: float = 0.5) -> str | None:
        """等跨域子帧出现再返回。

        弹层容器（如 `div.ui-dialog`）往往先渲染出来，里面的 iframe 才慢慢加载。
        只查一次会拿到 None，现象是"未找到弹层的跨域子帧"，看着像功能坏了，其实是竞态。
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            frame = self.frame_id(url_contains)
            if frame:
                return frame
            time.sleep(interval)
        return None

    def isolated_context(self, frame_id: str, name: str = "worker") -> int:
        return self.send("Page.createIsolatedWorld", {
            "frameId": frame_id, "worldName": name,
        })["executionContextId"]

    def set_file_input(self, object_id: str, files: list[str]) -> None:
        self.send("DOM.setFileInputFiles", {"files": files, "objectId": object_id})

    def auto_accept_dialogs(self, accept: bool = True) -> None:
        """自动回掉页面弹出来的原生对话框（`beforeunload` / `confirm` / `alert`）。

        **必须在 `Page.reload` 之前装好，否则执行器会把自己锁死。** 实测链路
        （2026-09-14，Chrome 152 + 1688 草稿页）：

          1. `Page.enable` 一开，CDP 就接管了原生对话框 —— 它**不再显示给用户**；
          2. 这时重载一个**有未保存改动**的草稿页 → 触发 `beforeunload` 确认；
          3. 没人回话 → 渲染器主线程阻塞，此后 `Runtime.evaluate`、`Page.navigate`
             全部超时（连"回一句确认"都不行：会话一断，那个对话框就成了孤儿）；
          4. 现象是"标签页还列得出来、标题也在，但怎么都对话不上"，
             看起来像浏览器坏了，其实是自己挖的坑。

        没有装这个处理器时，三个草稿标签页是这么被搞挂的；装了之后同一页重载正常。

        回话要**另起线程**：事件回调跑在读循环线程里，而 `send()` 要等同一个读循环
        把回复读回来 —— 在读循环里直接发请求会死锁。
        """
        self.send("Page.enable")

        def sink(message: dict) -> None:
            if message.get("method") != "Page.javascriptDialogOpening":
                return
            threading.Thread(
                target=self._answer_dialog, args=(accept,), daemon=True).start()

        self.on_event(sink)

    def _answer_dialog(self, accept: bool) -> None:
        # 可能有连续的对话框（多个 beforeunload 排队），多试几次；
        # 已经关掉了会报 "No dialog is showing"，那不是错误，直接收手。
        for _ in range(5):
            try:
                self.send("Page.handleJavaScriptDialog", {"accept": accept}, timeout=5)
            except CdpError:
                return
            time.sleep(0.2)

    def close(self) -> None:
        self._alive = False
        self.ws.close()


def element_handle(session: CdpSession, finder: str, context_id: int | None = None) -> str:
    """Return a RemoteObject id for an element produced by a JS finder expression."""
    params: dict[str, Any] = {"expression": f"({finder})", "returnByValue": False}
    if context_id is not None:
        params["contextId"] = context_id
    result = session.send("Runtime.evaluate", params)
    handle = result.get("result", {}).get("objectId")
    if not handle:
        raise CdpError("未找到页面元素")
    return handle


def element_center(session: CdpSession, finder: str, context_id: int | None = None) -> dict:
    box = session.evaluate(f"""
(() => {{
  const el = ({finder});
  if (!el) return null;
  el.scrollIntoView({{block: 'center'}});
  const rect = el.getBoundingClientRect();
  const frame = el.ownerDocument.defaultView.frameElement;
  let dx = 0, dy = 0;
  if (frame) {{ const outer = frame.getBoundingClientRect(); dx = outer.x; dy = outer.y; }}
  return {{ x: rect.x + rect.width / 2 + dx, y: rect.y + rect.height / 2 + dy,
            text: (el.textContent || '').trim().slice(0, 40) }};
}})()
""", context_id=context_id)
    if not box:
        raise CdpError("未找到页面元素")
    return box
