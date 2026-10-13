#!/usr/bin/env bash
# 批量状态一览（只读 + 清理残留进程）。
#
# 为什么做成脚本：我用 ssh 传多行命令时，**以 `||` / `&` 结尾的行会丢换行**，
# 后半段会被拼进上一行当参数 —— 命令没按预期执行，还不报错。
# 把逻辑固化在服务器上，ssh 那边就一行，不再依赖"多行能原样送达"。

set -u
ART=/opt/1688-agent/artifacts/batch

if [ "${1:-}" = "--clean" ]; then
  pkill -f '[r]erun_failed_batch' 2>/dev/null
  sleep 1
  pkill -f '[r]un_batch_drafts' 2>/dev/null
  sleep 4
  echo "已清残留进程"
fi

echo "进程: executor=$(pgrep -c -f '[r]un_batch_drafts') runner=$(pgrep -c -f '[r]erun_failed_batch')"
echo

python3 - <<'PY'
import glob
import json
import os

rows = []
for path in glob.glob("/opt/1688-agent/artifacts/batch/[0-9][0-9]-*-receipt.json"):
    name = os.path.basename(path).replace("-receipt.json", "")
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception as error:                                      # noqa: BLE001
        rows.append((name, "READ_FAIL", str(error)[:30], ""))
        continue
    draft = data.get("draft_id") or data.get("created_draft_id") or ""
    rows.append((name, str(data.get("status")), draft, data.get("finished_at") or ""))

rows.sort()
passed = sum(1 for r in rows if r[1] == "PASSED")
saved = sum(1 for r in rows if r[2])
print("回执 %d 份：PASSED %d，带草稿号 %d" % (len(rows), passed, saved))
print()
for name, status, draft, _ in rows:
    mark = "OK " if status == "PASSED" else "!! "
    print("  %s%-46s %-10s %s" % (mark, name[:46], status, draft))
print()
print("没通过的：")
for name, status, draft, _ in rows:
    if status != "PASSED":
        print("  -", name)
PY
