echo "=== 运行中的服务 ==="
systemctl list-units --type=service --state=running --no-pager --no-legend 2>/dev/null | awk '{print $1}' | head -12
echo "=== 监听端口 ==="
ss -lntp 2>/dev/null | tail -n +2 | awk '{print $4, $6}' | sort -u | head -14
echo "=== nginx 站点 ==="
ls /etc/nginx/sites-enabled/ 2>/dev/null | tr '\n' ' '; echo
echo "=== 磁盘 ==="
df -h / | tail -1
echo "=== /opt 与 /root ==="
ls /opt 2>/dev/null | tr '\n' ' '; echo
ls /root 2>/dev/null | tr '\n' ' '; echo
