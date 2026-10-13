"""一次性：扫描素材包所有图片的像素尺寸与体积，核对是否满足平台主图硬门槛
（1:1、边长 ≥800px、<5MB）。

只读，不改任何文件。
"""
import os

from PIL import Image

ROOT = r"C:\Users\30290\Desktop\电商部署\20260723包装类图片及基本订制参数"


def main() -> None:
    bad, total = [], 0
    per_dir = {}
    for dirpath, _dirnames, filenames in os.walk(ROOT):
        for name in filenames:
            if not name.lower().endswith((".jpg", ".jpeg", ".png", ".bmp")):
                continue
            path = os.path.join(dirpath, name)
            total += 1
            with Image.open(path) as img:
                w, h = img.size
            size = os.path.getsize(path)
            rel = os.path.relpath(dirpath, ROOT)
            key = rel.split(os.sep)[0] if os.sep in rel else ("(根)" if rel == "." else rel)
            bucket = per_dir.setdefault(rel, {"n": 0, "sizes": set(), "max_b": 0})
            bucket["n"] += 1
            bucket["sizes"].add(f"{w}x{h}")
            bucket["max_b"] = max(bucket["max_b"], size)
            if size > 5 * 1024 * 1024 or min(w, h) < 800 or abs(w / h - 1) > 0.02:
                bad.append(f"{rel}/{name}  {w}x{h}  {size/1024:.0f}KB")

    print(f"图片总数 = {total}")
    print("\n== 逐目录 ==")
    for rel in sorted(per_dir):
        info = per_dir[rel]
        print(f"  {info['n']:>3} 张  {sorted(info['sizes'])}  最大 {info['max_b']/1024:.0f}KB  {rel}")
    print(f"\n== 不满足「主图 1:1 且 ≥800px 且 <5MB」的：{len(bad)} 张 ==")
    for line in bad:
        print("  ", line)


if __name__ == "__main__":
    main()
