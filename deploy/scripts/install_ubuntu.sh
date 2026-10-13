#!/usr/bin/env bash
# Ubuntu 22.04 上把 1688 工作台装起来。可以重复跑（幂等）。
#
# 先在服务器上以 root（或 sudo）执行：
#     sudo bash deploy/scripts/install_ubuntu.sh
#
# 假设代码已经放在 /opt/1688-agent（见 README-部署.md 第 1 步）。
set -euo pipefail

APP_ROOT="${APP_ROOT:-/opt/1688-agent}"
APP_USER="${APP_USER:-1688agent}"
DATA_ROOT="${DATA_ROOT:-/var/lib/1688-agent}"
PY_VERSION="${PY_VERSION:-3.12}"

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m[warn] %s\033[0m\n' "$*"; }

if [[ $EUID -ne 0 ]]; then
  echo "请用 sudo 跑这个脚本" >&2
  exit 1
fi

say "1/7 系统包"
export DEBIAN_FRONTEND=noninteractive

# **`DEBIAN_FRONTEND=noninteractive` 挡不住 dpkg 的 conffile 提示。**
# 那是 dpkg 自己在问，而它在非交互环境里的 stdin 是 EOF，于是报
#   "end of file on stdin at conffile prompt"
# 再让一串包卡在 `iU`（已解包、未配置）—— 依赖它们的包跟着全挂。
# 实测：这台机器上 `/etc/init.d/nginx` 比包内的新（别人手改过），
# 整步就死在 nginx 上，nginx 及 8 个模块包全部留在 iU。
#
# 解法是给 dpkg 一个明确策略，让它没机会问：
#   --force-confold  已存在的配置文件**一律保留**（比 --force-confnew 安全 ——
#                    不会覆盖别人手改过的配置，我们只是想装包，不是想改他的 nginx）
#   --force-confdef  没改过的文件走默认（取维护者版本）
APT_CONF=(-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

# 先自愈：机器可能上一次装到一半被打断（这台机器就是这样）。
# 不先收尾，后面的 install 会一直踩同一串未配置的包。
# **注意 dpkg 不吃 apt-get 那套 `-o Dpkg::Options::=…`** —— 实测报
# `dpkg: error: unknown option -o`（有 `|| true` 兜着，所以只留一行错、不中止，
# 但自愈其实什么都没做，很隐蔽）。dpkg 用的是自己的 `--force-*` 写法。
dpkg --configure -a --force-confdef --force-confold || true

apt-get update -qq
# 这些是"看起来无关、少一个就报错"的：
#   python3.12-venv   —— 没有它 venv 建不出来
#   libgl1 libglib2.0-0 —— opencv（依赖链里有）没它们 import cv2 会崩
#   libnss3 libatk* libasound2 libgbm1 xdg-utils —— Chrome 的运行时依赖，
#     缺了 Chrome 起来就闪退，而且日志里只留一行没头没尾的错
#   fonts-noto-cjk —— 中文页面渲染成方块时，界面上核对文字会看错
apt-get install "${APT_CONF[@]}" -y -qq \
  ca-certificates curl gnupg git rsync unzip tzdata \
  software-properties-common \
  xvfb x11vnc \
  libgl1 libglib2.0-0 libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 \
  libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 \
  libgbm1 libasound2 libpango-1.0-0 libcairo2 xdg-utils \
  fonts-noto-cjk nginx

# 验一下 dpkg 真的干净了。没验就往下走，问题会在很后面的步骤里换个面目出现。
if dpkg --audit | grep -q 'must be configured'; then
  warn "dpkg 里还有包停在「已解包未配置」："
  dpkg --audit | head -20
else
  echo "  dpkg 状态干净（没有停在 iU 的包）"
fi

say "2/7 Python ${PY_VERSION}（22.04 自带的是 3.10，项目要求 >=3.12）"
if ! command -v "python${PY_VERSION}" >/dev/null 2>&1; then
  add-apt-repository -y ppa:deadsnakes/ppa >/dev/null
  apt-get update -qq
  apt-get install "${APT_CONF[@]}" -y -qq "python${PY_VERSION}" "python${PY_VERSION}-venv" "python${PY_VERSION}-dev"
fi
"python${PY_VERSION}" --version

say "3/7 真 Chrome（不是 Chromium —— 风控只认真 Chrome）"
if ! command -v google-chrome-stable >/dev/null 2>&1; then
  install -d -m 0755 /etc/apt/keyrings
  curl -fsSL https://dl.google.com/linux/linux_signing_key.pub \
    | gpg --dearmor -o /etc/apt/keyrings/google-chrome.gpg
  echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/google-chrome.gpg] http://dl.google.com/linux/chrome/deb/ stable main" \
    > /etc/apt/sources.list.d/google-chrome.list
  apt-get update -qq
  apt-get install "${APT_CONF[@]}" -y -qq google-chrome-stable
fi
google-chrome-stable --version

say "4/7 用户与目录"
id -u "${APP_USER}" >/dev/null 2>&1 || useradd -r -m -d "${DATA_ROOT}" -s /usr/sbin/nologin "${APP_USER}"
install -d -o "${APP_USER}" -g "${APP_USER}" -m 0750 "${DATA_ROOT}"
install -d -o "${APP_USER}" -g "${APP_USER}" -m 0750 "${DATA_ROOT}/chrome-profile"
install -d -o "${APP_USER}" -g "${APP_USER}" -m 0750 "${DATA_ROOT}/backups"
chown -R "${APP_USER}:${APP_USER}" "${APP_ROOT}/backend" 2>/dev/null || true
install -d -o "${APP_USER}" -g "${APP_USER}" -m 0750 "${APP_ROOT}/backend/data"
# `artifacts/` 也得是 app 用户的 —— `scripts/*.py`（run_create_draft_3c.py、
# read_draft_state.py 等）会把确认单与截图写进这里。
# **目录不存在、或属主是 root，都会让脚本以 1688agent 身份跑时
# `PermissionError: [Errno 13]`** —— 实测踩过：手工用 root 建了目录，
# dry-run 一路跑到最后一步写文件时才炸（前面全绿，最容易误判成逻辑问题）。
install -d -o "${APP_USER}" -g "${APP_USER}" -m 0755 "${APP_ROOT}/artifacts"

say "5/7 Python 虚拟环境与依赖"
VENV="${APP_ROOT}/backend/.venv"
if [[ ! -x "${VENV}/bin/python" ]]; then
  sudo -u "${APP_USER}" "python${PY_VERSION}" -m venv "${VENV}"
fi
# **在国内机器上必须换 PyPI 镜像，否则这一步会慢到像卡死。**
# 实测（2026-09-15，广州这台）：不换镜像直接从 pypi.org 拉，eth0 入站只有
# **~39 KB/s**，venv 十分钟不涨，装 opencv 那一批根本看不到头 —— 是国际链路的问题，
# 不是带宽（同一台机器从 dl.google.com 拉 Chrome 就很快）。
# 阿里云 ECS 用阿里云自己的 PyPI 镜像走内网，快两个数量级。
PIP_INDEX="${PIP_INDEX_URL:-https://mirrors.aliyun.com/pypi/simple/}"
PIP_OPTS=(--index-url "${PIP_INDEX}" --timeout 30 --retries 3 --progress-bar off)
PIP=(sudo -u "${APP_USER}" "${VENV}/bin/pip" install "${PIP_OPTS[@]}")

# 写进 venv 自己的 pip.conf —— 以后谁手动 `pip install` 也自动走镜像，
# 不用每次记得加参数。pip 会读 <venv>/pip.conf。
printf '[global]\nindex-url = %s\ntimeout = 30\n' "${PIP_INDEX}" \
  | sudo -u "${APP_USER}" tee "${VENV}/pip.conf" >/dev/null
echo "  PyPI 镜像: ${PIP_INDEX}"

"${PIP[@]}" --upgrade pip
# 这一步不加 -q：包多，让人看得见在装什么（慢的时候"有没有在动"最重要）。
"${PIP[@]}" -r "${APP_ROOT}/deploy/requirements.txt"
# 这一步专门验 opencv 的系统库到底全不全。等真跑起来再发现就晚了。
sudo -u "${APP_USER}" "${VENV}/bin/python" -c "import cv2, fastapi, uvicorn; print('依赖导入 OK, cv2', cv2.__version__)"

say "6/7 .env"
if [[ ! -f "${APP_ROOT}/backend/.env" ]]; then
  cp "${APP_ROOT}/deploy/env.example" "${APP_ROOT}/backend/.env"
  TOKEN="$(sudo -u "${APP_USER}" "${VENV}/bin/python" -c 'import secrets;print(secrets.token_urlsafe(48))')"
  HASH="$(sudo -u "${APP_USER}" "${VENV}/bin/python" -c 'import secrets;print(secrets.token_urlsafe(48))')"
  sed -i "s|^INTERNAL_ACCESS_TOKEN=.*|INTERNAL_ACCESS_TOKEN=${TOKEN}|" "${APP_ROOT}/backend/.env"
  sed -i "s|^SAFETY_HASH_SECRET=.*|SAFETY_HASH_SECRET=${HASH}|" "${APP_ROOT}/backend/.env"
  chown "${APP_USER}:${APP_USER}" "${APP_ROOT}/backend/.env"
  chmod 0600 "${APP_ROOT}/backend/.env"
  warn "已生成随机口令，放在 ${APP_ROOT}/backend/.env 的 INTERNAL_ACCESS_TOKEN —— 登录界面要用它"
  warn "ARK_API_KEY 还是占位值，AI 功能要自己填上"
else
  echo "已存在 ${APP_ROOT}/backend/.env，没动它"
fi

say "7/7 systemd 单元"
install -m 0644 "${APP_ROOT}/deploy/systemd/1688-chrome.service" /etc/systemd/system/
install -m 0644 "${APP_ROOT}/deploy/systemd/1688-workbench.service" /etc/systemd/system/
systemctl daemon-reload

cat <<EOF

装完了。接下来（顺序别换）：

  1) 代码与前端产物由 deploy/deploy-now.sh 在本机那边推过来（用 tar 走 ssh）。
     **不要用 rsync** —— 本机是 Windows，没装 rsync；而且后端服务占着 dist/ 句柄时
     rsync 的 --delete 很容易把前端删成空的（实测踩过）。
     确认产物在：  ls ${APP_ROOT}/dist/index.html
  2) 自检：
       cd ${APP_ROOT}/backend && ${VENV}/bin/python ${APP_ROOT}/deploy/run_server.py --check
  3) 起浏览器（先做登录）：
       systemctl enable --now 1688-chrome
       # 然后按 README-部署.md 第 6 步连 VNC，手动登录 1688
  4) 起服务：
       systemctl enable --now 1688-workbench
  5) 配 nginx：把 deploy/nginx/1688-workbench.conf 拷到 /etc/nginx/sites-available/ 并改域名
  6) 一次性体检：
       bash ${APP_ROOT}/deploy/scripts/preflight.sh

EOF
