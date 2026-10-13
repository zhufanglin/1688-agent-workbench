#!/usr/bin/env bash
# 在**服务器侧后台**启动补跑，并把"批处理结束后自动重生成成果清单"一起挂上。
#
# 为什么要有这个脚本：以前我直接用 ssh 传一条带 `&` 的多行命令，换行被吃掉，
# 后半段变成 `sleep 8 echo ...` —— 命令没执行完还不报错。
# 把启动逻辑固化到脚本里，ssh 那边就只有一行，不再依赖"多行命令能原样送达"。

set -u
LOG=/tmp/batch-retry.log

if pgrep -f "[r]un_batch_drafts" >/dev/null; then
  echo "已有执行器在跑，先等它结束（不并发，避免两个进程抢同一个浏览器）"
  exit 1
fi

setsid nohup /opt/1688-agent/deploy/scripts/rerun_failed_batch.sh "${*:-15 16 17 18 19 20 21}" \
  > "$LOG" 2>&1 < /dev/null &
sleep 2
setsid nohup /opt/1688-agent/deploy/scripts/regen_report_after_batch.sh \
  > /tmp/report-gen2.log 2>&1 < /dev/null &
sleep 6

echo "runner=$(pgrep -c -f '[r]erun_failed_batch') executor=$(pgrep -c -f '[r]un_batch_drafts') guard=$(pgrep -c -f '[r]egen_report_after_batch')"
echo "清单: $(head -1 "$LOG" 2>/dev/null | cut -c1-160)"
