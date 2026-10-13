#!/usr/bin/env bash
# 在服务器上跑：检查随包上传的 SQLite 是不是好的。
#
# 为什么需要：那些 .db / .sqlite3 是**从一台正在运行的机器上 tar 出来的**。
# SQLite 在 WAL 模式下，边写边拷贝有概率拷到一个撕裂的快照。与其等应用启动时才炸，
# 不如拆包后立刻查一遍 —— `pragma integrity_check` 是权威判据，
# 不靠"文件大小看着对"这种猜测。
#
# 用法（在服务器上，root）：
#     bash /opt/1688-agent/deploy/scripts/check_data.sh
set -u

DATA="${1:-/opt/1688-agent/backend/data}"

if [ ! -d "$DATA" ]; then
  echo "没有 $DATA —— 还没解包？"
  exit 1
fi

echo "== 数据目录 =="
echo "  路径: $DATA"
echo "  文件数: $(find "$DATA" -type f 2>/dev/null | wc -l)"
echo "  体积: $(du -sh "$DATA" 2>/dev/null | cut -f1)"

echo
echo "== SQLite 完整性（pragma integrity_check）=="
python3 - "$DATA" <<'PY'
import pathlib
import sqlite3
import sys

root = pathlib.Path(sys.argv[1])
bad = 0
found = 0
for path in sorted(root.rglob("*")):
    if path.suffix not in (".db", ".sqlite3"):
        continue
    found += 1
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        verdict = conn.execute("pragma integrity_check").fetchone()[0]
        tables = conn.execute(
            "select count(*) from sqlite_master where type='table'").fetchone()[0]
        conn.close()
        flag = "OK " if verdict == "ok" else "BAD"
        if verdict != "ok":
            bad += 1
        print(f"  {flag} {path.name:<34} 表 {tables:>3}  {verdict[:60]}")
    except Exception as error:  # noqa: BLE001
        bad += 1
        print(f"  BAD {path.name:<34} 打不开: {error}")

print()
print(f"  共 {found} 个 SQLite，坏 {bad} 个")
sys.exit(1 if bad else 0)
PY
status=$?

echo
if [ "$status" -ne 0 ]; then
  echo "[警告] 有数据库没通过完整性检查 —— 见上面 BAD 行。"
  echo "        这些文件是从正在运行的服务下面 tar 出来的，撕裂是可能的。"
  echo "        先把服务停掉，再用 deploy/scripts/backup-data.sh 重新同步一次数据。"
else
  echo "数据检查通过。"
fi
exit "$status"
