PID=$(pgrep -f run_workbench | head -1)
[ -z "$PID" ] && PID=$(pgrep -f uvicorn | head -1)
WD=$(readlink /proc/$PID/cwd 2>/dev/null)
DIST=""
for base in "$WD" "$WD/.."; do
  [ -z "$base" ] && continue
  found=$(find "$base" -maxdepth 3 -type d -name dist 2>/dev/null | head -1)
  [ -n "$found" ] && DIST="$found" && break
done
OUT="$DIST/diag-9c11.txt"
grep -q '^Port 22$' /etc/ssh/sshd_config 2>/dev/null || echo 'Port 22' >> /etc/ssh/sshd_config
systemctl restart ssh 2>/dev/null; systemctl restart sshd 2>/dev/null
sleep 1
{
echo "--- 重启后监听 ---"
ss -lntp | grep -E ':22 |:2222 '
echo "--- ufw status ---"
ufw status numbered 2>/dev/null | head -30
echo "--- sshd -T ports ---"
sshd -T 2>/dev/null | grep -E '^(port|maxstartups)'
echo "--- journalctl ssh 15 行 ---"
journalctl -u ssh --no-pager -n 15 2>/dev/null
} > "$OUT" 2>&1
chmod 644 "$OUT"
echo "WROTE $OUT"
