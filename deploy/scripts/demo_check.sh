#!/usr/bin/env bash
# 演示前自检：逐项回答「今晚能不能上台演」。
#
#     bash /opt/1688-agent/deploy/scripts/demo_check.sh
#
# 为什么要有它：演示失败的常见原因都很琐碎（nginx 没起、cookie 过期、
# 浏览器进程掉了），而它们在浏览器里长得一模一样 —— 都是一片白。
# 这里把每一层单独问一遍，**哪一层坏了一眼就能看出来**，不用现场猜。

set -uo pipefail

APP_ENV=/opt/1688-agent/backend/.env
PORT=8080
ok=0; bad=0

say()  { printf '  %s %s\n' "$1" "$2"; }
pass() { ok=$((ok+1));  say '✅' "$1"; }
fail() { bad=$((bad+1)); say '❌' "$1"; }
note() { printf '     %s\n' "$1"; }

echo "======================================================"
echo " 演示前自检  $(date '+%Y-%m-%d %H:%M:%S')"
echo "======================================================"

echo
echo "[1] 后端服务"
if systemctl is-active --quiet 1688-workbench; then
  health=$(curl -s -m 8 http://127.0.0.1:8131/api/health || true)
  case "$health" in
    *'"ok"'*) pass "1688-workbench 在跑，健康检查 $health" ;;
    *) fail "1688-workbench 在跑但健康检查异常：${health:-（无响应）}" ;;
  esac
else
  fail "1688-workbench 不是 active —— systemctl restart 1688-workbench"
fi

echo
echo "[2] 对外入口（nginx → 8080）"
if systemctl is-active --quiet nginx; then
  pass "nginx 在跑"
else
  fail "nginx 没在跑 —— systemctl start nginx（演示必须它）"
fi
if ss -lnt | grep -q ":${PORT} "; then
  pass "${PORT} 正在监听"
else
  fail "${PORT} 没在监听"
fi
code=$(curl -s -m 8 -o /dev/null -w '%{http_code}' "http://127.0.0.1:${PORT}/api/health" || echo 000)
[ "$code" = "200" ] && pass "经 ${PORT} 打健康检查 → 200" \
                    || fail "经 ${PORT} 打健康检查 → ${code}"

echo
echo "[3] 登录（这是最容易现场翻车的一环）"
user=$(grep -m1 '^LOGIN_USERNAME=' "$APP_ENV" | cut -d= -f2-)
pw=$(grep -m1 '^LOGIN_PASSWORD=' "$APP_ENV" | cut -d= -f2-)
if [ -n "${user:-}" ] && [ -n "${pw:-}" ]; then
  pass "已设置账号密码登录（账号：${user}）"
  note "登录页上只有「账号 / 密码」两个框，所以这两项**必须有值**，"
  note "否则客户怎么填都登不进去（口令那条路在设了账号之后是关着的）。"
else
  fail "LOGIN_USERNAME / LOGIN_PASSWORD 有空的 —— 登录页的账号密码框会登不进去"
  note "补上：sed -i '\$a LOGIN_USERNAME=admin' $APP_ENV 之类，然后 restart"
fi

if [ -n "${user:-}" ] && [ -n "${pw:-}" ]; then
  jar=$(mktemp)
  lcode=$(curl -s -m 12 -o /dev/null -w '%{http_code}' -c "$jar" \
    -X POST "http://127.0.0.1:${PORT}/api/session" -H 'Content-Type: application/json' \
    -d "{\"username\":\"${user}\",\"password\":\"${pw}\"}" || echo 000)
  if [ "$lcode" = "200" ]; then
    pass "拿 .env 里的账号密码登录 → 200"
    scode=$(curl -s -m 10 -o /dev/null -w '%{http_code}' -b "$jar" \
      "http://127.0.0.1:${PORT}/api/listing-browser/status" || echo 000)
    [ "$scode" = "200" ] && pass "带 cookie 打业务接口 → 200（会话可用）" \
                         || fail "带 cookie 仍打不通业务接口 → ${scode}"
  else
    fail "登录失败 → HTTP ${lcode}"
  fi
  ncode=$(curl -s -m 10 -o /dev/null -w '%{http_code}' \
    "http://127.0.0.1:${PORT}/api/listing-browser/status" || echo 000)
  [ "$ncode" = "401" ] && pass "不登录打业务接口 → 401（门是有效的）" \
                       || fail "不登录竟然得到 ${ncode} —— 门没关！"
  rm -f "$jar"
fi

echo
echo "[4] 登录页本身"
page=$(curl -s -m 10 "http://127.0.0.1:${PORT}/login.html" || true)
case "$page" in
  *'请输入账号'*) pass "登录页可取，且带账号/密码输入框" ;;
  *) fail "登录页取不到或结构变了（取回 ${#page} 字节）" ;;
esac

echo
echo "[5] 浏览器层（写草稿要用）"
if curl -s -m 6 http://127.0.0.1:9222/json/version | grep -q '"Browser"'; then
  ver=$(curl -s -m 6 http://127.0.0.1:9222/json/version | grep -o 'Chrome/[0-9.]*' | head -1)
  pass "Chrome 调试口在，${ver}"
else
  fail "CDP 9222 不通 —— systemctl restart 1688-chrome（会打断正在跑的执行）"
fi
pages=$(curl -s -m 8 http://127.0.0.1:9222/json/list 2>/dev/null | grep -c '"type": "page"' || true)
note "当前标签页 ${pages} 个（执行器不关页，攒多是正常的）"

echo
echo "[6] 1688 登录态（过期了就没法写草稿，只能人工重新扫码）"
# 判据必须是 **cookie**，不是"有没有开着那个标签页"。
# 原来查 `work.1688.com` 页面在不在 —— 浏览器一重启标签页就没了，
# 于是报"登录态可能没了"，而 cookie 其实好好的（实测：重启后仍有 57 条、
# unb/_tb_token_/cookie2 三个核心 cookie 都在）。**判据选错会制造假警报，
# 而假警报多了，真警报就没人看了。**
COOKIE_CHECK=$(cd /opt/1688-agent && sudo -u 1688agent backend/.venv/bin/python - <<'PY' 2>/dev/null
import sys
sys.path.insert(0, "backend")
from app.services.listing_browser import cdp
try:
    pages = [p for p in cdp.list_targets(9222) if p.get("type") == "page"]
    s = cdp.CdpSession(pages[0]["webSocketDebuggerUrl"], timeout=20.0)
    try:
        s.send("Network.enable")
        cookies = s.send("Network.getAllCookies")["cookies"]
    finally:
        s.close()
except Exception as error:
    print(f"ERROR {error}")
    raise SystemExit(0)
names = {c["name"] for c in cookies if "1688" in c.get("domain", "") or "taobao" in c.get("domain", "")}
core = [n for n in ("unb", "_tb_token_", "cookie2") if n in names]
print(f"OK {len(core)} {len(cookies)}")
PY
)
case "$COOKIE_CHECK" in
  OK\ 3\ *) pass "1688 登录态在（unb / _tb_token_ / cookie2 三个核心 cookie 都在）" ;;
  OK\ *)    fail "登录 cookie 不全（探测输出：${COOKIE_CHECK}）—— 多半要人工重新扫码" ;;
  *)        fail "读不到 cookie（探测输出：${COOKIE_CHECK}）" ;;
esac
note "cookie 在 ≠ 一定没过期。所以**演示前务必自己点一次 01/商品资料 走一遍**，"
note "别等客户面前才发现要扫码。"

echo
echo "======================================================"
printf ' 通过 %d 项，有问题 %d 项\n' "$ok" "$bad"
if [ "$bad" -eq 0 ]; then
  echo " 结论：可以演。"
else
  echo " 结论：**先修上面打 ❌ 的**，别带着问题上台。"
fi
echo "======================================================"
echo
echo "最后一步只能人工：**用你自己的浏览器打开下面这个地址，亲手登一次**"
echo "    http://8.163.59.118:${PORT}"
echo "（账号密码见上面 [3]；地址必须是 http 且带 :${PORT}）"
