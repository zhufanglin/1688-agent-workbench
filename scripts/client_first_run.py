"""首次配置（命令行版）—— 客户装完之后看到的第一个东西。

跑一遍：检查环境 → 起浏览器 → 检查登录 → 需要就扫码 → 好了。

## 它**不**做的事

不代登录、不代过滑块。需要人做的那一步会**明确说出来**（该扫码就请他扫码，该拖滑块就请他拖）。

## 两种运行方式

    python scripts/client_first_run.py --dry-run              # 先看它要做什么
    python scripts/client_first_run.py --tenant kehu-001      # 真跑（会弹出浏览器窗口）

**弹出浏览器窗口是正常的、也是故意的**：客户要扫的二维码就在那个窗口里。
`--headless` 只用于自动化验收（安静，不用看窗口）。

## 退出码

    0 = 好了，可以开始干活
    1 = 停住了，需要人处理（原因和该干什么都打在上面了）
    2 = 参数不对
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.collector import client_browser as cb  # noqa: E402
from app.services.collector import onboarding as onb  # noqa: E402


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="首次配置：把登录这一步走完")
    parser.add_argument("--tenant", default="local",
                        help="这个客户的名字（用来隔离登录态；每个客户必须不同）")
    parser.add_argument("--port", type=int, default=cb.DEFAULT_CDP_PORT,
                        help=f"调试端口，默认 {cb.DEFAULT_CDP_PORT}（刻意避开 9222）")
    parser.add_argument("--profile-root", default=str(ROOT / ".run" / "client-profiles"))
    parser.add_argument("--headless", action="store_true",
                        help="无头跑（只给自动化验收用；客户实际使用**不要**加这个）")
    parser.add_argument("--timeout", type=float, default=300.0, help="等扫码的超时秒数")
    parser.add_argument("--verbose", action="store_true", help="同时打印技术细节（排障用）")
    parser.add_argument("--close", action="store_true", help="结束后关掉这个浏览器实例")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv[1:])

    print("首次配置 —— 检查环境、登录 1688")
    print(f"  客户标识：{args.tenant}")
    print(f"  调试端口：{args.port}")
    print(f"  数据目录：{args.profile_root}")
    print("  说明：过程中**不会**替你登录，也不会替你过验证码 —— 需要你做的会明确提示")
    if not args.headless:
        print("  （会弹出一个浏览器窗口，那是正常的：要扫的二维码就在里面）")
    if args.dry_run:
        print("\n--dry-run：什么都还没做。去掉这个参数才会真的开始。")
        return 0

    print()
    in_place = False          # 是否正在「原地更新」同一行
    last: onb.Progress | None = None

    for progress in onb.first_run(
        tenant=args.tenant,
        port=args.port,
        profile_root=args.profile_root,
        headless=args.headless,
        scan_timeout=args.timeout,
    ):
        last = progress

        # 等待扫码时会每几秒来一次 —— **原地更新**，不要刷屏
        if progress.step is onb.Step.WAIT_SCAN and progress.waited > 0:
            print(f"\r· {progress.message}".ljust(72), end="", flush=True)
            in_place = True
            continue

        if in_place:
            print()           # 结束那一行原地更新
            in_place = False

        print(onb.render_progress(progress, verbose=args.verbose))

    if in_place:
        print()
    assert last is not None

    if args.close:
        closed = cb.shutdown(args.port)
        print(f"· 已关闭这个浏览器实例：{'已发送关闭' if closed else '它已经不在了'}")

    if last.ok:
        print("\n好了，可以开始干活了。")
        return 0

    print("\n停在上面那一步了 —— **不是坏了**，是需要人来处理一下上面写的那件事。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
