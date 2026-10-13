"""验收：客户端形态下「起浏览器 → 探登录态」的全链路。

## 它验证什么

1. 找得到本机的浏览器（**Chrome 优先，Edge 兜底**）
2. 能起一个**独立 profile** 的实例，并且 CDP 就绪
3. 真实页面上，登录判据给出的结论**与页面实际状态一致**（这步才是真正的验收）
4. **全程不碰本机那个跑着的 9222** —— 那是使用者自己在用的浏览器，
   连上去等于拿他的登录态乱跑，还可能把他的 IP 拖进风控

## 用法

    python scripts/check_client_login_flow.py --dry-run
    python scripts/check_client_login_flow.py --headless
    python scripts/check_client_login_flow.py                 # 有头（客户端真实形态）

## 它做什么、不做什么

**做**：找浏览器 → 起独立实例 → 探登录态（会在**新实例**里打开 `work.1688.com`）→ 打印真实读数。

**不做**：**不代登录、不代过滑块**。检测到需要人处理的（二维码 / 可见滑块）就**停下来报出来**。
也不关掉那个实例 —— 现场留着给人看（`--close` 才关）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.collector import client_browser as cb  # noqa: E402


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="验收客户端登录链路（只读，不代登录）")
    parser.add_argument("--port", type=int, default=cb.DEFAULT_CDP_PORT)
    parser.add_argument("--profile-root", default=str(ROOT / ".run" / "client-profiles"))
    parser.add_argument("--tenant", default="local-check")
    parser.add_argument("--headless", action="store_true",
                        help="无头跑（安静些；客户端真实形态是有头，但验收逻辑用无头一样成立）")
    parser.add_argument("--quick-only", action="store_true",
                        help="只跑 cookie 初筛，不导航到 1688（最轻量的那一步）")
    parser.add_argument("--close", action="store_true", help="跑完关掉这个实例")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv[1:])

    print("验收：客户端「起浏览器 → 探登录态」")
    print(f"  端口      : {args.port}   （**刻意不是 9222** —— 那个口留给使用者自己的浏览器）")
    print(f"  profile   : {cb.default_profile_dir(args.profile_root, args.tenant)}")
    print(f"  租户      : {args.tenant}")
    print("  对平台    : 只打开页面读状态；**不代登录、不代过滑块**")
    if args.dry_run:
        print("\n--dry-run：什么都还没做。去掉这个参数才会真的起浏览器。")
        return 0

    # 1) 找浏览器
    found = cb.find_browser_executable()
    if not found:
        print("\n✗ 没找到 Chrome / Edge。客户端形态必须有一个真实的 Chromium 系浏览器。")
        return 3
    executable, kind = found
    print(f"\n① 找到浏览器：{executable}")
    print(f"   种类：{kind}" + ("   ⚠️ 是 Edge —— 它能否像真 Chrome 一样不被风控区别对待，**未验证**"
                                if kind != "chrome" else "   （真 Chrome）"))

    # 2) 起实例
    profile = cb.default_profile_dir(args.profile_root, args.tenant)
    before = cb.cdp_alive(args.port)
    if before:
        print(f"\n② 端口 {args.port} 上已经有可调试实例，直接复用（不重复起）")
    else:
        print(f"\n② 起独立实例（profile={profile}）…")
        try:
            info = cb.launch(profile, port=args.port, headless=args.headless)
        except RuntimeError as error:
            print(f"✗ 起不来：{error}")
            return 4
        print(f"   已就绪：pid={info['pid']} kind={info['kind']} reused={info['reused']}")

    # 3) 登录态
    print("\n③ 探登录态")
    if args.quick_only:
        probe = cb.probe_login(args.port, navigate=False)
        print(f"   初筛结果：{probe.state.value}")
        print(f"   依据：{probe.reason}")
    else:
        started = time.time()
        probe = cb.probe_login(args.port, wait=8.0, navigate=True)
        print(f"   完整判据（{time.time() - started:.1f}s）：{probe.state.value}")
        print(f"   落地：{probe.landed_url[:110]}")
        print(f"   依据：{probe.reason}")
        if probe.cookies_seen:
            print(f"   看到的关键 cookie：{', '.join(probe.cookies_seen)}")
        else:
            print("   看到的关键 cookie：无")
        if probe.page_note:
            print(f"   页面文字（前 200）：{probe.page_note[:200]}")

    # 4) 结论 —— **这里只报状态，不替人做决定**
    print("\n④ 结论")
    verdict = {
        cb.LoginState.LOGGED_IN: "已登录（可用）",
        cb.LoginState.LOGGED_OUT: "未登录 —— 该让客户扫码了",
        cb.LoginState.NEEDS_HUMAN: "需要人处理（不是失败，重跑也一样）",
        cb.LoginState.UNKNOWN: "判不出来 —— **不许当成任一边**，要先查清原因",
    }[probe.state]
    print(f"   {verdict}")

    if probe.state is not cb.LoginState.LOGGED_IN and not args.quick_only:
        qr = cb.capture_login_qr(args.port, out=Path(args.profile_root) / "login-qr.png")
        print(f"\n   顺手截了一张登录页：{qr.get('path')}")
        print(f"   二维码像不像真的：{qr.get('qr_looks_real')}")
        print(f"   有过期字样：{qr.get('expired')}   有**可见**滑块：{qr.get('slider_visible')}")
        print(f"   说明：{qr.get('note')}")

    if args.close:
        # **只按端口精确关**，不用 taskkill / kill —— 那会连别人的浏览器一起伤到。
        closed = cb.shutdown(args.port)
        print(f"\n⑤ 关闭实例（仅端口 {args.port} 上这个，其他浏览器不碰）："
              + ("已发送关闭" if closed else "它已经不在了"))

    out = Path(args.profile_root) / f"login-probe-{int(time.time())}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "browser": {"path": executable, "kind": kind},
        "port": args.port,
        "profile": str(profile),
        "probe": {
            "state": probe.state.value, "reason": probe.reason,
            "landed_url": probe.landed_url, "cookies_seen": probe.cookies_seen,
            "page_note": probe.page_note,
        },
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n原始读数已写到 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
