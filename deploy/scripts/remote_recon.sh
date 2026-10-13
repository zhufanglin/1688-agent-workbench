#!/usr/bin/env bash
# 在服务器上跑（只读）：先看清这台机器上已经有什么，别踩到别人的服务。
#
# 单独成一个文件，是因为 `deploy-now.sh` 里再也不能用
#     tar ... | ssh host "bash -s" <<REMOTE
# 那种写法 —— **管道和 heredoc 会同时抢 ssh 的 stdin，heredoc 赢，压缩包一个字节都传不过去**
# （本机一行就能验证：`echo PIPED | bash -s <<EOF ... EOF`，脚本里的 `cat` 什么也读不到）。
# 改成"脚本走 `<文件`，压缩包走 `| ssh 'cat > /tmp/…'`"，两者互不干扰。
set -u

echo "== 阶段 0：这台机器上已经跑着什么（只读）=="
echo "主机名: $(hostname)"
. /etc/os-release 2>/dev/null && echo "系统: $PRETTY_NAME"
echo "内核: $(uname -r)"
echo "CPU: $(nproc) 核"
free -h | head -2
df -h / | tail -1

echo
echo "--- 正在监听的端口（含进程名）---"
ss -lntp 2>/dev/null | tail -n +2 | awk '{print "  " $4 "  " $6}' | sort -u

echo
echo "--- 已存在的相关服务 ---"
for unit in nginx 1688-workbench 1688-chrome docker; do
  if systemctl list-unit-files 2>/dev/null | grep -q "^${unit}\."; then
    echo "  ${unit}: $(systemctl is-active "${unit}" 2>/dev/null) / $(systemctl is-enabled "${unit}" 2>/dev/null)"
  fi
done

echo
echo "--- 8131 有没有被占（我们的服务要它）---"
if ss -lnt 2>/dev/null | grep -q ':8131 '; then
  echo "  [警告] 8131 已被占用，服务起来会失败 —— 先查清那是什么"
else
  echo "  8131 空闲，可以用"
fi

echo
echo "--- 3000 端口上是什么（安全组开着它，但要先知道是谁）---"
ss -lntp 2>/dev/null | grep ':3000 ' || echo "  （没人在听 3000）"

echo
echo "--- /opt 现状 ---"
ls -la /opt 2>/dev/null | head -15

echo
echo "--- 已有 python / chrome ---"
for bin in python3 python3.12 python3.11 google-chrome-stable nginx curl rsync; do
  printf '  %-22s %s\n' "$bin" "$(command -v $bin || echo '（没有）')"
done

echo
echo "--- 内存是否够跑 Chrome ---"
awk '/MemAvailable/ {printf "  可用内存: %.1f GB\n", $2/1048576}' /proc/meminfo

echo
echo "侦察结束。"
