"""给**已构建的** dist/index.html 注入 crypto.randomUUID 的 polyfill（幂等）。

## 为什么需要

`crypto.randomUUID` **只在安全上下文里存在**（`https:`、`http://localhost`、`file:`）。
演示与交付走的是 `http://<公网IP>:8080` —— 那里它是 `undefined`，调用当场抛 `TypeError`。

而调用点多数落在 `async` 函数里、又没有 `catch`，所以异常变成没人接的 Promise 拒绝：
**界面上一个字都不显示**，表现成"点了按钮一点反应都没有"。
2026-09-16 在 01「选择照片」上就这么栽的 —— 点完选图缩略图不出现，
服务器上 `POST /api/files` 计数为 0（请求根本没发出去）。

本机开发用 `http://127.0.0.1:8131`，而 localhost **算**安全上下文，
所以这个问题在本机**永远复现不出来**，只在上线后炸。

## 源码层面已修

`src/utils/uid.js` 里的 `newId()` 已替换掉全部 6 处无防护调用。
重新构建后本脚本就是多余的。但它对**已经构建好的那份 bundle** 有效，
且在**不重建 dist** 的前提下就能修好线上 —— 演示前用它比重新构建安全得多。

## 用法

    python patch_randomuuid_polyfill.py /opt/1688-agent/dist/index.html

幂等：已经注入过就直接跳过。首次注入前会留一份 `index.html.bak`。
"""
from __future__ import annotations

import sys
from pathlib import Path

MARKER = "defineProperty(c, 'randomUUID'"

SNIPPET = """    <!-- crypto.randomUUID 只在安全上下文里存在；http://<公网IP> 上会抛 TypeError，
         且调用点多数在 async 里无 catch → 表现为「点了没反应」。
         这是给已构建 bundle 的兜底 polyfill。getRandomValues 在非安全上下文可用。 -->
    <script>
      (function () {
        var c = self.crypto;
        if (!c || typeof c.randomUUID === 'function') return;
        var make = function () {
          var i, h = '';
          if (typeof c.getRandomValues === 'function') {
            var b = new Uint8Array(16);
            c.getRandomValues(b);
            b[6] = (b[6] & 15) | 64;
            b[8] = (b[8] & 63) | 128;
            for (i = 0; i < 16; i++) h += (b[i] + 256).toString(16).slice(1);
          } else {
            for (i = 0; i < 32; i++) h += Math.floor(Math.random() * 16).toString(16);
          }
          return h.slice(0, 8) + '-' + h.slice(8, 12) + '-' + h.slice(12, 16)
               + '-' + h.slice(16, 20) + '-' + h.slice(20);
        };
        try {
          Object.defineProperty(c, 'randomUUID', { value: make, configurable: true });
        } catch (e) {
          try { c.randomUUID = make; } catch (e2) {}
        }
      })();
    </script>
"""


def patch(path: Path, dry_run: bool = False) -> int:
    html = path.read_text(encoding="utf-8")
    if MARKER in html:
        print(f"[skip] 已经注入过：{path}")
        return 0

    # 插在 </title> 之后：那是 <head> 里最早的稳定锚点。
    # 模块脚本是 defer 的，所以这段经典脚本一定先跑。
    anchor = "</title>"
    if anchor not in html:
        print(f"[fail] 找不到锚点 {anchor}：{path}", file=sys.stderr)
        return 2
    head, rest = html.split(anchor, 1)
    patched = f"{head}{anchor}\n{SNIPPET}{rest.lstrip(chr(10))}"

    if dry_run:
        print(f"[dry-run] 会写入 {path}（{len(html)} → {len(patched)} 字节）")
        return 0

    backup = path.with_suffix(path.suffix + ".bak")
    if not backup.exists():
        backup.write_bytes(path.read_bytes())
        print(f"[backup] {backup}")
    path.write_text(patched, encoding="utf-8")
    print(f"[ok] 已注入 {path}（{len(html)} → {len(patched)} 字节）")
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    dry = "--dry-run" in sys.argv
    targets = [Path(a) for a in sys.argv[1:] if not a.startswith("--")]
    code = 0
    for target in targets:
        if not target.is_file():
            print(f"[fail] 文件不存在：{target}", file=sys.stderr)
            code = 2
            continue
        code = max(code, patch(target, dry_run=dry))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
