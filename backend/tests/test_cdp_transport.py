"""CDP 传输层：握手必须容忍「比 poll 慢的链路」。

为什么单独开一个文件：这一层原本**没有任何测试**，而它的失败方式极隐蔽 ——
回环上握手是瞬时的，所以 poll=0.5s 的超时看着完全够用；只有连**非回环**的调试口
（服务器那台 Chrome 经 SSH 隧道）时才必然炸，报出来是一个和真实原因毫无字面关系的
`TimeoutError`。

2026-09-17 实测（经隧道连服务器 Chrome）：
  /json/version 0.35s 通 · Target.getTargets 1.59s 通 · 而 WebSocket 握手直接 timeout。
把 `_handshake()` 的读循环从「poll 节奏」改成「握手专用预算」之后，
同一条隧道上握手 0.97s 通过。

这里不碰真浏览器、不碰网络、不碰线上店铺：用一个尊重 `settimeout` 的 socket 替身。
"""
from __future__ import annotations

import socket
import time

import pytest

from app.services.listing_browser import cdp


class FakeSocket:
    """够用的 socket 替身。

    **关键**：`recv()` 必须像真 socket 那样**尊重 `settimeout`**（超了就抛
    `socket.timeout`）。如果替身只是简单 sleep，旧代码就不会失败，
    下面这些测试也就什么都证明不了。
    """

    def __init__(self, response: bytes, delay: float) -> None:
        self.response = response
        self.delay = delay
        self.timeout = None
        self.sent = b""
        self.closed = False
        self._served = False

    def settimeout(self, value):
        self.timeout = value

    def gettimeout(self):
        return self.timeout

    def sendall(self, data):
        self.sent += data

    def recv(self, size):
        if self._served:
            return b""
        if self.timeout is not None and self.delay > self.timeout:
            raise socket.timeout("timed out")
        time.sleep(self.delay)
        self._served = True
        return self.response

    def close(self):
        self.closed = True


HANDSHAKE_OK = (
    b"HTTP/1.1 101 Switching Protocols\r\n"
    b"Upgrade: websocket\r\n"
    b"Connection: Upgrade\r\n"
    b"Sec-WebSocket-Accept: fake\r\n\r\n"
)

URL = "ws://127.0.0.1:9222/devtools/browser/fake"


def fake_connection(monkeypatch, response: bytes, delay: float) -> FakeSocket:
    sock = FakeSocket(response, delay)
    monkeypatch.setattr(cdp.socket, "create_connection", lambda *a, **k: sock)
    return sock


def test_slow_handshake_is_accepted(monkeypatch):
    """慢链路回归：握手耗时超过 poll（0.5s）时必须成功，而不是抛 TimeoutError。"""
    sock = fake_connection(monkeypatch, HANDSHAKE_OK, delay=0.9)
    cdp.WebSocket(URL)
    assert b"Sec-WebSocket-Version: 13" in sock.sent
    assert b"Upgrade: websocket" in sock.sent


def test_without_the_wider_budget_the_same_link_fails(monkeypatch):
    """★ 反证：把握手预算压回 poll 那个量级，同一条慢链路就会失败。

    没有这一条，上面那条测试可能是恒真的 —— 它守没守东西看不出来。
    """
    monkeypatch.setattr(cdp, "HANDSHAKE_TIMEOUT", 0.5)
    fake_connection(monkeypatch, HANDSHAKE_OK, delay=0.9)
    with pytest.raises(TimeoutError):
        cdp.WebSocket(URL)


def test_poll_rhythm_is_restored_after_the_handshake(monkeypatch):
    """握完必须把 socket 超时还回 poll —— `_read()` 靠这个节奏才能及时响应 close/心跳。

    放宽的是**握手那一小段**，不是把这个连接的性子改了。
    """
    sock = fake_connection(monkeypatch, HANDSHAKE_OK, delay=0.9)
    cdp.WebSocket(URL, poll=0.5)
    assert sock.timeout == 0.5


def test_fast_handshake_is_untouched(monkeypatch):
    """回环路径（握手瞬时）行为不变 —— 别为了隧道把常用路径改坏。"""
    sock = fake_connection(monkeypatch, HANDSHAKE_OK, delay=0.0)
    cdp.WebSocket(URL, poll=0.5)
    assert sock.timeout == 0.5
    assert b"\r\n\r\n" in sock.sent


def test_non_101_handshake_is_rejected(monkeypatch):
    """非 101 仍然是硬错误，不能被「放宽超时」顺手放过。"""
    fake_connection(monkeypatch, b"HTTP/1.1 403 Forbidden\r\n\r\n", delay=0.0)
    with pytest.raises(cdp.CdpError, match="握手被拒绝"):
        cdp.WebSocket(URL)


def test_truncated_handshake_is_reported_as_broken(monkeypatch):
    """连接在握手途中被关掉 → 报「握手中断」，而不是抛一个裸的 Empty 之类。"""
    sock = FakeSocket(HANDSHAKE_OK, delay=0.0)
    sock._served = True                     # 之后的 recv() 一律返回 b""
    monkeypatch.setattr(cdp.socket, "create_connection", lambda *a, **k: sock)
    with pytest.raises(cdp.CdpError, match="握手中断"):
        cdp.WebSocket(URL)
