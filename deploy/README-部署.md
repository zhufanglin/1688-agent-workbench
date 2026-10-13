# 部署到 Ubuntu 22.04（含浏览器执行器）

这份文档面向一个明确目标：**在 Ubuntu 22.04 服务器上跑起整套东西，包括"写 1688 草稿"的执行器。**
执行器要一台真浏览器，所以这不是"起个 uvicorn"那么轻，中间有几处必须按顺序做。

---

## 先看一句：这件事的风险在哪

README 里写着：

> 当前 `127.0.0.1:8131` 运行方式只适合单机试用。项目尚未完成公网交付需要的个人账号与角色权限、
> HTTPS 反向代理、进程守护、生产数据库、自动备份和密钥轮换；**在这些能力落地前，不要直接把本机端口暴露到公网。**

这份部署包把其中几项补上了（HTTPS 反代、进程守护、备份、密钥），但仍然**没有**个人账号与角色权限——
现在还是一把共享口令（`INTERNAL_ACCESS_TOKEN`）当门。所以：

* **能用**：给一小撮信得过的人用，口令别外传；
* **别做**：直接把这个地址扔进群里、或者绑 `0.0.0.0` 直连公网。

还有一条更要紧的、跟钱和账号有关的：

**把执行器搬进机房，风控风险会明显上升。** 仓库里那份 `launch_1688_browser.py` 记着当初的实测结论——
内置的 Chrome-for-Testing 会被淘宝/1688 风控拦、滑块怎么都过不去，必须真 Chrome + 真用户资料。
服务器的 IP 段（机房/云厂商）本身就更"可疑"，**可能出现"本机怎么都行、服务器上老是弹验证"**。
真出现了，退路有两条：把执行器留在办公室那台机器上（后端搬上去、CDP 指向内网那台），
或者给服务器配固定住宅代理。**先做好这个心理准备，别以为搬上去就一劳永逸。**

---

## 0. 需要准备

| 项 | 说明 |
|---|---|
| 服务器 | Ubuntu 22.04 x86_64，**建议 2 核 4G 起**（Chrome 本身就吃内存），磁盘 40G+ |
| 域名 | 已解析到服务器 IP。**如果要走 HTTPS，国内服务器需要域名已备案** |
| 权限 | 能 sudo；开放 22 / 80 / 443，**不要**开放 9222 和 5900 |
| 本机 | 已有的这份代码 + 能 `npm run build` 出 `dist/` |

---

## 1. 把代码放上去

```bash
# 服务器上
sudo mkdir -p /opt/1688-agent && sudo chown "$USER" /opt/1688-agent
```

从你那台机器同步（**排除本地的数据与虚拟环境**，它们不该覆盖服务器的）：

```bash
rsync -av --delete \
  --exclude 'backend/.venv' --exclude 'backend/data' --exclude 'backend/.env' \
  --exclude 'node_modules' --exclude '.git' --exclude 'dist-tmp' \
  "C:/Users/30290/Desktop/电商部署/1688-agent-workbench/" \
  user@服务器:/opt/1688-agent/
```

---

## 2. 一键装环境

```bash
sudo bash /opt/1688-agent/deploy/scripts/install_ubuntu.sh
```

它做的事（都能重复跑）：

1. apt 装系统包。**其中 `libgl1` `libglib2.0-0` 是给 opencv 的、`libnss3` 那一串是给 Chrome 的**——
   少一个的表现分别是"`import cv2` 崩"和"Chrome 起来就闪退"，都很难从日志看出原因。
2. 装 Python **3.12**。22.04 自带的是 3.10，而项目 `requires-python = ">=3.12"`。
3. 装**真 Chrome**（`google-chrome-stable` 的官方源），不是 Chromium——理由见上面风险那段。
4. 建用户 `1688agent`、目录、venv，装 `deploy/requirements.txt`，
   并**当场验一次 `import cv2`**（把系统库的问题在装的时候暴露，而不是跑起来才炸）。
5. 生成 `backend/.env`：随机口令 + 随机 hash 密钥，权限 600。
6. 装两个 systemd 单元。

---

## 3. 同步前端产物

前端的 `dist/` 是被 gitignore 的，服务器不会自己长出来；缺了它服务会**拒绝启动**（并明确告诉你缺什么）。

```bash
# 本机
cd "C:/Users/30290/Desktop/电商部署/1688-agent-workbench"
npx vite build --outDir dist-tmp && cp -r dist-tmp/. dist/ && rm -rf dist-tmp

# 同步到服务器
rsync -av --delete dist/ user@服务器:/opt/1688-agent/dist/
```

> 为什么不直接在服务器 `npm run build`：这台机器上有一套 npm/vite 的既有约定和坑，
> 服务器上再装一套 Node 只是多一处会坏的地方。**构建在本机做，产物同步上去**。

改完 `backend/.env` 里该填的（`ARK_API_KEY` 等），然后自检：

```bash
cd /opt/1688-agent/backend
/opt/1688-agent/backend/.venv/bin/python /opt/1688-agent/deploy/run_server.py --check
```

### ARK（AI 润色 / 识图）怎么确认真的能用

改 `.env` 里的 `ARK_API_KEY` **前先 `cp -a` 备份**，改完 `systemctl restart 1688-workbench`，然后：

```bash
bash /opt/1688-agent/deploy/scripts/check_ark.sh
```

它分两关：第 1 关认证（`GET /models`）、第 2 关拿 `.env` 里配的三个模型各发一次真实请求。
**只看第 1 关会误判** —— 认证通过 ≠ 有模型权限。报错语义：

| HTTP | 含义 | 怎么办 |
|---|---|---|
| 401 | key 格式不对 | 换 key（可能给错了别家的 key） |
| **403** | **模型存在，但账号没开通** | 去方舟控制台开通模型（**换模型名没用**） |
| 404 | 模型名不对 / 需要接入点 `ep-xxx` | 改 `ARK_MODEL_*` 的名字 |

**判"key 有没有效"要配一个假 key 做对照** —— 有些接口拿假 key 也返回 200，那种返回证明不了任何事。

`check_ark.sh` 通了只说明**模型可调**；要确认**应用里**能用（请求体封装、图片上传那条链），
再走一遍真实路由：`GET /api/listing-assist/title/status` 应回 `{"available":true}`。

---

## 4. 起浏览器

```bash
sudo systemctl enable --now 1688-chrome
sudo systemctl status 1688-chrome --no-pager
curl -s http://127.0.0.1:9222/json/version   # 能返回 JSON 就对了
```

它会起三样：Xvfb（虚拟屏）、x11vnc（让人能看见画面）、真 Chrome（开 CDP，只绑 127.0.0.1）。

---

## 5. 首次登录 1688（这步绕不过去）

Chrome 跑在虚拟屏上，你要**亲眼看着它**才能扫码/过滑块。用 SSH 隧道把 VNC 接到自己电脑：

```bash
# 在自己电脑上
ssh -N -L 5900:127.0.0.1:5900 user@服务器
```

然后用任意 VNC 客户端连 `127.0.0.1:5900`（macOS 自带的"屏幕共享"就行，Windows 用 TightVNC/RealVNC）。
你会看到服务器上那块虚拟屏。在里面：

1. 打开 `https://work.1688.com/`，扫码登录；
2. 如果弹滑块验证，就在这个画面里把它划过去（这就是为什么不能纯 headless）；
3. 登录成功后，**随便打开一条草稿页确认能看到内容**，然后关掉 VNC 连接即可。

登录态存在 `/var/lib/1688-agent/chrome-profile` 里，重启机器/服务都不用重新登。
**过期了会怎样**：执行器报登录失效/找不到元素，界面上的表现是草稿页打不开——
这时重复第 5 步再登一次即可。这一步**没有自动化**，也不该有：滑块验证交给程序去过，
等于主动触发风控。

---

## 6. 起服务 + 反代 + HTTPS

```bash
sudo systemctl enable --now 1688-workbench
sudo systemctl status 1688-workbench --no-pager
curl -s http://127.0.0.1:8131/api/health
```

nginx：

```bash
sudo cp /opt/1688-agent/deploy/nginx/1688-workbench.conf /etc/nginx/sites-available/
sudo vim /etc/nginx/sites-available/1688-workbench.conf   # 改 server_name 为你的域名
sudo ln -sf /etc/nginx/sites-available/1688-workbench.conf /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

证书：

```bash
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d workbench.example.com
```

**HTTPS 通了之后，改一行配置**（`backend/.env`）：

```bash
SESSION_COOKIE_SECURE=true
```

```bash
sudo systemctl restart 1688-workbench
```

它的作用：让会话 cookie 带上 `Secure` 标记，浏览器就只在 HTTPS 上回传它。
默认是 `false`，因为本机 `http://127.0.0.1` 那种单机试用下开了它**会直接登不上**
（而且报不出原因，只是"输了口令还是没登录"）。**正式对外就该是 true。**

> 反过来说：如果你哪天为了排查直连 `http://服务器:8131`，会登不上——那不是口令错了，
> 是 cookie 不肯走明文。要么临时把它改回 false，要么老实走域名。

**两个 nginx 参数是必须改的，改了才能用**（配置里已经写好，这里说清为什么）：

| 参数 | 默认 | 为什么必须改 |
|---|---|---|
| `client_max_body_size` | 1m | 上传图片上限 50MB，默认值会在 nginx 就被 413 拦掉，**界面上看不出是 nginx 干的** |
| `proxy_read_timeout` | 60s | 查平台类目、AI 识图这些要十几秒到两三分钟，默认值会 504——表现成"这功能时好时坏" |

---

## 7. 体检

```bash
bash /opt/1688-agent/deploy/scripts/preflight.sh
```

逐项检查：venv/Python 版本、opencv 能否 import、前端产物、`.env` 有没有留占位值、
`SESSION_REQUIRED` 是不是 true、CDP 通不通、两个 systemd 服务在不在跑、
健康检查、磁盘余量。**全 OK 才算装完。**

---

## 8. 日常运维

```bash
# 看日志
journalctl -u 1688-workbench -f
journalctl -u 1688-chrome -f

# 改了后端代码之后
sudo systemctl restart 1688-workbench

# 改了前端 → 本机重新 build → rsync dist/（不用重启后端）

# 备份（crontab 里挂上，见 backup-data.sh 头部注释）
bash /opt/1688-agent/deploy/scripts/backup-data.sh
```

**一条硬约束**：同一份 `storage_dir` **只能有一个进程**用它（代码里用文件锁保证，
Windows 走 msvcrt、Linux 走 fcntl）。所以：

* 不要给 uvicorn 加 `--workers`；
* 不要同时跑两个 systemd 实例；
* 报错文案就是"同一 storage_dir 只能运行一个…服务"——看到它说明你起了两个。

---

## 9. 这些地方如果没做，会怎么坏（故障对照表）

| 症状 | 真正的原因 |
|---|---|
| 服务起不来，日志说 `internal_access_token` 相关 | `.env` 缺 `INTERNAL_ACCESS_TOKEN` / `SAFETY_HASH_SECRET`（它们没有默认值） |
| 服务拒绝启动，提示缺 `dist/index.html` | 忘了同步前端产物（第 3 步） |
| 页面打开是 404 / 白屏 | nginx 指向的端口不对，或 `dist/` 没同步 |
| 上传图片报错、界面无提示 | nginx `client_max_body_size` 还是默认 1m |
| 查类目/AI 时不时失败一次 | nginx `proxy_read_timeout` 太短（默认 60s） |
| 执行器说 offline / 找不到浏览器 | `LISTING_BROWSER_CDP_PORT` 是 0，或 Chrome 没起、CDP 不通 |
| 草稿页能打开但点不动、提示登录 | 1688 登录过期，重做第 5 步 |
| 老是弹滑块验证 | 机房 IP 的风控，见开头"风险在哪"那段 |
| 报"同一 storage_dir 只能运行一个…服务" | 起了两个进程（检查有没有多加 `--workers`） |

---

## 10. 还没做的（别以为是做完了）

* **个人账号与角色权限**：现在是一把共享口令，谁有口令谁就是同一个身份，没有操作归属；
* 密钥轮换、审计日志导出；
* 生产数据库（现在还是 SQLite 单文件）；
* 多机部署（当前架构就是单机：执行器、浏览器、数据都在同一台）。
