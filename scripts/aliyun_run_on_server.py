"""借已登录的阿里云控制台会话，在服务器上执行一条 shell（走云助手 RunCommand）。

**为什么需要它**：部署的第一步是把一把公钥写进服务器的 `~/.ssh/authorized_keys`。
那一步没法"从外面"完成 —— 除非已经有凭据。云助手是唯一一条不需要人登录服务器的
带外通道：控制台会话 → `ecsnew.console.aliyun.com/data/api.json` → `RunCommand`。

已摸清的机制（都是实测，不是猜的）：

- 网关：`POST https://ecsnew.console.aliyun.com/data/api.json?action=<Action>`
  表单体 `product=ecs&action=<Action>&params=<JSON>&collina=&region=<RegionId>`
  （`https://ecs.console.aliyun.com/api/<Action>` 是 SPA 外壳，走不通）
- 网关要 `token`：**每次页面加载一个、同一页内可复用**（实测 54 次调用同值）。
  所以先开控制台页 → 用 `Page.addScriptToEvaluateOnNewDocument` 提前注入钩子 →
  reload → 从钩子里抄出最新 token。
- `secToken` 是整会话常量。

**只用一条命令，且是幂等追加**：脚本里先 `grep -qF` 再 append，
重复跑不会写重复行。执行完把结果读回来（`DescribeInvocationResults`）。

用法：
    python scripts/aliyun_run_on_server.py --install-ssh-key ~/.ssh/deploy.pub
    python scripts/aliyun_run_on_server.py --command 'uname -a'
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

CONSOLE_URL = ("https://ecs.console.aliyun.com/server/i-7xvgduhoh1tminoks0zt/detail"
               "?regionId=cn-guangzhou")
GATEWAY = "https://ecsnew.console.aliyun.com/data/api.json"
INSTANCE = "i-7xvgduhoh1tminoks0zt"
REGION = "cn-guangzhou"

HOOK = r"""
(() => {
  if (window.__REQS__) return 'already';
  window.__REQS__ = [];
  const rec = (body) => {
    try {
      let s = '';
      if (typeof body === 'string') s = body;
      else if (body && typeof body.toString === 'function') s = body.toString();
      if (s.indexOf('action=') < 0) return;
      const q = new URLSearchParams(s);
      window.__REQS__.push({action: q.get('action'), secToken: q.get('secToken'),
                            token: q.get('token')});
    } catch (e) {}
  };
  const of = window.fetch;
  window.fetch = function (...args) {
    try { rec((args[1] || {}).body); } catch (e) {}
    return of.apply(this, args);
  };
  const os = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (b) {
    try { rec(b); } catch (e) {}
    return os.call(this, b);
  };
  return 'installed';
})()
"""

CALL = """
(async () => {
  const {action, params, secure} = %s;
  const form = new URLSearchParams();
  form.set('product', 'ecs');
  form.set('action', action);
  form.set('params', JSON.stringify(params));
  form.set('collina', '');
  form.set('region', %s);
  form.set('secToken', secure.secToken || '');
  form.set('token', secure.token || '');
  try {
    const r = await fetch(%s + '?action=' + encodeURIComponent(action), {
      method: 'POST', credentials: 'include',
      headers: {'Content-Type': 'application/x-www-form-urlencoded'},
      body: form.toString(),
    });
    return JSON.stringify({status: r.status, body: (await r.text()).slice(0, 4000)});
  } catch (e) { return JSON.stringify({error: String(e)}); }
})()
"""


def close_only(port: int, target_id: str) -> None:
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/json/close/{target_id}", timeout=8):
            pass
    except Exception:  # noqa: BLE001
        pass
    time.sleep(1.0)


class ConsoleSession:
    """一个只属于这次执行的控制台页 + 抄来的令牌。用完关掉自己那一个页。"""

    def __init__(self, port: int = 9222) -> None:
        self.port = port
        self.before = {i["id"] for i in cdp.list_targets(port) if i.get("type") == "page"}
        target = cdp.open_tab(port, CONSOLE_URL)
        self.target_id = target["id"]
        self.session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=30.0)
        self.session.auto_accept_dialogs()
        self.secure: dict = {}

    def ready(self) -> None:
        for _ in range(40):
            if self.session.evaluate("document.readyState === 'complete'"):
                break
            time.sleep(1)
        self.session.send("Page.addScriptToEvaluateOnNewDocument", {"source": HOOK})
        self.session.send("Page.reload", {"ignoreCache": False})
        time.sleep(5)
        for _ in range(40):
            try:
                if self.session.evaluate("document.readyState === 'complete'"):
                    break
            except cdp.CdpError:
                pass
            time.sleep(1)
        for _ in range(20):
            time.sleep(2)
            # 只取**最后一条**带 token 的记录，不要整包 stringify ——
            # 实测（2026-10-09）控制台页面跑一阵后 __REQS__ 会积累几十条，
            # 整包经 CDP evaluate 传回会在 ~4000 字符处被截断，json 解析直接崩。
            raw = self.session.evaluate(
                "JSON.stringify((window.__REQS__ || []).filter(r => r.token).slice(-1)[0] || null)"
            ) or "null"
            fresh = json.loads(raw)
            if fresh:
                self.secure = fresh
                return
        raise SystemExit("抄不到控制台令牌 —— 控制台会话可能已失效，请重新登录后再跑")

    def call(self, action: str, params: dict) -> dict:
        expr = CALL % (json.dumps({"action": action, "params": params,
                                   "secure": self.secure}),
                       json.dumps(REGION), json.dumps(GATEWAY))
        raw = self.session.evaluate(expr, await_promise=True)
        outer = json.loads(raw)
        if "error" in outer:
            raise SystemExit(f"{action} 调用失败：{outer['error']}")
        try:
            return json.loads(outer["body"])
        except json.JSONDecodeError:
            # 诊断：把截断现场打出来 —— 长度、结尾 200 字符，别让人对着
            # 一个裸的 JSONDecodeError 猜是哪一层断的。
            body = outer.get("body") or ""
            print(f"[diag] {action} body 长度={len(body)} 结尾={body[-200:]!r}")
            raise

    def close(self) -> None:
        self.session.close()
        close_only(self.port, self.target_id)
        after = {i["id"] for i in cdp.list_targets(self.port) if i.get("type") == "page"}
        print(f"关闭后剩 {len(after)} 个标签页；泄漏 {len(after - self.before)} 个")


def build_key_script(pub_path: Path) -> str:
    """生成"装公钥"的远程脚本。判据是**幂等**：先 grep 再追加。"""
    key = pub_path.read_text(encoding="utf-8").strip()
    if not key.startswith("ssh-"):
        raise SystemExit(f"{pub_path} 不像公钥")
    return f"""set -u
KEY='{key}'
mkdir -p /root/.ssh
chmod 700 /root/.ssh
touch /root/.ssh/authorized_keys
chmod 600 /root/.ssh/authorized_keys
if grep -qF "$KEY" /root/.ssh/authorized_keys; then
  echo "KEY_ALREADY_PRESENT"
else
  printf '%s\\n' "$KEY" >> /root/.ssh/authorized_keys
  echo "KEY_ADDED"
fi
echo "--- 身份 ---"; whoami; id -un
echo "--- 系统 ---"; . /etc/os-release && echo "$PRETTY_NAME"
echo "--- 内核 ---"; uname -r
echo "--- CPU/内存 ---"; nproc; free -m | head -2
echo "--- 磁盘 ---"; df -h / | tail -1
echo "--- authorized_keys 行数 ---"; wc -l < /root/.ssh/authorized_keys
echo "--- 正在监听的端口 ---"
ss -lntp 2>/dev/null | tail -n +2 | awk '{{print $4, $6}}' | sort -u | head -25
echo "--- 8131 是否被占 ---"
if ss -lnt 2>/dev/null | grep -q ':8131 '; then echo "8131_BUSY"; else echo "8131_FREE"; fi
echo "--- python/curl ---"
command -v python3 || echo "NO_PYTHON3"
command -v curl || echo "NO_CURL"
echo "--- DONE ---"
"""


def run_command(console: ConsoleSession, script: str, label: str,
                timeout_s: int = 180) -> tuple[bool, str]:
    content = base64.b64encode(script.encode("utf-8")).decode("ascii")
    resp = console.call("RunCommand", {
        "RegionId": REGION,
        "InstanceId.1": INSTANCE,
        "Type": "RunShellScript",
        "CommandContent": content,
        "ContentEncoding": "Base64",
        "Timeout": 120,
        "Name": label,
    })
    if str(resp.get("code")) != "200":
        raise SystemExit(f"RunCommand 被拒：{json.dumps(resp, ensure_ascii=False)[:800]}")
    invoke_id = resp["data"]["InvokeId"]
    print(f"已下发，InvokeId = {invoke_id}，等结果…")

    deadline = time.time() + timeout_s
    last = ""
    while time.time() < deadline:
        time.sleep(4)
        try:
            res = console.call("DescribeInvocationResults", {
                "RegionId": REGION, "InvokeId": invoke_id, "MaxResults": 10,
            })
        except json.JSONDecodeError:
            # 网关回执超 4000 字符会被截断 —— 这台机器历史调用多，结果列表
            # 经常超长。截断 = 这次读不到，继续轮询赌下一次能解析，别崩。
            continue
        if str(res.get("code")) != "200":
            last = json.dumps(res, ensure_ascii=False)[:400]
            continue
        items = (res["data"].get("InvocationResults") or {}).get("InvocationResult") or []
        if not items:
            continue
        item = items[0]
        status = item.get("InvocationStatus") or item.get("Status") or ""
        last = item.get("Output") or last
        if status in ("Success", "Finished", "Failed", "Timeout", "Cancelled"):
            out = item.get("Output") or ""
            if item.get("ExitCode") is not None and not out:
                out = f"(无输出，ExitCode={item.get('ExitCode')})"
            return status in ("Success", "Finished"), out or last
    return False, f"等结果超时。最后一次：{last[:600]}"


def main() -> int:
    parser = argparse.ArgumentParser(description="用阿里云云助手在服务器上跑一条 shell")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--install-ssh-key", type=Path, help="把这份公钥装进 root 的 authorized_keys")
    group.add_argument("--command-file", type=Path, help="要执行的 shell 脚本文件")
    parser.add_argument("--label", default="workbuddy", help="云助手里的命令名")
    args = parser.parse_args()

    if args.install_ssh_key:
        script = build_key_script(args.install_ssh_key)
        label = f"{args.label}-install-key"
    else:
        script = args.command_file.read_text(encoding="utf-8")
        label = args.label

    console = ConsoleSession()
    try:
        console.ready()
        print(f"令牌就绪（action={console.secure.get('action')}）")
        ok, output = run_command(console, script, label)
    finally:
        console.close()

    print("\n" + "=" * 60)
    print(output)
    print("=" * 60)
    print("结果：", "成功" if ok else "未成功")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
