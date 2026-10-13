ufw allow from 103.151.172.152 to any port 2222 proto tcp >/dev/null 2>&1
ss -lntp | grep ':2222 ' | head -2
echo "UFW_OK"
