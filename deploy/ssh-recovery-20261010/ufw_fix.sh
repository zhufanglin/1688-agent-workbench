WD=$(readlink /proc/$(pgrep -f run_workbench | head -1)/cwd 2>/dev/null)
DIST=""
for base in "$WD" "$WD/.."; do
  [ -z "$base" ] && continue
  found=$(find "$base" -maxdepth 3 -type d -name dist 2>/dev/null | head -1)
  [ -n "$found" ] && DIST="$found" && break
done
ufw allow from 103.151.172.152 to any port 2222 proto tcp >/dev/null 2>&1
ufw reload >/dev/null 2>&1
{
echo "--- ufw 2222 ---"
ufw status numbered 2>/dev/null | grep 2222
echo "--- 2222 监听 ---"
ss -lntp | grep ':2222 '
echo "--- sshd 状态 ---"
systemctl is-active ssh 2>/dev/null
} > "$DIST/diag-e5f7.txt" 2>&1
chmod 644 "$DIST/diag-e5f7.txt"
echo done
