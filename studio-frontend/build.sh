#!/usr/bin/env bash
# 构建创作台前端。**必须用它，别手工 npx vite build。**
#
# 为什么要有这个脚本（2026-09-16 两次白屏换来的）：
#   1. 别用 `cp -r` 拷别的项目的 node_modules 来省安装时间。
#      拷来的依赖树会让打包产物里 **react 被解析成 null**，页面报
#      `Cannot read properties of null (reading 'useState')`、#root 是空的 —— 就是白屏。
#      症状：产物 196KB（正常约 189KB）。
#   2. 本机有 safe-delete 钩子，会挡住 Vite 清空 dist（报错在 dist/examples）。
#      所以先把旧 dist 挪走再构建，否则**新旧产物混在一起**，同样产出坏包。
#   3. 构建完必须**在浏览器里打开一次**才算验收 —— 核哈希、跑单测都不算。
#      验法：scripts/check_studio_layout.py（会读 #root 子节点数与 iframe 自己的报错）。
set -e
cd "$(dirname "$0")"

echo '── 1) 正规安装依赖（按 package-lock，不用拷来的） ──'
npm install --no-audit --no-fund

echo '── 2) 把旧产物挪走（本机 safe-delete 会挡住 Vite 的 emptyOutDir） ──'
if [ -d dist ]; then
  mv dist "/tmp/studio-dist-$(date +%s)"
  echo '   旧 dist 已挪到 /tmp'
fi

echo '── 3) 构建 ──'
npx vite build

echo '── 4) 产物自检 ──'
BUNDLE=$(grep -o 'assets/index-[A-Za-z0-9_-]*\.js' dist/index.html | head -1)
SIZE=$(wc -c < "dist/$BUNDLE")
echo "   $BUNDLE  ${SIZE} 字节"
# 坏包的特征：产物里连一条 react 的 import 都没有
if ! grep -q 'react' "dist/$BUNDLE"; then
  echo '   ✗ 产物里找不到 react —— 这就是白屏那个坏包，别推！'
  exit 1
fi
echo '   ✓ 产物里能看到 react'
echo
echo '记得：**在浏览器里打开一次**再交付 —— bash ../scripts/… 见'
echo '      python scripts/check_studio_layout.py（会验 #root 与 iframe 报错）'
