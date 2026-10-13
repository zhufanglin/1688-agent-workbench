"""真机验收前的一次性界面准备：把 03 切到「新建草稿」并勾上两个必勾项。

写成脚本而不是一长串 shell：中文 + 嵌套引号的内联 JS 在 bash 里会被截断，
上面已经吃过一次亏（命令被截成半句，报 unexpected EOF）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

WORKBENCH = Path(__file__).resolve().parents[1]
PY = WORKBENCH / "backend" / ".venv" / "Scripts" / "python.exe"
PROBE = WORKBENCH / "scripts" / "probe_novice_e2e.py"


def run(code: str) -> str:
    result = subprocess.run(
        [str(PY), str(PROBE), "js", code],
        cwd=WORKBENCH, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    return (result.stdout or result.stderr or "").strip()


PREPARE = r"""
(() => {
  const wantNew = %s;
  const pick = (label) => document.querySelector('input[aria-label="' + label + '"]');
  let newer = null;
  if (wantNew) {
    newer = pick('新建一条草稿');
    if (newer && !newer.checked) newer.click();
  }
  const boxes = [];
  [...document.querySelectorAll('input[type=checkbox]')].forEach((box) => {
    const text = box.parentElement ? box.parentElement.innerText.trim() : '';
    if (/保存草稿|我已确认/.test(text)) {
      if (!box.checked) box.click();
      boxes.push(text.slice(0, 18) + '=' + box.checked);
    }
  });
  const draftInput = document.querySelector('input[aria-label="目标草稿编号"]');
  return JSON.stringify({
    want_new: wantNew,
    new_draft: newer ? newer.checked : '(未切换)',
    draft_input: draftInput ? draftInput.value : '(输入框不在，说明不是"写入已有草稿"模式)',
    boxes,
  });
})()
"""

STATE = r"""
(() => {
  const btn = [...document.querySelectorAll('button')]
    .find((b) => /申请执行/.test(b.innerText));
  const block = document.querySelector('.listing-attributes');
  const open = block ? block.open : null;
  if (block && !block.open) block.open = true;
  const labels = block
    ? [...block.querySelectorAll('[aria-label^="类目属性"]')]
        .slice(0, 6).map((el) => el.getAttribute('aria-label') + '=' + el.value)
    : [];
  return JSON.stringify({apply_disabled: btn ? btn.disabled : 'NF',
                         attr_block: block ? true : false, was_open: open,
                         first_controls: labels});
})()
"""

# 填"这张草稿页上确实有"的项，验证写入链路真的能成。
# 用「是否进口」+「加工定制」：它们在草稿页上都是下拉，值是这两个事实的声明。
FILL_ATTRIBUTES = r"""
(() => {
  const setValue = (label, value) => {
    const el = document.querySelector('[aria-label="类目属性 ' + label + '"]');
    if (!el) return '(控件不在)';
    const proto = el.tagName === 'SELECT'
      ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
    el.dispatchEvent(new Event(el.tagName === 'SELECT' ? 'change' : 'input',
                               {bubbles: true}));
    return el.value;
  };
  return JSON.stringify({
    '是否进口': setValue('是否进口', '否'),
    '加工定制': setValue('加工定制', '是'),
  });
})()
"""


def main() -> None:
    # 默认按"新建草稿"准备；传 existing 则保持"写入已有草稿"不动。
    want_new = "true" if (len(sys.argv) < 2 or sys.argv[1] != "existing") else "false"
    print("准备:", run(PREPARE % want_new))
    print("按钮:", run(STATE))
    if "attributes" in sys.argv:
        print("填属性:", run(FILL_ATTRIBUTES))
        print("复看:", run(STATE))


if __name__ == "__main__":
    main()
