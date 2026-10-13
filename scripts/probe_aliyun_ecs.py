"""只读侦察阿里云 ECS 控制台的实例详情页。

**只做三件事：打开一个自己的标签页、读页面上的字、关掉自己那一个。**
不点任何按钮、不改任何设置、不碰别的标签页 —— 这是"看一眼实例信息"，
不是"操作云资源"。用完必须确认只剩原来那些页。

用法：
    python scripts/probe_aliyun_ecs.py
"""
from __future__ import annotations

import base64
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

URL = ("https://ecs.console.aliyun.com/server/i-7xvgduhoh1tminoks0zt/detail"
       "?regionId=cn-guangzhou")


def parse_args() -> tuple[str, str]:
    """允许换成别的控制台页（安全组、备案…）—— 同一套"只读、只关自己那一个页"的做法。"""
    import argparse

    parser = argparse.ArgumentParser(description="只读侦察阿里云控制台页面")
    parser.add_argument("url", nargs="?", default=URL, help="要读的控制台地址")
    parser.add_argument("--name", default="aliyun-ecs-detail",
                        help="截图与正文的文件名前缀")
    parser.add_argument("--click", default=None,
                        help="读之前先点一下文本正好等于这个值的元素（用于进详情页）。"
                             "**只用于导航，别拿它去点任何提交/删除/购买按钮。**")
    args = parser.parse_args()
    return args.url, args.name, args.click


# 按**文本完全相等**找可点元素。不用选择器：控制台是 React 单页，
# class 名是构建产物，随时会变；而按钮上的字相对稳定。
CLICK_BY_TEXT = """
(() => {
  const wanted = %s;
  const norm = t => (t || '').replace(/\\s+/g, '');
  const nodes = [...document.querySelectorAll('a,button,span,div,li')];
  const hit = nodes.find(el => norm(el.textContent) === norm(wanted)
                               && el.getBoundingClientRect().width > 0);
  if (!hit) return null;
  const r = hit.getBoundingClientRect();
  return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2),
          tag: hit.tagName, cls: String(hit.className || '').slice(0, 80)};
})()
"""


# 从可见文本里挑出我们真正要的字段。控制台是 React 单页应用，
# 结构会改版，但"标签 + 值"这段文本相对稳定 —— 所以按文本找，不按选择器找。
READ_PAGE = """
(() => {
  const norm = t => (t || '').replace(/\\s+/g, ' ').trim();
  const body = norm(document.body ? document.body.innerText : '');
  return {
    title: norm(document.title),
    href: (location.href || '').slice(0, 220),
    looksLoggedOut: /account\\.alibabacloud\\.com|passport\\.aliyun\\.com/.test(location.href || ''),
    len: body.length,
    text: body.slice(0, 6000),
  };
})()
"""


def open_read_close(url: str, name: str, click_text: str | None = None,
                    port: int = 9222) -> dict:
    before = {item["id"] for item in cdp.list_targets(port) if item.get("type") == "page"}
    print(f"打开前有 {len(before)} 个标签页")

    target = cdp.open_tab(port, url)
    mine = target["id"]
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=25.0)
    session.auto_accept_dialogs()
    try:
        session.send("Page.bringToFront", timeout=8)
    except cdp.CdpError:
        pass

    info: dict = {}
    try:
        # 单页应用醒得慢：先等 readyState。**但 readyState=complete 不等于内容渲染完了** ——
        # 实测第一次读只拿到 132 字的导航壳（"概览/事件/标签/…"），实例信息一个字没有。
        # 所以这里改成等"正文里真的出现实例编号或字段名"，而不是等一个状态位。
        for _ in range(40):
            try:
                if session.evaluate("document.readyState === 'complete'"):
                    break
            except cdp.CdpError:
                pass
            time.sleep(1)
        for _ in range(45):
            probe = session.evaluate("""
            (() => {
              const norm = t => (t || '').replace(/\\s+/g, ' ');
              const body = norm(document.body ? document.body.innerText : '');
              return {len: body.length,
                      hasId: body.includes('i-7xvgduhoh1tminoks0zt'),
                      hasSpec: body.includes('实例规格') || body.includes('ecs.')};
            })()
            """) or {}
            if probe.get("hasId") or probe.get("hasSpec"):
                break
            time.sleep(2)
        # 懒加载的模块在滚动后才渲染，所以先滚一遍再读。
        session.evaluate("(() => { window.scrollTo(0, document.body.scrollHeight); return true; })()")
        time.sleep(3)
        session.evaluate("(() => { window.scrollTo(0, 0); return true; })()")
        time.sleep(2)

        if click_text:
            # 用**真实鼠标**点：控制台也是 React，JS 的 el.click() 有时不触发路由。
            box = session.evaluate(CLICK_BY_TEXT % json.dumps(click_text))
            if box:
                session.click(box["x"], box["y"])
                print(f"点了「{click_text}」（{box['tag']}），等它导航…")
                for _ in range(25):
                    try:
                        session.evaluate("document.readyState === 'complete'")
                    except cdp.CdpError:
                        pass
                    time.sleep(1.5)
                time.sleep(4)
            else:
                print(f"**没找到「{click_text}」这个可点元素**")

        frames = session.evaluate(
            "document.querySelectorAll('iframe').length") or 0
        print(f"页面里的 iframe 数：{frames}")
        info = session.evaluate(READ_PAGE) or {}
        shot = session.send("Page.captureScreenshot", {"format": "png"})
        out = ROOT / "artifacts" / f"{name}.png"
        out.write_bytes(base64.b64decode(shot["data"]))
        print(f"截图 {out}")
    finally:
        session.close()
        close_only(port, mine)

    after = {item["id"] for item in cdp.list_targets(port) if item.get("type") == "page"}
    leaked = after - before
    print(f"关闭后剩 {len(after)} 个标签页；我这次泄漏的页：{len(leaked)}")
    for item in cdp.list_targets(port):
        if item.get("type") == "page":
            print("   ", item["id"][:8], "|", (item.get("url") or "")[:92])
    return info


def close_only(port: int, target_id: str) -> None:
    """只关指定的那一个页。**不要**按 URL 规则批量关 —— 别的作业可能正用着它们。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/close/{target_id}",
                                    timeout=8):
            pass
    except Exception:  # noqa: BLE001
        pass
    time.sleep(1.5)


def extract(text: str) -> dict:
    """从整页文本里挑关键字段。挑不到就如实说挑不到，不猜。"""
    wanted = {
        "地域": ["地域", "Region"],
        "可用区": ["可用区", "可用区 ID"],
        "实例规格": ["实例规格", "实例类型"],
        "镜像": ["镜像", "操作系统"],
        "公网 IP": ["公网 IP", "弹性公网 IP", "IP 地址"],
        "私网 IP": ["私网 IP", "主私网 IP"],
        "带宽": ["带宽", "带宽计费"],
        "安全组": ["安全组"],
        "系统盘": ["系统盘"],
        "到期时间": ["到期时间", "付费方式"],
        "状态": ["状态", "运行中"],
    }
    found: dict[str, str] = {}
    for key, anchors in wanted.items():
        for anchor in anchors:
            index = text.find(anchor)
            if index >= 0:
                found[key] = text[index:index + 90]
                break
    return found


def main() -> int:
    url, name, click_text = parse_args()
    info = open_read_close(url, name, click_text)
    print()
    print("标题 :", info.get("title"))
    print("地址 :", info.get("href"))
    if info.get("looksLoggedOut"):
        print("**还是登录页 —— 登录态没生效**")
        return 1
    text = info.get("text") or ""
    print(f"正文字数：{info.get('len')}")
    print()
    print("=== 挑到的字段 ===")
    for key, value in extract(text).items():
        print(f"  {key}: {value}")
    print()
    print("=== 正文前 3000 字（原文，供人工核对）===")
    print(text[:3000])
    (ROOT / "artifacts" / f"{name}.txt").write_text(text, encoding="utf-8")
    print()
    print(f"正文已存 artifacts/{name}.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
