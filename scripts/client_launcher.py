"""客户端的启动器 —— 客户双击的那个东西。

它做两件事：**把本地服务拉起来**，然后**用系统浏览器打开引导页**。

## 客户实际会怎么用它（不是我们设想的样子）

1. **双击好几次** —— 第一次觉得"没反应"就又点两下。
   → 所以：**已经在跑就直接开浏览器**，绝不能起第二个（端口冲突，而且会出现两个界面）。
2. **上次没关干净，这次又双击** —— 上次的服务还在后台跑着。
   → 所以：进程信息要**落盘**（`runtime.json`），靠它判断"是否还活着"。
3. **关掉浏览器窗口后以为程序也关了** —— 服务还在后台。
   → 这是可以的（下次双击直接就进来了）。**别让它随浏览器退出**，那反而更难用。
4. **出了问题只看到"没反应"** —— 那就等于坏了。
   → 所以：服务起不来时，**必须把原因说出来**（日志路径也一起给），不能静默退出。

## 为什么用「落盘的端口 + pid」而不是固定端口

客户机上什么端口都可能被别的东西占着。固定端口一撞上就起不来，
而客户只会看到"这东西坏了"。所以**从基准端口往后找一个空闲的**，
把**实际用的端口**写进 `runtime.json` —— 下次双击才知道该去敲哪个门。

## 和「工作台形态」的区别

那份是部署在服务器上、给多个账号用的；这份是**每台客户机一个**，
所以：只绑回环、数据放 `~/.1688-agent/`、日志放同一个地方。

## 它**不做**的事

**不代登录、不代过滑块**；也不偷偷在后台常驻干活 —— 它只负责"把门打开"。
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

APP_HOME = Path.home() / ".1688-agent"
RUNTIME_FILE = APP_HOME / "runtime.json"
LOG_DIR = APP_HOME / "logs"

DEFAULT_PORT = 18318
PORT_SCAN = 25
READY_TIMEOUT = 60.0

# 页面上一定会有的一个串。用它确认"这个端口上跑的是我们的东西"，
# 而不是别的程序占着同一个端口、恰好也回了 200。
PAGE_FINGERPRINT = 'data-key="env"'


def _url(port: int, path: str) -> str:
    return f"http://127.0.0.1:{port}{path}"


def probe(port: int, timeout: float = 2.0) -> bool:
    """这个端口上有没有**我们自己的**服务在跑？

    **两个判据都要过**：健康检查 + 页面指纹。
    只看健康检查的话，别的程序碰巧占着这个端口、也回了 200，就会被误认成"已经在跑"，
    于是我们永远起不来、而每次双击都只是打开一个不相干的页面。
    """
    try:
        with urllib.request.urlopen(_url(port, "/api/health"), timeout=timeout) as response:
            if response.status != 200:
                return False
            payload = json.loads(response.read().decode("utf-8") or "{}")
            if payload.get("status") != "ok":
                return False
    except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError):
        return False

    try:
        with urllib.request.urlopen(_url(port, "/start"), timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return PAGE_FINGERPRINT in body
    except (urllib.error.URLError, OSError, ValueError):
        return False


def read_runtime() -> dict:
    try:
        data = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    # **类型也要检查。** 文件是合法 JSON 但结构不对（比如被写成了一个数组）时，
    # 原样返回会让调用方在 `.get()` 上崩掉 —— 而"双击之后窗口一闪就没了"
    # 是客户最难描述、我们也最难查的一种故障。（测试抓出来的。）
    return data if isinstance(data, dict) else {}


def write_runtime(port: int, pid: int | None) -> None:
    APP_HOME.mkdir(parents=True, exist_ok=True)
    RUNTIME_FILE.write_text(
        json.dumps({"port": port, "pid": pid, "startedAt": time.strftime("%Y-%m-%d %H:%M:%S")},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def port_is_free(port: int) -> bool:
    """端口空不空。

    **只在 127.0.0.1 上试** —— 我们只绑回环，别的地址上被占不影响我们。

    ⚠️ **不要设 `SO_REUSEADDR`。** 在 Windows 上它会让 `bind` **成功绑到一个正在被监听的端口上**
    （Linux 上的语义不是这样），于是这个探测**永远说"空闲"** ——
    我们就选了一个根本起不来的端口，而客户看到的是"双击没反应"。
    **这个坑只在 Windows 上现形，而客户机正是 Windows。**（测试抓出来的。）
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def pick_port(preferred: int = DEFAULT_PORT) -> int | None:
    for offset in range(PORT_SCAN):
        candidate = preferred + offset
        if port_is_free(candidate):
            return candidate
    return None


def server_env() -> dict:
    """给服务进程的环境。

    **数据也必须放用户目录**，两个原因，任何一个单独都够：
      * 客户机上程序可能装在 `Program Files` 这类**没有写权限**的地方 ——
        往程序目录写数据会直接失败；
      * 写进程序目录的数据，**卸载或更新时会跟着一起没**（而里面是登录态和客户的资料）。

    和 `onboarding._DEFAULT_PROFILE_ROOT` 放在同一棵树下，都是为了同一个理由。
    """
    env = dict(os.environ)
    env["STORAGE_DIR"] = str(APP_HOME / "storage")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def start_server(port: int) -> subprocess.Popen:
    """把服务丢到后台起。

    **必须完全没有窗口**：客户看到黑框会以为中毒，然后就不敢用了。
    Windows 上用 `CREATE_NO_WINDOW`；再叠 `DETACHED_PROCESS`，
    这样**启动器退出后服务还活着**（客户下次双击才不用等它重新起）。
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = (LOG_DIR / "server.log").open("a", encoding="utf-8", errors="replace")
    log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} 启动，端口 {port} =====\n")
    log.flush()

    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)

    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(BACKEND),
        env=server_env(),
        stdout=log, stderr=log, stdin=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )


def wait_ready(port: int, timeout: float = READY_TIMEOUT) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if probe(port, timeout=1.5):
            return True
        time.sleep(0.5)
    return False


def open_browser(url: str) -> None:
    """用**系统默认浏览器**打开。

    **刻意不用我们控制的那台 Chrome** —— 引导页是普通网页，
    而那种被 CDP 控制的浏览器窗口之后要被隐藏到后台（客户不该看到两个窗口）。
    两件事用两个浏览器，各归各。
    """
    import webbrowser

    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001  打不开浏览器不该让整件事失败
        pass


def alive(pid: int) -> bool:
    """进程还在不在。**只查，不动它。**

    ⚠️ **Windows 上绝对不能用 `os.kill(pid, 0)`。**
    Python 文档写得很清楚：非 `CTRL_C_EVENT` / `CTRL_BREAK_EVENT` 的 sig 会被
    **无条件当成终止请求**（走 `TerminateProcess`）。也就是说 ——
    一个用来"查在不在"的函数会**顺手把那个进程杀掉**。
    查询和杀死是两件事，不能共用一个调用。（真机验收时它当场报的就是这个形态：
    `--stop` 说"进程已经不在了"，而服务明明还在跑。）

    Windows 上用 `OpenProcess` + `GetExitCodeProcess` 老老实实地查。
    """
    if not pid or pid <= 0:
        return False

    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def find_listener_pid(port: int) -> int | None:
    """**谁在监听这个端口** —— 这才是要停的那个进程。

    真机验收实测：`Popen.pid` 拿到的是 **18724**，而真正监听端口的是 **13688**。
    `python -m uvicorn` 那个进程只是个壳，实际服务是它拉起来的子进程 ——
    **记着壳的 pid 去停，会出现"以为停了、其实还在跑"**，
    而客户那边表现为"点几次停止都没用"。

    所以停之前先按端口反查一次；反查不到才退回记的那个 pid。**按端口更准：**
    我们要停的东西，本来就该用"谁占着那个门"来定义，而不是"我记得我叫起了谁"。
    """
    if not port:
        return None

    if os.name == "nt":
        try:
            output = subprocess.run(
                ["netstat", "-ano", "-p", "TCP"],
                capture_output=True, text=True, errors="ignore", timeout=10,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        for line in output.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
                if parts[1].endswith(f":{port}"):
                    try:
                        return int(parts[4])
                    except ValueError:
                        return None
        return None

    try:
        output = subprocess.run(
            ["lsof", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        return int(output.splitlines()[0]) if output else None
    except (OSError, ValueError, subprocess.SubprocessError, IndexError):
        return None


def _forget_runtime() -> None:
    """删掉那个记录。

    **删不掉不算失败** —— 下次启动会重新探测端口、并把它覆盖掉。
    （本机上有个安全删除的沙箱会拦 `unlink`，但那不该让 `--stop` 崩掉。）
    """
    try:
        RUNTIME_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def stop() -> int:
    """停掉后台那个服务。**只按 runtime.json 里记的 pid 停**，不按名字杀。"""
    info = read_runtime()
    port = int(info.get("port") or 0)
    recorded = int(info.get("pid") or 0)

    # **优先按端口反查**（见 find_listener_pid）：那才是真正在监听的那个进程。
    pid = find_listener_pid(port)
    source = "端口反查"
    if pid is None:
        pid = recorded
        source = "启动时记的 pid"

    if not pid:
        print("没有正在运行的服务。")
        _forget_runtime()
        return 0

    if not alive(pid):
        print(f"{source}拿到的进程（{pid}）已经不在了，清理记录。")
        _forget_runtime()
        return 0

    print(f"正在停止进程 {pid}（{source}）…")

    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as error:
        print(f"停不掉（{error}）—— 可以到任务管理器里结束这个进程：{pid}")
        return 1

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and alive(pid):
        time.sleep(0.3)
    _forget_runtime()
    print("已经停了。")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="启动本地服务并打开引导页")
    parser.add_argument("--stop", action="store_true", help="停掉后台服务")
    parser.add_argument("--no-browser", action="store_true", help="不起浏览器（自动化验收用）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--foreground", action="store_true", help="前台跑服务（调试用）")
    args = parser.parse_args(argv[1:])

    if args.stop:
        return stop()

    APP_HOME.mkdir(parents=True, exist_ok=True)

    # ① 已经在跑？那就只把门打开 —— **绝不重复起第二个**
    previous = read_runtime()
    old_port = int(previous.get("port") or 0)
    if old_port and probe(old_port):
        url = _url(old_port, "/start")
        print(f"服务已经在跑了（端口 {old_port}），直接打开：{url}")
        if not args.no_browser:
            open_browser(url)
        return 0

    # ② 起一个
    port = args.port if port_is_free(args.port) else pick_port(args.port)
    if port is None:
        print(f"从 {args.port} 往后 {PORT_SCAN} 个端口都被占着，起不了。")
        print("先把别的程序关掉一些再试；或者用 --port 指定一个空闲端口。")
        return 2

    print(f"正在启动（端口 {port}）…第一次启动要几秒。")

    if args.foreground:
        # 调试用：前台跑，Ctrl+C 即停
        write_runtime(port, os.getpid())
        env = server_env()
        os.chdir(BACKEND)
        try:
            code = subprocess.call(
                [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory",
                 "--host", "127.0.0.1", "--port", str(port), "--log-level", "info"],
                env=env,
            )
        finally:
            _forget_runtime()
        return code

    process = start_server(port)

    if not wait_ready(port):
        # **失败必须说清原因。** 客户那边能看到的只有"双击了没反应" —— 那就等于坏了。
        hint = LOG_DIR / "server.log"
        print(f"服务在 {READY_TIMEOUT:.0f} 秒内没起来。")
        if hint.exists():
            print(f"原因在日志的最后几行里：{hint}")
        else:
            print("日志文件都还没生成 —— 多半是这台机器上缺运行环境，不是程序本身的问题。")
        if not alive(process.pid):
            print(f"后台进程已经退出了（pid {process.pid}）。")
        return 3

    write_runtime(port, process.pid)
    url = _url(port, "/start")
    print(f"好了：{url}")
    if not args.no_browser:
        open_browser(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
