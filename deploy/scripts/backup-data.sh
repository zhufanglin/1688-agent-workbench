#!/usr/bin/env bash
# 备份数据目录（SQLite + 上传的图 + 资料任务 + 执行记录）。
#
# 为什么单独写一个：这个目录**不在 git 里**（.gitignore 掉了），
# 所以它没有任何其他备份途径 —— 服务器一坏，草稿任务、上传的素材、执行台账全没。
#
# 用法：
#   bash deploy/scripts/backup-data.sh              # 备份一次
#   KEEP=14 bash deploy/scripts/backup-data.sh      # 保留最近 14 份（默认 7）
#
# 定时（每天 03:30）：
#   sudo crontab -e
#   30 3 * * * APP_ROOT=/opt/1688-agent bash /opt/1688-agent/deploy/scripts/backup-data.sh >> /var/log/1688-backup.log 2>&1
set -euo pipefail

APP_ROOT="${APP_ROOT:-/opt/1688-agent}"
DATA="${APP_ROOT}/backend/data"
DEST="${DEST:-/var/lib/1688-agent/backups}"
KEEP="${KEEP:-7}"
STAMP="$(date +%Y%m%d-%H%M%S)"

[[ -d "${DATA}" ]] || { echo "数据目录不存在：${DATA}" >&2; exit 1; }
mkdir -p "${DEST}"

# SQLite 是"一边用一边写"的：直接 cp 可能拷到一个正在写一半的库。
# 所以先让 sqlite 自己导出一份一致的副本，再打包。
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

DB="${APP_ROOT}/backend/data/agent-pilot.db"
if command -v sqlite3 >/dev/null 2>&1 && [[ -f "${DB}" ]]; then
  sqlite3 "${DB}" ".backup '${TMP}/agent-pilot.db'"
  echo "已用 sqlite3 .backup 导出数据库（一致快照）"
else
  echo "没有 sqlite3 命令，直接拷文件（可能不一致，建议 apt install sqlite3）" >&2
  cp -a "${DB}" "${TMP}/" 2>/dev/null || true
fi

# 其余（上传的图片、资料包、证据截图）直接打包；它们只增不改，拷贝是安全的。
tar -czf "${DEST}/data-${STAMP}.tar.gz" \
  -C "${DATA}" --exclude='agent-pilot.db' . \
  -C "${TMP}" .

chmod 0600 "${DEST}/data-${STAMP}.tar.gz"
echo "已写出 ${DEST}/data-${STAMP}.tar.gz（$(du -h "${DEST}/data-${STAMP}.tar.gz" | cut -f1)）"

# 只留最近 KEEP 份
ls -1t "${DEST}"/data-*.tar.gz 2>/dev/null | tail -n +"$((KEEP + 1))" | while read -r old; do
  echo "删掉旧备份 $(basename "${old}")"
  rm -f "${old}"
done
