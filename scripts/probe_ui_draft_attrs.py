"""真机验证：界面上的「读这张草稿页上的属性」按钮。

验证的是这条链路：界面按钮 → `/api/listing-browser/draft-attributes`
→ 执行器接管草稿页 → 读出**那张页面上实际有的属性** → 界面改用它渲染。
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

WORKBENCH = Path(__file__).resolve().parents[1]
PY = WORKBENCH / "backend" / ".venv" / "Scripts" / "python.exe"
PROBE = WORKBENCH / "scripts" / "probe_novice_e2e.py"


def js(code: str) -> str:
    result = subprocess.run(
        [str(PY), str(PROBE), "js", code],
        cwd=WORKBENCH, capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    return (result.stdout or result.stderr or "").strip()


def click(text: str) -> str:
    result = subprocess.run(
        [str(PY), str(PROBE), "click", text],
        cwd=WORKBENCH, capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    return (result.stdout or result.stderr or "").strip()


OPEN_BLOCK = r"""
(() => {
  const block = document.querySelector('.listing-attributes');
  if (!block) return 'NF';
  if (!block.open) block.open = true;
  const btn = [...block.querySelectorAll('button')]
    .find((b) => /读这张草稿页上的属性|重新读这张草稿页/.test(b.innerText));
  return JSON.stringify({has_block: true, button: btn ? btn.innerText.trim() : 'NF'});
})()
"""

READ_BACK = r"""
(() => {
  const block = document.querySelector('.listing-attributes');
  if (!block) return 'NF';
  return JSON.stringify({
    summary: block.querySelector('summary') ? block.querySelector('summary').innerText.trim() : '',
    controls: [...block.querySelectorAll('[aria-label^="类目属性"]')]
      .map((el) => el.getAttribute('aria-label').replace('类目属性 ', '')),
    notes: [...block.querySelectorAll('small')].map((s) => s.innerText.trim()).slice(0, 3),
  });
})()
"""


def main() -> None:
    print("展开区块:", js(OPEN_BLOCK))
    print("点按钮:", click("读这张草稿页上的属性"))
    for wait in (5, 12, 25, 40):
        time.sleep(wait if wait == 5 else 5)
        state = js(READ_BACK)
        print(f"  +{wait}s:", state)
        if '"controls":[' in state and '是否进口' in state:
            print("  → 已按页面的属性渲染")
            return
    print("超时未出现页面属性")


if __name__ == "__main__":
    main()
