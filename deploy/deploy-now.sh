#!/usr/bin/env bash
# 一条命令：把工作台推到服务器并装起来（Ubuntu 22.04）。
#
# 在【本机 git bash】里跑：
#     bash deploy/deploy-now.sh
#
# 想换目标：  SERVER=root@1.2.3.4 bash deploy/deploy-now.sh
# 指定密钥：  KEY=~/.ssh/我的密钥    bash deploy/deploy-now.sh
#
# 五步，**不碰服务器上已有的东西**：
#   ① 侦察（只读，deploy/scripts/remote_recon.sh）
#   ② 打包推送到 /opt/1688-agent（排除 Windows venv / node_modules / 本机 .env）
#   ③ 解包
#   ④ 跑 deploy/scripts/install_ubuntu.sh（幂等：装依赖、建用户、建 venv、生成 .env、装 systemd）
#   ⑤ 启动并体检
#
# **不做的**：不 apt upgrade（服务器上有别的东西在跑，全局升级会打断它们）；
#             不动 3000 端口上的服务；不启动 1688-chrome（它要先人工登录，见文档阶段 3）。
#
# 一个踩过的坑，别再改回去：
#   **不要把远程脚本写成 `tar ... | ssh host "bash -s" <<REMOTE`。**
#   管道和 heredoc 会同时抢 ssh 的 stdin，heredoc 赢 —— 压缩包一个字节都传不过去，
#   而表面上一切"正常"（远程脚本照跑，只是 tar 解不出东西）。
#   所以这里拆开：脚本走 `ssh 'bash -s' <文件`，压缩包走 `| ssh 'cat > /tmp/…'`。
set -euo pipefail

SERVER="${SERVER:-root@8.163.59.118}"
KEY="${KEY:-$HOME/.ssh/fcmediaagent_deploy}"
APP_ROOT="${APP_ROOT:-/opt/1688-agent}"
BUNDLE="/tmp/1688-bundle.tgz"

cd "$(dirname "$0")/.."
if [[ ! -f backend/pyproject.toml ]]; then
  echo "请在仓库根目录跑（找不到 backend/pyproject.toml）" >&2
  exit 1
fi

SSH_OPTS=(-o StrictHostKeyChecking=accept-new -o ConnectTimeout=20)
if [[ -f "$KEY" ]]; then
  echo "用密钥：$KEY"
  SSH_OPTS+=(-i "$KEY")
else
  echo "没有密钥 $KEY —— 会提示输服务器密码（而且每步都要输一次）"
fi
SSH=(ssh "${SSH_OPTS[@]}" "$SERVER")

echo
echo "== 将要推送的内容 =="
echo "  含：源码 / dist（前端产物）/ backend/data（数据库与资料任务）/ deploy"
echo "  排除（都不影响服务器运行）："
echo "    backend/.venv    Windows 的虚拟环境，Linux 上用不了（354M）"
echo "    node_modules     前端依赖，服务器不需要（207M）"
echo "    verification/    核验用的截图与报告，运行时不读（207M）"
echo "    artifacts/ dist-tmp*/ dist-build-*/ dist-ship-*/ dist-check-*/ .pt-*/"
echo "                     构建与测试的临时产物"
echo "    backend/.env     **故意不传** —— 让服务器自己生成随机口令"
echo

echo "########## ① 侦察 ##########"
"${SSH[@]}" 'bash -s' < deploy/scripts/remote_recon.sh

echo
echo "########## ② 打包并推送（3 Mbps 上行，约 4~10 分钟）##########"
# 打包时会撞上**本机正在运行的服务**持有的锁文件（实测：
# `backend/data/storage/ecommerce-jobs/service.lock` → "Read error … Device or resource busy"，
# 而且 `set -o pipefail` 会让整条流水线当场中止）。
# 处置：① 显式排除那个锁文件（它是运行时产物，服务器上会自己重建）；
#       ② 加 `--ignore-failed-read` 兜住"边写边读"的文件；
#       ③ **把 tar 的告警收进日志打出来** —— 不静默吞掉，免得"少传了文件"没人知道。
TAR_LOG="${TMPDIR:-/tmp}/1688-tar.log"
: > "${TAR_LOG}"
tar czf - \
  --exclude='./backend/.venv' \
  --exclude='./node_modules' \
  --exclude='./.git' \
  --exclude='./artifacts' \
  --exclude='./verification' \
  --exclude='./backend/.env' \
  --exclude='./backend/data/storage/ecommerce-jobs/service.lock' \
  --exclude='./dist-tmp' --exclude='./dist-tmp2' \
  --exclude='./dist-build-*' --exclude='./dist-ship-*' --exclude='./dist-check-*' \
  --exclude='./.pt-*' \
  --exclude='./.pytest-tmp*' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --ignore-failed-read \
  --warning=no-file-changed \
  . 2>"${TAR_LOG}" | "${SSH[@]}" "cat > ${BUNDLE}"
if [ -s "${TAR_LOG}" ]; then
  echo "  打包告警（下列文件可能没进包）："
  sed 's/^/    /' "${TAR_LOG}" | head -20
fi
"${SSH[@]}" "ls -lh ${BUNDLE} | awk '{print \"  服务器上收到: \" \$5}'"

echo
echo "########## ③ 解包到 ${APP_ROOT} ##########"
"${SSH[@]}" "set -e
mkdir -p '${APP_ROOT}'
tar xzf '${BUNDLE}' -C '${APP_ROOT}'
rm -f '${BUNDLE}'
du -sh '${APP_ROOT}' | awk '{print \"  解包后体积: \" \$1}'
if [ -f '${APP_ROOT}/dist/index.html' ]; then echo '  前端产物在位'; else echo '  [警告] 缺 dist/index.html'; fi
echo \"  backend/data 条目数: \$(find '${APP_ROOT}/backend/data' -type f 2>/dev/null | wc -l)\""

echo
echo "########## ③.5 随包数据自检（SQLite 完整性）##########"
# 这些 .db 是从一台**正在运行**的机器上 tar 出来的，撕裂是有可能的。
# 不查就等应用启动时才炸，那时候人只会看到一句没头没尾的报错。查了不通过**不中止**部署
# （SQLite 常能自愈），但把结论明确打出来，让人自己决定要不要重新同步数据。
"${SSH[@]}" "bash '${APP_ROOT}/deploy/scripts/check_data.sh' || true"


echo
echo "########## ④ 安装（install_ubuntu.sh 幂等，可重复跑）##########"
"${SSH[@]}" "bash '${APP_ROOT}/deploy/scripts/install_ubuntu.sh'"

echo
echo "########## ⑤ 启动与体检 ##########"
"${SSH[@]}" "set +e
systemctl enable --now 1688-workbench
sleep 5
systemctl --no-pager -l status 1688-workbench | head -16
echo
echo '--- 健康检查 ---'
curl -s -m 8 http://127.0.0.1:8131/api/health; echo
echo '--- 登录口令在这里（登录界面要它）---'
grep -m1 INTERNAL_ACCESS_TOKEN '${APP_ROOT}/backend/.env' | sed 's/=.*/=<已生成，见文件>/'
echo \"  完整口令：${APP_ROOT}/backend/.env\""

echo
echo "==================================================="
echo "代码已推上去、依赖已装、服务已启动。"
echo
echo "接下来（见 deploy/上线命令清单-fcmediaagent.md 阶段 3）："
echo "  1) 从本机开隧道看到界面："
echo "       ssh -L 18131:127.0.0.1:8131 -L 5900:127.0.0.1:5900 ${SERVER}"
echo "     然后本机浏览器打开 http://127.0.0.1:18131"
echo "     **左边端口要挑本机空闲的** —— 很多机器上 8131 已被本机工作台占着，"
echo "       用 8131 会直接 'Address already in use'。"
echo "     登录时填 backend/.env 里的 INTERNAL_ACCESS_TOKEN，**不是** admin/admin123"
echo "       ssh ${SERVER} 'grep ^INTERNAL_ACCESS_TOKEN= ${APP_ROOT}/backend/.env'"
echo "  2) 起浏览器并人工登录 1688（要 VNC 扫服务器上的画面）："
echo "       ssh ${SERVER} 'systemctl enable --now 1688-chrome'"
echo "  3) ARK_API_KEY 还是占位值，AI 功能要自己填："
echo "       ssh ${SERVER} 'vi ${APP_ROOT}/backend/.env'"
echo "==================================================="
