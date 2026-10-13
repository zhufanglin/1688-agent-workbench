"""诊断：主图上传为什么"推入 4 张后没有启动"。**只读+一次推文件，跑完收掉弹层。**

在服务器上跑（用本机 Chrome 的 9222）：

    cd /opt/1688-agent && sudo -u 1688agent backend/.venv/bin/python artifacts/probe_upload.py

三条纪律（踩过才知道）：
  1. **不写任何中文路径常量** —— 脚本经 heredoc/管道传过去时中文会被编码搞坏，
     表现是"路径不存在/glob 为空"，然后你会把**自己探针的错**当成业务问题查半天。
     所以候选和目录一律从磁盘和规格文件里**读**出来。
  2. 用真实的完整路径去推（和驱动同源），否则等于没测。
  3. 抓 `Network.*`，看上传请求到底发没发出去、平台回了什么 —— 这是唯一能分清
     "文件没推进去" 和 "平台不收" 的证据。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "backend")

from app.services.folder_intake import build_plan            # noqa: E402
from app.services.listing_browser import cdp, drivers        # noqa: E402

CDP_PORT = 9222
SPEC = Path("/opt/1688-agent/scripts/batch-specs/20260916.json")
ITEM_PREFIX = sys.argv[1] if len(sys.argv) > 1 else "13-"


def locate_materials() -> Path:
    """素材根目录从磁盘列出来 —— 不写中文常量。"""
    for entry in Path("/opt").iterdir():
        if entry.is_dir() and entry.name.startswith("20260723"):
            return entry
    raise SystemExit("在 /opt 下找不到素材根目录（以 20260723 开头）")


def main() -> int:
    root = locate_materials()
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    item = next(i for i in spec["items"] if i["name"].startswith(ITEM_PREFIX))
    plan = build_plan(root)
    candidate = next(c for c in plan.candidates if c.key == item["candidate"])
    group = candidate.main_sets[int(item["main_set_index"])]
    paths = [Path(root) / image.relative_path for image in group.images]

    print(f"  候选：{candidate.display_name}   套：{group.folder}")
    for path in paths:
        print(f"    {'✓' if path.exists() else '✗'} {path.name}  {path.stat().st_size if path.exists() else 0} 字节")
    if not all(p.exists() for p in paths):
        raise SystemExit("素材文件不全，先解决这个")

    pages = [p for p in cdp.list_targets(CDP_PORT) if p.get("type") == "page"]
    target = next((p for p in pages if "publish.htm" in (p.get("url") or "")), None)
    if not target:
        raise SystemExit("没有 publish.htm 页可以复现")
    print(f"  复现页面：{target.get('url', '')[:100]}")

    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=45.0)
    traffic: list[tuple[str, object, str]] = []

    def sink(msg: dict) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "Network.requestWillBeSent":
            url = params["request"].get("url", "")
            if any(k in url for k in ("upload", "picman", "material", "image", "oss")):
                traffic.append(("REQ", params["request"]["method"], url[:110]))
        elif method == "Network.responseReceived":
            resp = params.get("response") or {}
            url = resp.get("url", "")
            if resp.get("status", 200) >= 400:
                traffic.append((f"HTTP{resp.get('status')}", "", url[:110]))
            elif any(k in url for k in ("upload", "picman", "material", "image", "oss")):
                traffic.append(("RESP", resp.get("status"), url[:110]))
        elif method == "Network.loadingFailed":
            traffic.append(("FAIL", (params.get("errorText") or "")[:28],
                            (params.get("requestId") or "")))

    session.on_event(sink)
    try:
        session.send("Network.enable", {"maxTotalBufferSize": 20_000_000}, timeout=10)
        session.send("Input.dispatchKeyEvent",
                     {"type": "keyDown", "key": "Escape",
                      "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27}, timeout=6)
        time.sleep(1)

        box = cdp.element_center(session, drivers.ADD_IMAGE_SPAN)
        session.click(box["x"], box["y"])
        time.sleep(6)

        frame_id = session.wait_for_frame("picman.1688.com", timeout=20)
        if not frame_id:
            raise SystemExit("picman 帧没出现")
        context = session.isolated_context(frame_id, name="probe")
        time.sleep(2)

        # 按驱动的真实顺序：先点「我的电脑」页签，再看上传器就绪与否。
        # 只推文件不点页签，可能是在对着一个还没初始化监听的应用推 —— 那就白测。
        tab = session.evaluate(
            "(() => { const t = document.querySelector('li.tab-upload');"
            " if (!t) return 'no-tab'; t.click(); return 'tab-clicked'; })()",
            context_id=context)
        print(f"  「我的电脑」页签：{tab}")
        ready = False
        for _ in range(30):
            if session.evaluate(drivers.PICMAN_UPLOADER_READY, context_id=context):
                ready = True
                break
            time.sleep(0.5)
        print(f"  上传器就绪（相册下拉有条目）：{ready}")
        options = session.evaluate(
            "(() => { const s = document.querySelector('.uploader select');"
            " return s ? s.options.length : -1; })()", context_id=context)
        print(f"  相册下拉条目数：{options}")

        handle = cdp.element_handle(
            session, ".uploader input[type=file]", context_id=context)
        print(f"  文件输入（.uploader 内）：{'找到' if handle else '没找到'}")
        session.send("DOM.enable")
        session.set_file_input(handle, [str(path) for path in paths[:4]])
        print("  已推入 4 张，观察 24 秒…")

        for step in range(8):
            time.sleep(3)
            progress = session.evaluate(drivers.PICMAN_PROGRESS, context_id=context) or {}
            files = session.evaluate(
                "(document.querySelector('input[type=file]')||{}).files?"
                ".length ?? -1", context_id=context)
            print(f"   +{(step + 1) * 3:>2}s  {progress}  input.files={files}")
            if (progress.get("selected") or 0) > 0 or (progress.get("uploading") or 0) > 0:
                print("  ✅ 上传启动了")
                break

        print()
        print("  相关网络（前 12 条）：")
        for kind, value, url in traffic[:12]:
            print(f"    {kind:5} {value}  {url}")
        if not traffic:
            print("    （一条都没有 —— 上传请求根本没发出去，说明文件没被接收）")
    finally:
        try:
            session.send("Input.dispatchKeyEvent",
                         {"type": "keyDown", "key": "Escape",
                          "windowsVirtualKeyCode": 27, "nativeVirtualKeyCode": 27}, timeout=6)
        except Exception:
            pass
        session.on_event(None)
        session.close()
        print("  已收起弹层（页面恢复原状）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
