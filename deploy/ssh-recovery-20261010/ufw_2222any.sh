ufw allow 2222/tcp >/dev/null 2>&1
ufw status | grep 2222 | head -3
