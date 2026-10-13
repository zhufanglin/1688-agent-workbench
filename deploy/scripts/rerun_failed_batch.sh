#!/usr/bin/env bash
# 重跑指定序号的那几项（默认 13~21）。
#
# 名单**从规格文件里读，不手抄** —— 手抄中文项名是这个项目最容易出错的地方
# （跨 ssh 传中文参数踩过乱码）。画册（22）不在默认名单里：它缺类目属性模板，重跑也过不去。
set -u
cd /opt/1688-agent || exit 1

PREFIXES="${*:-13 14 15 16 17 18 19 20 21}"

ARGS=$(sudo -u 1688agent backend/.venv/bin/python - "$PREFIXES" <<'PY'
import json
import sys

want = set(sys.argv[1].split())
spec = json.load(open("scripts/batch-specs/20260916.json", encoding="utf-8"))
names = [item["name"] for item in spec["items"]]
picked = [n for n in names if n.split("-")[0] in want]
print(" ".join("--only " + n for n in picked))
PY
)

echo "重跑清单: $ARGS"
echo
sudo -u 1688agent backend/.venv/bin/python -u scripts/run_batch_drafts.py \
  --spec scripts/batch-specs/20260916.json $ARGS --pause 60
