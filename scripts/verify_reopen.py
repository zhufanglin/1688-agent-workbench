"""Reopen the draft in a fresh tab and dump every field we touched.

Proves persistence: what the page shows after a cold reload is what 1688 stored.
"""
import json
import sys
import time

sys.path.insert(0, ".")
from cdp_browser import B, browser_ws  # noqa: E402
from cdp_client import CDP, targets  # noqa: E402

DRAFT = "https://offer-new.1688.com/popular/publish.htm?draftId=6aa66093e4b0b49e2e8873c4"

REPORT = r"""
(() => {
  const vis = e => e && e.offsetParent;
  const txt = e => (e.textContent || '').replace(/\s+/g, ' ').trim();
  const selVal = labelText => {
    const lab = [...document.querySelectorAll('*')].find(e => e.children.length === 0
      && e.offsetParent && new RegExp('^\\*?' + labelText + '$').test(txt(e)));
    if (!lab) return 'LABEL-NOT-FOUND';
    let box = lab.parentElement;
    for (let i = 0; i < 4 && box; i++) {
      const sel = box.querySelector('.ant-select-selection-item, .ant-select-selection-placeholder');
      if (sel) return txt(sel);
      box = box.parentElement;
    }
    return 'SELECT-NOT-FOUND';
  };

  // 主图: filled slots carry a 删除 label
  const slots = [...document.querySelectorAll('.module-picture-cover-wrapper')];
  const mainImgs = slots.filter(s => s.querySelector('img') && vis(s))
    .map(s => ({ tag: txt(s).slice(0, 20), src: (s.querySelector('img').src || '').slice(-38) }));

  // 标题
  const titleInp = [...document.querySelectorAll('input,textarea')]
    .find(i => (i.placeholder || '').includes('标题') && i.value);

  // 销售信息行
  const skuRow = [...document.querySelectorAll('tr')]
    .filter(tr => tr.textContent.includes('青绿色') && tr.querySelectorAll('input').length === 3)[0];
  // 件重尺行
  const dimRow = [...document.querySelectorAll('tr')]
    .filter(tr => tr.textContent.includes('青绿色') && tr.querySelectorAll('input').length === 4)[0];

  return {
    title: titleInp ? titleInp.value.slice(0, 60) : 'NOT-FOUND',
    mainImageCount: mainImgs.length,
    mainImages: mainImgs.slice(0, 6),
    colorSpec: ([...document.querySelectorAll('input')]
      .find(i => i.placeholder === '请输入或选择颜色') || {}).value || null,
    heightSpec: ([...document.querySelectorAll('input')]
      .find(i => i.placeholder === '请输入高度') || {}).value || null,
    skuRow: skuRow ? [...skuRow.querySelectorAll('input')].map(i => i.value) : null,
    dims: dimRow ? [...dimRow.querySelectorAll('input')].map(i => i.value) : null,
    shipAddress: selVal('发货地址'),
    freightMode: selVal('运费'),
    deliveryTime: selVal('发货时间'),
    errors: [...new Set([...document.querySelectorAll('*')]
      .filter(e => e.children.length === 0 && e.offsetParent
                   && /必填|不能为空/.test(e.textContent) && txt(e).length < 40)
      .map(txt))],
  };
})()
"""

b = B(browser_ws())
tid = b.send("Target.createTarget", {"url": DRAFT})["targetId"]
print("new tab:", tid[:12])
time.sleep(9)

t = next(x for x in targets() if x["id"] == tid)
c = CDP(t["webSocketDebuggerUrl"], timeout=40)
c.send("Runtime.enable")
print(json.dumps(c.eval(REPORT), ensure_ascii=False, indent=1))
c.close()
