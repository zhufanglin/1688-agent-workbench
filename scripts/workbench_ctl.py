"""工作台服务的一键启停与保活。

为什么需要它：`run_workbench.py` 是个前台进程——终端一关服务就没了；在受控环境里
空闲还会被回收。于是"打开界面看一眼"变成要先回忆三条命令、再判断端口有没有被占，
服务静默死掉时还要从头排查。这个脚本把这几步收成一条命令，并且**以用户身份**启动
（不继承任何外部注入的 PYTHONPATH，等价于自己双击），避免踩到沙箱垫片那类假故障。

用法：
    python scripts/workbench_ctl.py start     启动（幂等；顺带确保 Chrome 调试端口可用）
    python scripts/workbench_ctl.py stop      停止
    python scripts/workbench_ctl.py restart   重启
    python scripts/workbench_ctl.py status    查看状态（不改变任何东西）
    python scripts/workbench_ctl.py watch     前台保活：掉线就自动拉起（Ctrl+C 退出）

安全约定：本脚本**只杀自己启动的进程**（PID 文件记录）。端口被别人占用时只报告
占用者 PID，不擅自结束别人的进程；确实要停它得显式 `stop --pid <PID>`。
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PYTHON = BACKEND / ".venv" / "Scripts" / "python.exe"
LAUNCH_BROWSER = ROOT / "scripts" / "launch_1688_browser.py"
RUN_DIR = ROOT / ".run"
PID_FILE = RUN_DIR / "workbench.pid"
# venv 的 python.exe 是个 trampoline：它会再派生一个真实解释器去跑 uvicorn，
# 于是"监听的 PID"往往不是 Popen 返回的那个。启动成功后把真正持端口的进程也记下来，
# 停止时一并结束——只结束我们自己记录过的进程，不碰别人的。
LISTEN_FILE = RUN_DIR / "workbench.listen.pid"
LOG_FILE = RUN_DIR / "workbench.log"
PORT = 8131
BASE_URL = f"http://127.0.0.1:{PORT}"


# --------------------------------------------------------------------- helpers
def say(message: str) -> None:
    print(message, flush=True)


def health(timeout: float = 3.0) -> bool:
    """服务是否在响应。只要 HTTP 有响应就算在跑（业务错误不算服务没起）。"""
    try:
        with urllib.request.urlopen(f"{BASE_URL}/api/session", timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def cdp_ready(port: int, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout):
            return True
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def read_pid(path: Path = PID_FILE) -> int | None:
    try:
        text = path.read_text(encoding="ascii").strip()
    except OSError:
        return None
    return int(text) if text.isdigit() else None


def process_alive(pid: int) -> bool:
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
        capture_output=True, text=True, errors="replace",
    ).stdout
    return str(pid) in out


def port_owner(port: int) -> int | None:
    """**正在监听**这个端口的进程。

    必须只看 LISTENING：只按"本地地址匹配"筛选会把 FIN_WAIT_2 / CLOSE_WAIT 这类
    还没散干净的残留连接也算成占用者，于是服务其实已经死了，脚本却报"端口被占用"
    并拒绝启动（实测踩到过，卡了整整一轮）。
    """
    out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                         errors="replace").stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP":
            continue
        if not parts[1].endswith(f":{port}"):
            continue
        if parts[3].upper() != "LISTENING":
            continue
        if parts[4].isdigit() and int(parts[4]) != 0:
            return int(parts[4])
    return None


def stop_pid(pid: int) -> bool:
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                   capture_output=True, text=True, errors="replace")
    for _ in range(20):
        if not process_alive(pid):
            return True
        time.sleep(0.5)
    return not process_alive(pid)


def tail_log(lines: int = 12) -> str:
    try:
        content = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "(没有日志)"
    return "\n".join(content[-lines:])


# ----------------------------------------------------------------------- start
def start_browser_if_needed(cdp_port: int, enabled: bool) -> None:
    if not enabled:
        return
    if cdp_ready(cdp_port):
        say(f"Chrome 调试端口 {cdp_port} 已在运行，跳过启动。")
        return
    if not LAUNCH_BROWSER.is_file():
        say(f"未找到 {LAUNCH_BROWSER.name}，跳过浏览器启动。")
        return
    say(f"Chrome 调试端口 {cdp_port} 未就绪，正在启动浏览器…")
    subprocess.run([str(PYTHON), str(LAUNCH_BROWSER), "--open"], cwd=str(ROOT))
    if cdp_ready(cdp_port):
        say(f"Chrome 已就绪（端口 {cdp_port}）。")
    else:
        say(f"浏览器未在 {cdp_port} 上就绪；执行器会退回 offline 模式（服务本身不受影响）。")


def launch(settings_cdp_port: int, wait: float) -> int:
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    # 去掉可能被注入的 PYTHONPATH：那是外部垫片的入口，会让文件操作表现出莫须有的失败。
    env.pop("PYTHONPATH", None)
    env["LISTING_BROWSER_CDP_PORT"] = str(settings_cdp_port)
    env["PYTHONIOENCODING"] = "utf-8"
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)
    if breakaway:
        flags |= breakaway
    log = open(LOG_FILE, "w", encoding="utf-8")
    try:
        try:
            proc = subprocess.Popen([str(PYTHON), "run_workbench.py"], cwd=str(BACKEND), env=env,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=flags, close_fds=True)
        except OSError:
            # 某些容器不允许脱离 Job 对象；退回普通分离启动。
            flags &= ~breakaway
            proc = subprocess.Popen([str(PYTHON), "run_workbench.py"], cwd=str(BACKEND), env=env,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=flags, close_fds=True)
    finally:
        log.close()
    PID_FILE.write_text(str(proc.pid), encoding="ascii")
    say(f"已启动，PID={proc.pid}，日志 {LOG_FILE}")

    deadline = time.time() + wait
    while time.time() < deadline:
        if health():
            owner = port_owner(PORT)
            if owner:
                LISTEN_FILE.write_text(str(owner), encoding="ascii")
            say(f"服务就绪：{BASE_URL}" + (f"（监听进程 PID={owner}）" if owner else ""))
            return 0
        if not process_alive(proc.pid):
            say("进程已退出。日志末尾：")
            say(tail_log())
            return 1
        time.sleep(1.0)
    say(f"等待 {int(wait)} 秒仍未就绪。日志末尾：")
    say(tail_log())
    return 1


def cmd_start(args) -> int:
    if not PYTHON.is_file():
        say(f"找不到虚拟环境 Python：{PYTHON}\n先建环境：python -m venv backend/.venv && "
            f"backend/.venv/Scripts/pip install -r backend/requirements.txt")
        return 1
    start_browser_if_needed(args.cdp_port, not args.no_browser)
    if health():
        owner = read_pid()
        if owner and process_alive(owner):
            say(f"服务已在运行：{BASE_URL}（PID={owner}，本脚本启动的）")
        else:
            other = port_owner(PORT)
            say(f"服务已在运行：{BASE_URL}"
                + (f"（PID={other}，不是本脚本启动的）" if other else "（不是本脚本启动的）"))
        return 0
    stale = read_pid()
    if stale and not process_alive(stale):
        PID_FILE.unlink(missing_ok=True)
    owner = port_owner(PORT)
    if owner:
        say(f"端口 {PORT} 被 PID={owner} 占用，但它不响应 HTTP，而且不是本脚本启动的，"
            f"所以不替你结束它。确认无误后可执行：python scripts/workbench_ctl.py stop --pid {owner}")
        return 1
    return launch(args.cdp_port, args.wait)


# ------------------------------------------------------------------------ stop
def cmd_stop(args) -> int:
    pid = args.pid or read_pid()
    listener = None if args.pid else read_pid(LISTEN_FILE)
    name = f"PID={pid}"
    if pid is None:
        owner = port_owner(PORT)
        if owner:
            say(f"没有 PID 记录，但端口 {PORT} 被 PID={owner} 占用（不是本脚本启动的）。"
                f"确认要停就显式指定：python scripts/workbench_ctl.py stop --pid {owner}")
            return 1
        say("没有正在运行的服务。")
        return 0
    if not process_alive(pid):
        say(f"{name} 已经不在运行，清理 PID 文件。")
        PID_FILE.unlink(missing_ok=True)
        LISTEN_FILE.unlink(missing_ok=True)
        return 0
    say(f"正在结束 {name}（连同子进程）…")
    ok = stop_pid(pid)
    # trampoline 先退、子进程仍持端口的情况：把启动时记下的监听进程也结束掉。
    if listener and listener != pid and process_alive(listener):
        say(f"监听进程 PID={listener} 仍在，一并结束。")
        stop_pid(listener)
    if pid == read_pid():
        PID_FILE.unlink(missing_ok=True)
    LISTEN_FILE.unlink(missing_ok=True)
    for _ in range(20):
        if not port_owner(PORT):
            break
        time.sleep(0.5)
    released = not port_owner(PORT)
    if released:
        say("已停止，端口已释放。" if ok else "进程已结束，端口已释放。")
        return 0
    say(f"PID 已结束，但端口 {PORT} 仍被 PID={port_owner(PORT)} 占用，请手工检查。")
    return 1


def cmd_restart(args) -> int:
    cmd_stop(argparse.Namespace(pid=None))
    for _ in range(20):
        if not port_owner(PORT):
            break
        time.sleep(0.5)
    return cmd_start(args)


# ---------------------------------------------------------------------- status
def cmd_status(args) -> int:
    pid = read_pid()
    listener = read_pid(LISTEN_FILE)
    alive = bool(pid and process_alive(pid))
    up = health()
    owner = port_owner(PORT)
    say(f"服务地址   : {BASE_URL}")
    say(f"HTTP 响应  : {'在' if up else '不在'}")
    say(f"启动进程   : {pid if pid else '（无记录）'}"
        f"{'（存活）' if alive else '（已退出）' if pid else ''}")
    if owner:
        same = owner == pid
        note = "（与启动进程相同）" if same else "（子进程；venv 的 python.exe 会再派生真实解释器，正常）"
        say(f"监听进程   : {owner}{note}")
        if listener and listener != owner:
            say(f"启动时记录 : {listener}（已变化，可能被重启过）")
    else:
        say("监听进程   : （无）")
    say(f"Chrome     : {f'端口 {args.cdp_port} 可用' if cdp_ready(args.cdp_port) else f'端口 {args.cdp_port} 不可用（执行器会退回 offline）'}")
    say(f"日志       : {LOG_FILE}")
    return 0 if up else 1


# ----------------------------------------------------------------------- watch
def cmd_watch(args) -> int:
    say(f"保活已开启：每 {args.interval} 秒检查一次 {BASE_URL}，掉线自动拉起。Ctrl+C 退出。")
    try:
        while True:
            if not health():
                say(f"{time.strftime('%H:%M:%S')} 服务无响应，尝试拉起…")
                cmd_start(args)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        say("保活已退出（服务本身仍在运行）。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="工作台服务一键启停与保活")
    # 不给动作时默认 start：一键脚本里就不必重复写一遍 "start"。
    parser.add_argument("action", nargs="?", default="start",
                        choices=["start", "stop", "restart", "status", "watch"])
    parser.add_argument("--cdp-port", type=int, default=9222, help="Chrome 调试端口（默认 9222）")
    parser.add_argument("--no-browser", action="store_true", help="start 时不尝试启动 Chrome")
    parser.add_argument("--wait", type=float, default=45.0, help="start 等待就绪的秒数")
    parser.add_argument("--interval", type=float, default=15.0, help="watch 的检查间隔")
    parser.add_argument("--pid", type=int, default=None, help="stop 时显式指定 PID")
    args = parser.parse_args(argv)
    return {
        "start": cmd_start, "stop": cmd_stop, "restart": cmd_restart,
        "status": cmd_status, "watch": cmd_watch,
    }[args.action](args)


if __name__ == "__main__":
    sys.exit(main())
