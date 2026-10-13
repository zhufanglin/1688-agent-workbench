apt-get install -y openssh-server >/dev/null 2>&1
(systemctl enable --now ssh 2>/dev/null || systemctl enable --now sshd 2>/dev/null) >/dev/null 2>&1
command -v ufw >/dev/null 2>&1 && ufw allow 22/tcp >/dev/null 2>&1
ss -lnt 2>/dev/null | grep -q ':22 ' && echo LISTEN22 || echo NO22
ss -lntp 2>/dev/null | grep -E ':22 |sshd' | head -3
mkdir -p /root/.ssh && chmod 700 /root/.ssh
touch /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys
echo CHECK_DONE
