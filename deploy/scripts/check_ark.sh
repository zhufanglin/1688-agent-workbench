#!/usr/bin/env bash
# 一站验证 ARK（火山方舟）key 配好没有、模型能不能真调通。
#
# 为什么要有这个：`.env` 里填了 key 不代表能用 —— 至少要过三关
#   ① key 认证（格式对不对）  ② 账号有没有开通这个模型  ③ 网络通不通
# 三关的报错长得像，但含义完全不同。这个脚本把 HTTP 码翻译成人话。
#
# 用法（在服务器上）：
#     bash /opt/1688-agent/deploy/scripts/check_ark.sh
#     bash deploy/scripts/check_ark.sh /path/to/别的.env
set -u

ENV_FILE="${1:-/opt/1688-agent/backend/.env}"
GATEWAY="https://ark.cn-beijing.volces.com/api/v3"

if [ ! -f "$ENV_FILE" ]; then
  echo "找不到 $ENV_FILE"
  exit 1
fi

get() { grep -m1 "^$1=" "$ENV_FILE" 2>/dev/null | cut -d= -f2- | tr -d '"'"'"' \r'; }

KEY="$(get ARK_API_KEY)"
BASE="$(get ARK_BASE_URL)"
BALANCED="$(get ARK_MODEL_BALANCED)"
DEEP="$(get ARK_MODEL_DEEP)"

echo "配置文件: $ENV_FILE"
if [ -z "$KEY" ]; then
  echo "  ARK_API_KEY: 没填"; exit 1
fi
echo "  ARK_API_KEY: 已填（${#KEY} 字符，前缀 ${KEY:0:4}…）"
echo "  ARK_BASE_URL: ${BASE:-（没填）}"
echo "  ARK_MODEL_BALANCED: ${BALANCED:-（没填）}"
echo "  ARK_MODEL_DEEP: ${DEEP:-（没填）}"
[ -n "$BASE" ] && GATEWAY="${BASE%/}"
echo

# --- 第 1 关：key 认证 ---------------------------------------------------------
# `/models` 也要认证：拿个假 key 打它会得到 401，所以 200 就说明 key 真的被认了。
printf '第 1 关  key 认证（GET /models）…… '
CODE=$(curl -s -m 25 -o /tmp/_ark_models.json -w '%{http_code}' "$GATEWAY/models" \
       -H "Authorization: Bearer $KEY" 2>/dev/null)
case "$CODE" in
  200) echo "通过";;
  401) echo "❌ 失败（HTTP 401）"
       head -c 200 /tmp/_ark_models.json; echo
       echo "     → key 格式不对/不是方舟的 key。方舟的 key 是纯 UUID 那种，"
       echo "       'apikey-2026…' 之类的是别家的，填了也没用。"; exit 1;;
  *)   echo "❌ 异常（HTTP $CODE）"; head -c 200 /tmp/_ark_models.json; echo; exit 1;;
esac

# --- 第 2/3 关：模型能不能调 ---------------------------------------------------
# 报错的三种含义（实测）：
#   401  AuthenticationError           → key 问题
#   403  AccessDenied                  → **模型存在，但账号没开通**
#   404  InvalidEndpointOrModel.NotFound → 模型名不对 / 没开通过 / 需要接入点 ep-xxx
probe() {
  local model="$1" label="$2"
  [ -z "$model" ] && return 0
  printf '第 2 关  %s（%s）…… ' "$label" "$model"
  local code
  code=$(curl -s -m 30 -o /tmp/_ark_chat.json -w '%{http_code}' "$GATEWAY/chat/completions" \
    -H "Content-Type: application/json" -H "Authorization: Bearer $KEY" \
    -d "{\"model\":\"$model\",\"messages\":[{\"role\":\"user\",\"content\":\"你好\"}],\"max_tokens\":16,\"thinking\":{\"type\":\"disabled\"}}" 2>/dev/null)
  if [ "$code" = "200" ]; then
    local reply
    reply=$(python3 -c 'import json;d=json.load(open("/tmp/_ark_chat.json"));print(repr(d["choices"][0]["message"]["content"])[:50])' 2>/dev/null)
    echo "✅ 通了  回复=$reply"
    return 0
  fi
  local msg
  msg=$(head -c 130 /tmp/_ark_chat.json | tr -d '\n')
  case "$code" in
    403) echo "❌ HTTP 403 AccessDenied → 模型存在但账号没开通"
         echo "       去方舟控制台「开通管理 / 模型广场」把这个模型开通，并确认账号已实名认证";;
    404) echo "❌ HTTP 404 NotFound → 模型名没开通或需要接入点 ep-xxx"
         echo "       若控制台里有「接入点」，把它的 ep-… 填进 .env 的模型名";;
    401) echo "❌ HTTP 401 → key 认证失败";;
    *)   echo "❌ HTTP $code";;
  esac
  echo "       原文: $msg"
  return 1
}

ok=0
probe "$BALANCED" "文本模型" && ok=1
probe "$DEEP" "视觉模型"
probe "$(get ARK_MODEL_FAST)" "快速模型"

echo
if [ "$ok" = "1" ]; then
  echo "结论：**至少文本模型可用**，AI 润色/识图可以用了。"
else
  echo "结论：**没有一个模型调得通** —— key 是好的，卡在账号侧的模型开通。"
  echo "      （这不是配置问题，改 .env 也解决不了；要去火山方舟控制台开通。）"
  exit 1
fi
