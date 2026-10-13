"""真机验证：界面上「读可选值」这条路。

点一下按钮 → `/api/listing-browser/draft-attribute-options` → 执行器逐个点开下拉读候选
→ 界面把控件换成真下拉。验证重点是**真的读到了平台的候选值**。
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

WORKBENCH = Path(__file__).resolve().parents[1]
PY = WORKBENCH / "backend" / ".venv" / "Scripts" / "python.exe"
PROBE = WORKBENCH / "scripts" / "probe_novice_e2e.py"


def run(kind: str, text: str) -> str:
    result = subprocess.run(
        [str(PY), str(PROBE), kind, text],
        cwd=WORKBENCH, capture_output=True, text=True, encoding="utf-8", timeout=300,
    )
    return (result.stdout or result.stderr or "").strip()


STATE = r"""
(() => {
  const block = document.querySelector('.listing-attributes');
  if (!block) return 'NF';
  const controls = [...block.querySelectorAll('[aria-label^="类目属性"]')].map((el) => ({
    name: el.getAttribute('aria-label').replace('类目属性 ', ''),
    tag: el.tagName,
    options: el.tagName === 'SELECT'
      ? [...el.options].map((o) => o.value).filter(Boolean).slice(0, 6)
      : (el.list ? [...(document.getElementById(el.list) || {options: []}).options]
          .map((o) => o.value).slice(0, 6) : []),
  }));
  const notes = [...block.querySelectorAll('small')]
    .map((s) => s.innerText.trim())
    .filter((t) => /候选|读到|读不到/.test(t));
  return JSON.stringify({controls, notes}, null, 1);
})()
"""


def main() -> None:
    print("点按钮:", run("click", "读可选值（会逐个点开下拉）"))
    for wait in (10, 20, 35, 55, 80):
        time.sleep(wait if wait == 10 else 8)
        state = run("js", STATE)
        if '"tag":"SELECT"' in state or '否' in state:
            print(f"+{wait}s 已读到候选：")
            print(state)
            return
    print("超时，最后状态：", run("js", STATE))


if __name__ == "__main__":
    main()
