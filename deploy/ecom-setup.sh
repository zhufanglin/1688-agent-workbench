set -u
LOG=/root/ecom_setup.log
{
echo "=== $(date '+%F %T') ecom setup ==="
nginx -v 2>&1
ls /etc/nginx/sites-enabled/ 2>/dev/null | tr '\n' ' '; echo
certbot --version 2>&1 | head -1
cat > /etc/nginx/sites-available/ecom.conf <<'NGINX'
server {
    listen 80;
    listen [::]:80;
    server_name ecom.fcmediaagent.com;
    client_max_body_size 60m;
    location /.well-known/acme-challenge/ { root /var/www/html; }
    location / {
        proxy_pass http://127.0.0.1:8131;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
    }
}
NGINX
ln -sf /etc/nginx/sites-available/ecom.conf /etc/nginx/sites-enabled/ecom.conf
if nginx -t 2>&1; then systemctl reload nginx; echo "NGINX_RELOADED"; else echo "NGINX_TEST_FAILED_STOP"; exit 1; fi
certbot --nginx -d ecom.fcmediaagent.com --non-interactive --agree-tos --keep-until-expiring 2>&1 | tail -4
nginx -t 2>&1 && systemctl reload nginx && echo "RELOAD2_OK"
sleep 1
curl -s -o /dev/null -w "SELFCHECK_HTTP %{http_code}\n" http://ecom.fcmediaagent.com/api/health
curl -s -o /dev/null -w "SELFCHECK_HTTPS %{http_code}\n" https://ecom.fcmediaagent.com/api/health
echo "=== DONE ==="
} > "$LOG" 2>&1
echo "EXIT=$?"
tail -c 700 "$LOG"
