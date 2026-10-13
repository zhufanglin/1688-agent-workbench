# -*- coding: utf-8 -*-
"""新手视角端到端联调探针：驱动真 Chrome 打开本机上架准备页并逐步交互。

用法：
  python scripts/probe_novice_e2e.py open          # 新开一页并截图 + 文本快照
  python scripts/probe_novice_e2e.py dump          # 打印当前页可见文本
  python scripts/probe_novice_e2e.py js "<expr>"   # 在页面里执行表达式
  python scripts/probe_novice_e2e.py shot <name>   # 截图存到 artifacts/
  python scripts/probe_novice_e2e.py close         # 关掉自己开的那一页
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.listing_browser import cdp as C  # noqa: E402

PORT = 9222
APP = "http://127.0.0.1:8131/"
MARK = "127.0.0.1:8131"
STATE = ROOT / ".run" / "novice-e2e-target.json"
ART = ROOT / "artifacts" / "novice-e2e"

# 把每个可交互控件和它最近的可见文案配对，看清"这一格到底要填什么"。
FORM_JS = r"""(() => {
  const labelOf = (el) => {
    if (el.id) {
      const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
      if (l) return l.innerText.trim();
    }
    const wrap = el.closest('label');
    if (wrap) return wrap.innerText.trim();
    const box = el.closest('div,section,li');
    if (box) {
      const own = Array.from(box.querySelectorAll('label,legend,span,b,strong'))
        .map(n => (n.innerText || '').trim())
        .filter(t => t && t.length < 60);
      if (own.length) return own.slice(-1)[0];
    }
    return '';
  };
  return Array.from(document.querySelectorAll('input,select,textarea,button'))
    .map((e, i) => ({
      i,
      tag: e.tagName.toLowerCase(),
      type: e.type || '',
      label: labelOf(e).replace(/\s+/g, ' ').slice(0, 40),
      ph: e.placeholder || '',
      val: (e.value || '').slice(0, 30),
      dis: e.disabled === true,
      vis: e.offsetParent !== null,
    }))
    .filter(x => x.vis || x.tag === 'input');
})()"""


def page_target() -> dict:
    for t in C.list_targets(PORT):
        if t.get("type") == "page" and MARK in t.get("url", ""):
            return t
    raise SystemExit("没有找到本机上架页（先跑 open）")


def session() -> C.CdpSession:
    t = page_target()
    return C.CdpSession(t["webSocketDebuggerUrl"], timeout=30.0)


def js(expression: str):
    s = session()
    try:
        return s.evaluate(expression)
    finally:
        s.close()


def cmd_open(url: str = APP) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    before = {t["id"] for t in C.list_targets(PORT) if t.get("type") == "page"}
    t = C.open_tab(PORT, url)
    STATE.write_text(json.dumps({"id": t["id"], "url": url}, ensure_ascii=False),
                     encoding="utf-8")
    after = {x["id"] for x in C.list_targets(PORT) if x.get("type") == "page"}
    print("新开页:", sorted(after - before))
    time.sleep(3)
    print("URL  :", js("location.href"))
    print("TITLE:", js("document.title"))


def cmd_dump() -> None:
    text = js("document.body.innerText")
    print(text)


def cmd_jsa(expression: str) -> None:
    s = session()
    try:
        out = s.evaluate(expression, await_promise=True, timeout=60.0)
    finally:
        s.close()
    print(json.dumps(out, ensure_ascii=False, indent=1)
          if not isinstance(out, str) else out)


def cmd_upload(selector: str, files: list[str]) -> None:
    s = session()
    try:
        s.send("DOM.enable")
        doc = s.send("DOM.getDocument", {"depth": -1, "pierce": True})
        q = s.send("DOM.querySelector", {"nodeId": doc["root"]["nodeId"],
                                         "selector": selector})
        node = q.get("nodeId") or 0
        if not node:
            print("找不到", selector)
            return
        obj = s.send("DOM.resolveNode", {"nodeId": node})
        s.set_file_input(obj["object"]["objectId"], files)
        print(f"已塞入 {len(files)} 个文件 -> {selector}")
    finally:
        s.close()
    time.sleep(4)


def cmd_fill(selector: str, text: str) -> None:
    """用原生 setter 写值再派发 input/change，React 才认。"""
    out = js(f"""(() => {{
  const el = document.querySelector({json.dumps(selector)});
  if (!el) return 'NOT_FOUND';
  const proto = el.tagName === 'SELECT' ? HTMLSelectElement.prototype
    : el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
    : HTMLInputElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
  el.focus();
  setter.call(el, {json.dumps(text)});
  el.dispatchEvent(new Event('input', {{bubbles: true}}));
  el.dispatchEvent(new Event('change', {{bubbles: true}}));
  el.blur();
  return 'OK: ' + el.value;
}})()""")
    print(out)
    time.sleep(0.6)


def cmd_reload() -> None:
    """用 Page.navigate 重新加载：不要在 evaluate 里调 location.reload()，
    页面卸载会让 evaluate 永远等不到回包（会假超时）。"""
    s = session()
    try:
        # Page.navigate 到同一个带 hash 的地址不会真的重载（同文档导航），
        # 必须用 Page.reload。
        s.send("Page.reload", {"ignoreCache": True})
    except Exception as error:  # noqa: BLE001
        print("reload 返回异常（通常可忽略）:", error)
    finally:
        try:
            s.close()
        except Exception:  # noqa: BLE001
            pass
    time.sleep(4)
    print("URL:", js("location.href"))


def cmd_typereal(index: int, text: str) -> None:
    """真键盘：点进输入框 → Ctrl+A → 插入文本 → Tab 失焦。

    用真事件而不是直接改 value，才能验证 onBlur 那类只在真实交互里触发的逻辑。
    """
    s = session()
    try:
        s.send("DOM.enable")
        doc = s.send("DOM.getDocument", {"depth": -1, "pierce": True})
        finder = ("Array.from(document.querySelectorAll('input,select,textarea'))"
                  f"[{index}]")
        q = s.send("DOM.performSearch", {"query": ""}) if False else None
        del q
        expr = (f"(() => {{ const el = {finder}; if(!el) return null;"
                " el.scrollIntoView({block: 'center'});"
                " const r = el.getBoundingClientRect();"
                " return {x: r.x + r.width/2, y: r.y + r.height/2}; })()")
        box = s.evaluate(expr)
        if not box:
            print("找不到第", index, "个控件")
            return
        s.click(box["x"], box["y"])
        time.sleep(0.3)
        # Ctrl+A 全选
        for kind in ("rawKeyDown", "keyUp"):
            s.send("Input.dispatchKeyEvent", {
                "type": kind, "modifiers": 2, "key": "a", "code": "KeyA",
                "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65,
            })
        time.sleep(0.2)
        s.send("Input.insertText", {"text": text})
        time.sleep(0.3)
        for kind in ("rawKeyDown", "keyUp"):
            s.send("Input.dispatchKeyEvent", {
                "type": kind, "key": "Tab", "code": "Tab",
                "windowsVirtualKeyCode": 9, "nativeVirtualKeyCode": 9,
            })
        time.sleep(0.6)
        print("第", index, "个控件真实输入完成：",
              s.evaluate(f"(() => {{ const el = {finder}; return el ? el.value : 'NF'; }})()"))
    finally:
        s.close()


def cmd_filln(index: int, text: str) -> None:
    """用原生 setter 写值再派发 input/change，最后真的失焦，React 才认。

    坑：`el.blur()` 只在元素**真的被聚焦**时才会派发 blur/focusout。
    页面不在前台时 `el.focus()` 可能不生效，于是 onBlur 逻辑（例如单价补两位小数）
    静默不跑 —— 会让人误判成"功能坏了"。所以这里先核实 activeElement。
    """
    finder = f"Array.from(document.querySelectorAll('input,select,textarea'))[{index}]"
    focused = js(f"""(() => {{
  const el = {finder};
  if (!el) return 'NOT_FOUND';
  el.scrollIntoView({{block: 'center'}});
  el.focus();
  return el === document.activeElement ? 'FOCUSED' : 'FOCUS_FAILED';
}})()""")
    if focused == 'NOT_FOUND':
        print(f"[{index}] NOT_FOUND")
        return
    js(f"""(() => {{
  const el = {finder};
  const proto = el.tagName === 'SELECT' ? HTMLSelectElement.prototype
    : el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
    : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, {json.dumps(text)});
  el.dispatchEvent(new Event('input', {{bubbles: true}}));
  el.dispatchEvent(new Event('change', {{bubbles: true}}));
  return 'ok';
}})()""")
    js(f"(() => {{ const el = {finder}; el.blur(); return 'ok'; }})()")
    time.sleep(0.7)
    print(f"[{index}] {focused} ->", js(f"(() => {{ const el = {finder}; return el ? el.value : 'NF'; }})()"))


def cmd_check(index: int) -> None:
    out = js(f"""(() => {{
  const el = Array.from(document.querySelectorAll('input,select,textarea'))[{index}];
  if (!el) return 'NOT_FOUND';
  el.click();
  return 'CHECKED=' + el.checked;
}})()""")
    print(f"[{index}]", out)
    time.sleep(0.5)


def cmd_fillby(label: str, text: str) -> None:
    """按"最近的上层文案"定位控件再填 —— 下标会随重渲染漂移，文案不会。"""
    finder = (f"(() => {{ const all = Array.from(document.querySelectorAll('input,select,textarea'));"
              f" const hit = all.filter((el) => {{ let p = el.parentElement, lab = '';"
              f" for (let k = 0; k < 3 && p; k++) {{ const t = (p.innerText || '').trim();"
              f" if (t) {{ lab = t.split('\\n')[0]; break; }} p = p.parentElement; }}"
              f" return lab.indexOf({json.dumps(label)}) >= 0; }});"
              f" return hit.length; }})()")
    n = js(finder)
    if not n:
        print(f"没找到标签含「{label}」的控件")
        return
    js(f"""(() => {{
  const all = Array.from(document.querySelectorAll('input,select,textarea'));
  const hit = all.filter((el) => {{ let p = el.parentElement, lab = '';
    for (let k = 0; k < 3 && p; k++) {{ const t = (p.innerText || '').trim();
      if (t) {{ lab = t.split('\\n')[0]; break; }} p = p.parentElement; }}
    return lab.indexOf({json.dumps(label)}) >= 0; }});
  const el = hit[0];
  el.scrollIntoView({{ block: 'center' }});
  el.focus();
  const proto = el.tagName === 'SELECT' ? HTMLSelectElement.prototype
    : el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
    : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, {json.dumps(text)});
  el.dispatchEvent(new Event('input', {{ bubbles: true }}));
  el.dispatchEvent(new Event('change', {{ bubbles: true }}));
  el.blur();
  return 'ok';
}})()""")
    time.sleep(0.7)
    print(f"「{label}」(候选 {n} 个) ->", js(finder.replace("return hit.length", "return hit[0] ? hit[0].value : 'NF'")))


def cmd_shot(name: str) -> None:
    ART.mkdir(parents=True, exist_ok=True)
    s = session()
    try:
        data = s.screenshot()
    finally:
        s.close()
    out = ART / f"{name}.png"
    out.write_bytes(data)
    print("saved:", out, len(data), "bytes")


def cmd_close() -> None:
    if not STATE.exists():
        print("没有记录自己开的页")
        return
    info = json.loads(STATE.read_text(encoding="utf-8"))
    tid = info["id"]
    s = session()
    try:
        s.auto_accept_dialogs(True)
        s.send("Page.enable")
        s.send("Page.close")
    except Exception as error:  # noqa: BLE001
        print("close 出错:", error)
    finally:
        try:
            s.close()
        except Exception:  # noqa: BLE001
            pass
    time.sleep(1)
    left = [t for t in C.list_targets(PORT) if t.get("id") == tid]
    print("已关闭" if not left else "仍在（未关掉）", tid)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    action = sys.argv[1]
    if action == "open":
        cmd_open(sys.argv[2] if len(sys.argv) > 2 else APP)
    elif action == "dump":
        cmd_dump()
    elif action == "js":
        out = js(sys.argv[2])
        print(json.dumps(out, ensure_ascii=False, indent=2)
              if not isinstance(out, str) else out)
    elif action == "click":
        text = sys.argv[2]
        out = js(f"""(() => {{
  const all = Array.from(document.querySelectorAll('button,a,summary,label'));
  const hit = all.filter(n => (n.innerText||'').trim() === {json.dumps(text)});
  const pool = hit.length ? hit
    : all.filter(n => (n.innerText||'').includes({json.dumps(text)}));
  if (!pool.length) return 'NOT_FOUND';
  const el = pool[pool.length - 1];
  el.scrollIntoView({{block: 'center'}});
  el.click();
  return 'CLICKED: ' + (el.innerText||'').trim().slice(0, 40);
}})()""")
        print(out)
        time.sleep(1.5)
    elif action == "form":
        print(json.dumps(js(FORM_JS), ensure_ascii=False, indent=1))
    elif action == "section":
        text = js(f"""(() => {{
  const nodes = Array.from(document.querySelectorAll('section, [data-od-id], .panel, .card'));
  const hit = nodes.filter(n => (n.innerText||'').includes({json.dumps(sys.argv[2])}));
  return hit.length ? hit[0].innerText : '(未找到)';
}})()""")
        print(text)
    elif action == "jsa":
        cmd_jsa(sys.argv[2])
    elif action == "upload":
        cmd_upload(sys.argv[2], sys.argv[3:])
    elif action == "fillby":
        cmd_fillby(sys.argv[2], sys.argv[3])
    elif action == "typereal":
        cmd_typereal(int(sys.argv[2]), sys.argv[3])
    elif action == "reload":
        cmd_reload()
    elif action == "filln":
        cmd_filln(int(sys.argv[2]), sys.argv[3])
    elif action == "check":
        cmd_check(int(sys.argv[2]))
    elif action == "fill":
        cmd_fill(sys.argv[2], sys.argv[3])
    elif action == "nav":
        # 不要带 location.reload()：页面卸载会让 evaluate 永远等不到回包。
        # 改 hash 本身就会触发 React 的 hashchange 重渲染。
        route = sys.argv[2]
        js(f"location.hash = {json.dumps(route)}; 'ok'")
        time.sleep(2.5)
        print("URL  :", js("location.href"))
    elif action == "shot":
        cmd_shot(sys.argv[2] if len(sys.argv) > 2 else "shot")
    elif action == "close":
        cmd_close()
    else:
        raise SystemExit(f"未知动作 {action}")


if __name__ == "__main__":
    main()
