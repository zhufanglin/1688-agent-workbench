set -u
echo "=== unit ==="
systemctl cat 1688-workbench 2>/dev/null | grep -E "WorkingDirectory|ExecStart|Environment" | head -5
echo "=== backup ==="
SD=$(systemctl cat 1688-workbench 2>/dev/null | grep -oP 'Environment="?\w*STORAGE_DIR=?[^"]*' | head -1)
tar czf /root/workbench-data-backup-$(date +%Y%m%d-%H%M).tgz $(find /opt /srv /home -maxdepth 4 -name "*.db" -path "*data*" 2>/dev/null | head -10) 2>/dev/null
ls -la /root/*.tgz 2>/dev/null | tail -2 | awk '{print $5, $9}'
echo "=== apex_conf_head ==="
head -c 900 /etc/nginx/sites-enabled/1688-workbench.conf 2>/dev/null || ls /etc/nginx/sites-enabled/ 2>/dev/null
