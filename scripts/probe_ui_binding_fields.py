"""验证 01 面板「平台绑定 / 要写进草稿的字段」这几处新行为。

三件事，都是"填错了很贵、所以工具要帮忙"的具体做法：

  1. **粘整条网址**到「目标草稿编号」→ 自动挑出 draftId，并把 `catId` 补进类目编号；
  2. 地址里带 **`operator=new`**（「修改类目」留下的空白表单页）→ 立刻红字警告，
     而不是让人拿去用；
  3. 长/宽/高/重量填 **小数**（`20.5`）→ 提交时报错拦住。
     以前是**静默丢掉**（构造 field_map 时判 `Number.isInteger` 就跳过），
     用户以为填了、其实没写进去，回执里也没有任何提示。

只做输入与提交校验，不满足必填时提交会被校验拦下（不会真的建任务）。

用法：
    backend/.venv/Scripts/python.exe scripts/probe_ui_binding_fields.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.listing_browser import cdp  # noqa: E402

APP = "http://127.0.0.1:8131/#/listing"
HAS_PAGE = '!!document.querySelector(\'[data-od-id="listing-task-drafts"]\')'

DRAFT_FINDER = ("(() => [...document.querySelectorAll('[aria-label]')]"
                ".find(el => el.getAttribute('aria-label') === '目标草稿编号') || null)()")
CATEGORY_ID_FINDER = ("(() => [...document.querySelectorAll('[aria-label]')]"
                      ".find(el => el.getAttribute('aria-label') === '平台类目编号') || null)()")
LENGTH_FINDER = ("(() => [...document.querySelectorAll('[aria-label]')]"
                 ".find(el => el.getAttribute('aria-label') === '长(cm)') || null)()")

READ_FIELDS = r"""
(() => {
  const pick = (label) => {
    const el = [...document.querySelectorAll('[aria-label]')]
      .find(node => node.getAttribute('aria-label') === label);
    return el ? el.value : null;
  };
  const panel = document.getElementById('listing-upload');
  const notes = panel
    ? [...panel.querySelectorAll('small')].map(el => (el.textContent || '').trim())
        .filter(text => text.includes('编号') || text.includes('operator') || text.includes('正整数'))
    : [];
  return {
    目标草稿编号: pick('目标草稿编号'),
    平台类目编号: pick('平台类目编号'),
    长cm: pick('长(cm)'),
    提示: notes,
  };
})()
"""

PROBLEMS = r"""
(() => {
  const box = [...document.querySelectorAll('div')]
    .find(el => (el.textContent || '').includes('还差这些：'));
  if (!box) return [];
  return [...box.querySelectorAll('li')].map(el => (el.textContent || '').trim());
})()
"""

SUBMIT = ("(() => [...document.querySelectorAll('button')]"
          ".find(b => (b.textContent || '').trim().startsWith('创建资料任务')"
          " || (b.textContent || '').trim() === '提交') || null)()")


def type_into(session, finder: str, text: str) -> None:
    box = cdp.element_center(session, finder)
    session.click(box["x"], box["y"])
    time.sleep(0.3)
    session.type_text(text)      # clear=True：会先全选删除
    time.sleep(0.4)


def main() -> int:
    target = cdp.open_tab(9222, APP)
    session = cdp.CdpSession(target["webSocketDebuggerUrl"], timeout=20.0)
    try:
        session.auto_accept_dialogs()
        deadline = time.time() + 45
        while time.time() < deadline:
            try:
                if session.evaluate(HAS_PAGE):
                    break
            except cdp.CdpError:
                pass
            time.sleep(1.0)
        else:
            print("45 秒内上架准备页没渲染出来")
            return 3
        for _ in range(20):
            if session.evaluate("(() => { const b = document.getElementById('listing-upload-toggle');"
                                " if (!b || b.getAttribute('aria-expanded') === 'true') return true;"
                                " b.click(); return false; })()"):
                break
            time.sleep(0.5)
        time.sleep(1.0)
        session.send("Page.bringToFront", timeout=8)

        results: dict = {}

        print("=== 1. 粘一条正常草稿网址 ===")
        normal_url = ("https://offer-new.1688.com/industry/publish.htm?spm=a28888.cat-selection"
                      "&catId=1033008&draftId=6aa66093e4b0b49e2e8873c4&industryCategoryId=7997")
        type_into(session, DRAFT_FINDER, normal_url)
        # 失焦：点一下页面上别处
        session.click(600, 120)
        time.sleep(0.8)
        results["normal_url"] = session.evaluate(READ_FIELDS)
        print(json.dumps(results["normal_url"], ensure_ascii=False, indent=2))

        print()
        print("=== 2. 粘一条带 operator=new 的地址 ===")
        bad_url = ("https://offer-new.1688.com/industry/publish.htm?catId=1033008"
                   "&draftId=6aa66093e4b0b49e2e8873c4&operator=new")
        type_into(session, DRAFT_FINDER, bad_url)
        session.click(600, 120)
        time.sleep(0.8)
        results["bad_url"] = session.evaluate(READ_FIELDS)
        print(json.dumps(results["bad_url"], ensure_ascii=False, indent=2))

        print()
        print("=== 3. 长(cm) 填小数 20.5 之后提交 ===")
        type_into(session, LENGTH_FINDER, "20.5")
        # 判"在不在"必须包 `!!`：直接求值会返回 DOM 节点，序列化不了
        # （这条护栏上次就在这儿把我拦下了，报的话很清楚）
        if not session.evaluate(f"(() => !!({SUBMIT}))()"):
            print("找不到提交按钮，跳过")
        else:
            box = cdp.element_center(session, SUBMIT)
            session.click(box["x"], box["y"])
            time.sleep(1.5)
            problems = session.evaluate(PROBLEMS) or []
            results["problems"] = problems
            hit = [item for item in problems if '正整数' in item]
            print(f"校验提示 {len(problems)} 条，其中提到正整数的 {len(hit)} 条：")
            for item in hit:
                print("  -", item)

        out = PROJECT_ROOT / "artifacts" / "ui-binding-fields-probe.json"
        out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print()
        print(f"原始读数已写入 {out}")
        return 0
    finally:
        session.close()
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:9222/json/close/{target['id']}", timeout=8):
                pass
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())
