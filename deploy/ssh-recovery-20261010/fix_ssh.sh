set -u
(systemctl enable --now ssh 2>/dev/null || systemctl enable --now sshd 2>/dev/null) >/dev/null 2>&1
mkdir -p /root/.ssh && chmod 700 /root/.ssh
touch /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys
grep -qF 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF2+6l1tXzIMJuY+z8sFYGgcqqNoO/YEQU4FlrfL9jer workbuddy-deploy-fcmediaagent' /root/.ssh/authorized_keys || printf '%s\n' 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF2+6l1tXzIMJuY+z8sFYGgcqqNoO/YEQU4FlrfL9jer workbuddy-deploy-fcmediaagent' >> /root/.ssh/authorized_keys
ss -lnt 2>/dev/null | grep -q ':22 ' && echo "SSH_LISTENING" || echo "SSH_NOT_LISTENING"
echo "TAIL_LOG:"; tail -c 300 /root/ecom_setup.log 2>/dev/null
