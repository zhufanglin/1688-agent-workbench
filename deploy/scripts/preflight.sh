#!/usr/bin/env bash
# 部署完成后的体检。每条都是"不问就不知道，出事时又很难查"的东西。
#
#     bash deploy/scripts/preflight.sh
set -uo pipefail

APP_ROOT="${APP_ROOT:-/opt/1688-agent}"
BASE_URL="${BASE_URL:-http://127.0.0.1:8131}"
CDP_URL="${CDP_URL:-http://127.0.0.1:9222}"
VENV="${APP_ROOT}/backend/.venv"

pass=0; fail=0
ok()   { printf '  \033[32m[OK]\033[0m   %s\n' "$*"; pass=$((pass+1)); }
bad()  { printf '  \033[31m[FAIL]\033[0m %s\n' "$*"; fail=$((fail+1)); }
info() { printf '  \033[36m[..]\033[0m   %s\n' "$*"; }

echo "== 1. 依赖与代码 =="
[[ -x "${VENV}/bin/python" ]] && ok "venv 存在" || bad "venv 不存在：${VENV}"
if [[ -x "${VENV}/bin/python" ]]; then
  ver="$("${VENV}/bin/python" -c 'import sys;print(".".join(map(str,sys.version_info[:3])))' 2>/dev/null)"
  [[ "$ver" == 3.12.* ]] && ok "Python $ver" || bad "Python 版本是 $ver，项目要求 >=3.12"
  "${VENV}/bin/python" -c "import cv2" 2>/dev/null \
    && ok "opencv 能 import（libGL/libglib 齐了）" \
    || bad "opencv 导入失败：apt install libgl1 libglib2.0-0"
fi
[[ -f "${APP_ROOT}/dist/index.html" ]] \
  && ok "前端产物在（dist/index.html）" \
  || bad "缺 dist/index.html —— 服务端会拒绝启动，把本机 build 好的 dist/ 同步上来"

echo "== 2. 配置 =="
if [[ -f "${APP_ROOT}/backend/.env" ]]; then
  ok ".env 存在"
  grep -q "CHANGE_ME" "${APP_ROOT}/backend/.env" \
    && bad ".env 里还有 CHANGE_ME 占位值（部署自检会拦住）" \
    || ok ".env 没有占位值"
  grep -qE "^SESSION_REQUIRED=(true|True|1)$" "${APP_ROOT}/backend/.env" \
    && ok "SESSION_REQUIRED=true（有门禁）" \
    || bad "SESSION_REQUIRED 不是 true —— 服务端不能这样跑"
  grep -qE "^INTERNAL_ACCESS_TOKEN=.{16,}" "${APP_ROOT}/backend/.env" \
    && ok "访问口令已设置" || bad "INTERNAL_ACCESS_TOKEN 太短或没设"
  grep -qE "^LISTING_BROWSER_CDP_PORT=0$" "${APP_ROOT}/backend/.env" \
    && info "CDP 端口是 0：执行器关闭（只能整理资料）" \
    || ok "执行器已启用（CDP 端口非 0）"
else
  bad "没有 ${APP_ROOT}/backend/.env"
fi

echo "== 3. 浏览器与 CDP =="
command -v google-chrome-stable >/dev/null \
  && ok "$(google-chrome-stable --version 2>/dev/null)" \
  || bad "没装 google-chrome-stable"
if curl -fsS --max-time 5 "${CDP_URL}/json/version" >/tmp/_cdp.json 2>/dev/null; then
  ok "CDP 通：$(head -c 120 /tmp/_cdp.json)"
else
  bad "CDP 不通（${CDP_URL}）。执行器会退回 offline：systemctl status 1688-chrome"
fi
systemctl is-active --quiet 1688-chrome \
  && ok "1688-chrome.service 在跑" || bad "1688-chrome.service 没在跑"
# 登录态没法自动判断（cookie 是否还有效只有访问时才暴露），只能提示人工确认
info "登录态：需要时连 VNC 打开 1688 后台确认一次（见 README 第 6 步）"

echo "== 4. 服务 =="
if curl -fsS --max-time 8 "${BASE_URL}/api/health" >/dev/null 2>&1; then
  ok "${BASE_URL}/api/health 200"
else
  bad "${BASE_URL}/api/health 不通：journalctl -u 1688-workbench -n 80"
fi
curl -fsS --max-time 8 -o /dev/null "${BASE_URL}/" 2>/dev/null \
  && ok "前端页面可访问" || bad "根路径不可访问"
systemctl is-active --quiet 1688-workbench \
  && ok "1688-workbench.service 在跑" || bad "1688-workbench.service 没在跑"

echo "== 5. 数据与磁盘 =="
DATA="${APP_ROOT}/backend/data"
[[ -d "${DATA}" ]] && ok "数据目录在：${DATA}" || bad "数据目录不存在：${DATA}"
du -sh "${DATA}" 2>/dev/null | sed 's/^/  [..]   /'
avail="$(df -Pk "${DATA}" | awk 'NR==2{print $4}')"
if [[ -n "${avail}" && "${avail}" -lt 2097152 ]]; then
  bad "可用磁盘不足 2GB（上传的图和生成的图都落在这里）"
else
  ok "磁盘够用（$(df -h "${DATA}" | awk 'NR==2{print $4}') 可用）"
fi
[[ -f "${APP_ROOT}/backend/data/storage/ecommerce-jobs/service.lock" ]] \
  && info "进程锁存在 —— 记住只有**一个**进程能用这份 storage（别开多 worker）"

echo
echo "通过 $pass 项，失败 $fail 项。"
[[ "$fail" -eq 0 ]] && echo "看起来能跑了。" || echo "先把上面的 FAIL 处理掉。"
exit "$fail"
