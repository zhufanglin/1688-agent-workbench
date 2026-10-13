#!/usr/bin/env python3
"""在 Ubuntu 上把 1688 执行器的浏览器拉起来（Xvfb + 真 Chrome + x11vnc）。

**为什么要这么麻烦，而不是 headless 一把梭**：

仓库里 `scripts/launch_1688_browser.py` 的注释记着当初的实测结论 ——
内置的那套 Chrome-for-Testing 会被淘宝/1688 风控拦，**滑块验证怎么都过不去**；
必须用**真 Chrome + 真实用户资料**，而且登录失效时要**人能看见画面**才能过。

服务器上没有显示器，所以：
  * **Xvfb** 造一块虚拟屏幕（Chrome 以为自己在有显示器的机器上跑）；
  * **x11vnc** 把这块屏幕暴露出来，人可以用 VNC 客户端接上去**手动扫码登录 / 滑滑块**。
    VNC 只监听 `127.0.0.1`，要走 SSH 隧道进去（`ssh -L 5900:127.0.0.1:5900 ...`），
    绝不直接对公网开 5900。

Chrome 用的是**持久化的 profile 目录**：登录一次（cookie）能撑一段时间，
之后重启机器不用重新登录；过期了再连 VNC 登一次。

用法（由 systemd 单元 1688-chrome.service 调用；也可以手工跑来看输出）：
    ./start-chrome.sh
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

DISPLAY = os.environ.get("CHROME_DISPLAY", ":99")
SCREEN = os.environ.get("CHROME_SCREEN", "1440x900x24")
CDP_PORT = int(os.environ.get("CHROME_CDP_PORT", "9222"))
PROFILE = os.environ.get("CHROME_PROFILE_DIR", "/var/lib/1688-agent/chrome-profile")
VNC_PORT = int(os.environ.get("CHROME_VNC_PORT", "5900"))
CHROME = os.environ.get("CHROME_BIN", "/usr/bin/google-chrome-stable")

children: list[subprocess.Popen] = []


def log(message: str) -> None:
    print(f"[chrome] {message}", flush=True)


def which(name: str) -> str | None:
    return shutil.which(name)


def spawn(args: list[str], **kwargs) -> subprocess.Popen:
    process = subprocess.Popen(args, **kwargs)
    children.append(process)
    return process


def cdp_ready(timeout: float = 60.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{CDP_PORT}/json/version", timeout=3) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            time.sleep(1.0)
    return False


def shutdown(*_args) -> None:
    log("收到停止信号，正在收拾子进程")
    for process in reversed(children):
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
    for process in reversed(children):
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
    sys.exit(0)


def main() -> int:
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    if not os.path.isfile(CHROME):
        log(f"找不到 Chrome：{CHROME}。先跑 deploy/scripts/install_ubuntu.sh 装它")
        return 2

    os.makedirs(PROFILE, exist_ok=True)
    os.makedirs("/tmp/.X11-unix", exist_ok=True)

    # 1) 虚拟屏幕
    if not os.path.exists(f"/tmp/.X11-unix/X{DISPLAY.lstrip(':')}"):
        if not which("Xvfb"):
            log("没装 Xvfb：apt install xvfb")
            return 2
        log(f"启动 Xvfb {DISPLAY} {SCREEN}")
        spawn(["Xvfb", DISPLAY, "-screen", "0", SCREEN, "-nolisten", "tcp"],
              stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        time.sleep(2.0)

    env = dict(os.environ, DISPLAY=DISPLAY)

    # 2) VNC：只给本机看，走 SSH 隧道进来
    if which("x11vnc"):
        log(f"启动 x11vnc，只监听 127.0.0.1:{VNC_PORT}（用 SSH 隧道接）")
        spawn(["x11vnc", "-display", DISPLAY, "-rfbport", str(VNC_PORT),
               "-localhost", "-forever", "-shared", "-nopw", "-quiet"],
              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    else:
        log("没装 x11vnc：apt install x11vnc（登录/过滑块时要靠它看画面）")

    # 3) 真 Chrome + CDP
    #
    # `--remote-debugging-address=127.0.0.1` 是有意写死的：CDP 端口等于
    # "能完全控制这个浏览器（含已登录的 1688 会话）"，绝不能对公网开。
    # `--disable-dev-shm-usage` 是给 /dev/shm 偏小的服务器（常见于容器）用的，
    # 不加的话 Chrome 会随机崩。
    args = [
        CHROME,
        f"--remote-debugging-port={CDP_PORT}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={PROFILE}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-dev-shm-usage",
        "--disable-features=Translate,OptimizationHints",
        "--window-size=1440,900",
        "--window-position=0,0",
        "about:blank",
    ]
    log(f"启动 Chrome，CDP 127.0.0.1:{CDP_PORT}，profile {PROFILE}")
    chrome = spawn(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)

    if cdp_ready():
        log("CDP 已就绪")
    else:
        log("警告：60 秒内 CDP 没就绪，去看 journalctl -u 1688-chrome -n 100")

    # 跟着 Chrome 的命：它退了我们也就退（systemd 会决定要不要重启）
    chrome.wait()
    log(f"Chrome 退出，码 {chrome.returncode}")
    shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
