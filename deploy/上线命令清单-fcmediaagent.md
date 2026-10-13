# 上线命令清单 —— 阿里云 `fcmediaagent.com`

> **状态：准备好但还没执行。** 每一条都是照着 2026-09-15 从控制台实读到的这台机器写的。
> **整份清单没在真机上跑过**，第一次执行大概率要现场改一两处，报错贴回来即可。

## 这台机器（实读，不是猜的）

| 项 | 值 |
|---|---|
| 实例 | `i-7xvgduhoh1tminoks0zt`（`launch-advisor-20260903`） |
| 地域 | 华南3（广州）A → **中国内地，域名必须 ICP 备案** |
| 规格 | `ecs.e-c1m2.2xlarge` = **8 核 / 16 GiB** |
| 镜像 | `ubuntu_22_04_x64_20G_alibase_20260810`（**Ubuntu 22.04 64 位**） |
| 公网 / 私网 | `8.163.59.118` / `172.21.252.247` |
| **公网带宽** | **3 Mbps 按固定带宽**（上行 ≈ 375 KB/s） |
| 到期 | **2026-12-04**（释放保护已开） |
| 安全组 | `sg-7xvg81j9pn6vjm8a3uor`，9 条规则，来源全是 `0.0.0.0/0` |

---

## 阶段 0：先看清这台机器上已经跑着什么（**只读，5 条命令**）

为什么必须先做：安全组里除了系统建的 22/80/443/ICMP，还有**五条手动加的**
（`3000` `5173` `8080` `8888` `9000`）。有人在这台机器上跑过别的东西 ——
**别在不知道的情况下抢端口、抢 systemd 名字、抢磁盘。**

```bash
sudo -i
hostname && uname -a && lsb_release -a
nproc && free -h && df -h /
ss -lntp                                  # 谁在占端口
systemctl list-units --type=service --state=running --no-pager | head -40
which docker nginx python3.12 google-chrome google-chrome-stable 2>/dev/null
```

**判据**：把 `ss -lntp` 的输出对上那五个端口。若 8080/9000 已被占，
下面的服务端口不要跟它们撞（清单里用的是 **8131**，目前没人占）。

---

## 连通性实测（2026-09-15 14:35，从我这边探测）

| 端口 | 安全组 | 实际响应 | 说明 |
|---|---|---|---|
| **22** | 放行 | **通** | sshd 在跑 → 隧道方案可行 |
| 80 | 放行 | 已拒绝 | 放行了但**机器上没有服务** |
| 443 | 放行 | 已拒绝 | 同上 |
| **3000** | 放行 | **通** | ⚠️ **机器上有服务在听** —— 别抢 |
| 5173 | 放行 | 已拒绝 | 放行了但没服务 |
| 8080 | 放行 | 已拒绝 | 放行了但没服务 |
| 8888 | 放行 | 已拒绝 | 放行了但没服务（宝塔**没在跑**） |
| 9000 | 页面上有放行规则 | **超时** | ⚠️ **对不上**，见下 |
| 8131 | 不在规则里 | 超时 | 预期如此 → 必须走 SSH 隧道 |

**"已拒绝"和"超时"是两件不同的事**，值得分清：
* **已拒绝（RST）** = 包到了机器、机器说"没人听这个端口" → 安全组放行、只是没服务；
* **超时** = 包被**静默丢掉** → 安全组（或别的防火墙）没放行。

**一处对不上要说明**：`9000` 在安全组页面上明明有一条"业务端口9000 / 允许"的规则，
实测却是超时（被丢）。我没有查清原因（可能规则在另一个方向、或另有防火墙）。
**不影响我们的方案**（走 22 隧道），但你要用 9000 时先自己验一下。

**由此得出的建议**：`80 / 443 / 5173 / 8080 / 8888` 这五个是**纯暴露、无收益**
（放行了但没服务）——建议直接从安全组删掉。`3000` 上有东西在跑，**动手前先查清是什么**。

---

## 阶段 0.5：给这次部署授权一把专用密钥（**要你在服务器上做一次**）

本机原来**完全没有 SSH 配置**（`~/.ssh/` 都不存在），所以没法连上去。
我已经生成了一把**只用于这次部署**的密钥：`~/.ssh/fcmediaagent_deploy`（私钥留在我这边，不外传）。

**你要做的**：用你平时的登录方式（或阿里云控制台的「远程连接」）进服务器，粘这两行：

```bash
mkdir -p ~/.ssh && chmod 700 ~/.ssh
echo 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIF2+6l1tXzIMJuY+z8sFYGgcqqNoO/YEQU4FlrfL9jer workbuddy-deploy-fcmediaagent' >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
```

然后我从本机验证（不用你输密码）：

```bash
ssh -i ~/.ssh/fcmediaagent_deploy -o StrictHostKeyChecking=accept-new \
    root@8.163.59.118 'hostname; whoami; uptime'
```

**两点说明**：
* 用户名我先按 `root` 试。**如果你平时不是用 root 登录的，告诉我实际用户名**，
  上面的命令和 `authorized_keys` 都换成那个用户的家目录。
* 不用了随时可以在服务器上把那一行从 `authorized_keys` 删掉，密钥立刻失效。

---

## 阶段 1：系统与依赖

```bash
apt update && apt -y upgrade
apt -y install curl git ca-certificates gnupg unzip rsync xvfb x11vnc \
    libgl1 libglib2.0-0 fonts-noto-cjk \
    libnss3 libatk-bridge2.0-0 libatk1.0-0 libcups2 libdrm2 libgbm1 \
    libasound2 libpangocairo-1.0-0 libxkbcommon0 libxcomposite1 libxdamage1 \
    libxfixes3 libxrandr2 libgtk-3-0
```

**为什么一次装齐**：少一个的表现都极隐蔽（Chrome 起不来只报一句 `error while loading
shared libraries`）。`libgl1`/`libglib2.0-0` 是 `opencv` 要的，`fonts-noto-cjk`
缺了中文页面全是方块 —— 而我们是靠**页面文字**判断状态的。

**3 Mbps 的现实**：这一堆约 100–200MB，按 375 KB/s 算要 **5–10 分钟**。
耐心等，别以为卡死了。

Python 3.12（22.04 自带 3.10，而项目要求 `>=3.12`）：

```bash
add-apt-repository -y ppa:deadsnakes/ppa && apt update
apt -y install python3.12 python3.12-venv python3.12-dev
```

Chrome（**必须是官方真 Chrome**，不是 Chromium、不是 Chrome-for-Testing ——
实测内置那个会被 1688 风控拦，滑块怎么都过不去）：

```bash
install -d -m 0755 /etc/apt/keyrings
wget -qO- https://dl.google.com/linux/linux_signing_key.pub \
  | gpg --dearmor > /etc/apt/keyrings/google-chrome.gpg
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/google-chrome.gpg] \
http://dl.google.com/linux/chrome/deb/ stable main" > /etc/apt/sources.list.d/google-chrome.list
apt update && apt -y install google-chrome-stable
google-chrome-stable --version
```

---

## 阶段 2：代码与后端

```bash
useradd -m -s /bin/bash appuser 2>/dev/null || true
mkdir -p /opt/1688-agent && chown appuser:appuser /opt/1688-agent
```

把项目同步上去（**不含** `.venv/`、`node_modules/`、`.git/`；
**要含** `dist/` 和 `backend/data/` —— 这两个被 gitignore，但运行时必须有）。

**本机没有 `rsync`**（实测），所以用 `tar` 走 ssh 管道，或用 `scp -r`：

```bash
# 在【本机 bash】执行。先打包再传，比 scp -r 快得多（小文件多）。
cd "/c/Users/30290/Desktop/电商部署/1688-agent-workbench"
tar czf - \
  --exclude='.venv' --exclude='node_modules' --exclude='.git' \
  --exclude='__pycache__' --exclude='*.pyc' \
  . | ssh -i ~/.ssh/fcmediaagent_deploy root@8.163.59.118 \
      "mkdir -p /opt/1688-agent && tar xzf - -C /opt/1688-agent"
```

```bash
# 服务器上核对一下关键文件都在（少一个都会在启动时才报错）
ls -la /opt/1688-agent/dist/index.html \
       /opt/1688-agent/backend/data /opt/1688-agent/backend/pyproject.toml
```

**3 Mbps 的现实**：数据本身不大（源码 + `dist/` + `data/` 一般几十 MB），
但按 375 KB/s 算也要一两分钟。**图片素材（那 152 张）先别传** ——
素材是本地整理资料用的，服务器上跑执行器不需要。

```bash
# 服务器上
cd /opt/1688-agent
python3.12 -m venv backend/.venv
backend/.venv/bin/pip install -U pip
backend/.venv/bin/pip install -r deploy/requirements.txt
backend/.venv/bin/python -c "import fastapi, uvicorn, cv2, openai; print('依赖 OK')"
```

配置（**这两项没有默认值，缺了服务起不来**）：

```bash
cp deploy/env.example backend/.env
python3 -c "import secrets; print('INTERNAL_ACCESS_TOKEN=' + secrets.token_urlsafe(32))" >> backend/.env
python3 -c "import secrets; print('SAFETY_HASH_SECRET=' + secrets.token_urlsafe(32))"  >> backend/.env
vim backend/.env        # 按注释逐项核对
chmod 600 backend/.env
```

自检（会明确告诉你缺什么）：

```bash
backend/.venv/bin/python deploy/run_server.py --check
```

systemd（`run_server.py` 里**强制 `session_required=True`**。
服务器**不要**直接用本机那个 `run_workbench.py` —— 它把登录名/密码写死成
`admin`/`admin123`，那是单机试用的凭据，不该是长期在线服务的大门）：

```bash
cp deploy/systemd/1688-workbench.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now 1688-workbench
systemctl status 1688-workbench --no-pager
curl -s http://127.0.0.1:8131/api/health
```

**登录界面要输什么（这里有个反直觉的点，先看了免得白试）**

`verify_login()` 只有两种分支（`backend/app/services/session_service.py:62`）：
`login_username` **有值**就走「用户名 + 密码」，**没值**就走「内部访问口令」。
**两条路是互斥的**，`backend/tests/test_admin_login.py` 明确锁定了这一点
（设了 `login_username` 之后，拿口令去打必须是 401）。

- **本机**的 `run_workbench.py` 把 `login_username="admin"` / `login_password="admin123"`
  写死了 → 本机登录输 `admin` / `admin123`。
- **服务器**（2026-09-16 起）为了给客户演示，在 `backend/.env` 里**加上了**
  `LOGIN_USERNAME` / `LOGIN_PASSWORD` → 走「用户名 + 密码」分支，
  登录页上那个「账号 / 密码」框才是通的。
  **`INTERNAL_ACCESS_TOKEN` 从此不再是登录凭据**（它还在 `.env` 里，但 `verify_login`
  已经不会拿它认人了）。

> 为什么必须这样：登录页 `public/login.html` **只有账号 + 密码两个输入框**，
> 没有口令入口。所以只要 `LOGIN_USERNAME` 是空的，**用户在那个页面上怎么填都登不进去**
> （`verify_access_token("")` → False → 报"账号或密码错误"）。

```bash
# 改登录账号密码（改完重启）
sed -i 's|^LOGIN_USERNAME=.*|LOGIN_USERNAME=你要的账号|' /opt/1688-agent/backend/.env
sed -i 's|^LOGIN_PASSWORD=.*|LOGIN_PASSWORD=你要的密码|' /opt/1688-agent/backend/.env
systemctl restart 1688-workbench
```

还有一处会让人误判成"口令错了"：`.env` 里 `SESSION_COOKIE_SECURE`
如果是 `true`，走明文 `http://127.0.0.1:8131` 时浏览器**不回传 cookie**，
表现成"口令明明对、就是登不上"。这是有意为之（HTTPS 时才该开）——
现在的 SSH 隧道方案是明文 HTTP，所以它必须是 `false`。

---

## 阶段 3：浏览器层 + 人工接管通道

```bash
cp deploy/scripts/start-chrome.py /opt/1688-agent/deploy/scripts/
cp deploy/systemd/1688-chrome.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now 1688-chrome
curl -s http://127.0.0.1:9222/json/version | head -c 200
```

**接管通道**（x11vnc 只绑 `127.0.0.1`，走 SSH 隧道进去）：

```bash
# 在【你自己的电脑】上执行，不是服务器上：
# ⚠️ 左边那个端口必须换成本机空闲的 —— 你这台机器上 8131 **已经被本机工作台占着**
#    （`netstat -ano | grep :8131` 能看到 LISTENING），用 8131 会直接
#    "bind: Address already in use" 起不来。实测 18131 可用。
ssh -L 5900:127.0.0.1:5900 -L 18131:127.0.0.1:8131 root@8.163.59.118
```

然后：VNC 客户端连 `127.0.0.1:5900` → 看到服务器上 Chrome 的真实画面 →
**人工登录 1688（扫码）**。登录态存在持久 profile 里，后面复用。

**这一步必须你本人做，而且只有这一步。** 登录和滑块永远不自动化 ——
交给程序去过验证等于主动告诉风控"我是机器人"。

**关于隧道端口**：一行 SSH 同时把界面和 VNC 都开好，之后本机浏览器打开
**`http://127.0.0.1:18131`** 就是服务器上的工作台。
左边端口随便挑一个本机没用着的（`18131` 实测可用；`8131` 不行，见上面）。
**不需要给安全组加任何规则**（22 已经开着）。

**登录时填什么：`INTERNAL_ACCESS_TOKEN`，不是 `admin`/`admin123`。**
服务器走 `deploy/run_server.py` + `backend/.env`，`.env` 里没有 `LOGIN_USERNAME`，
于是 `verify_login()` 走「内部访问口令」分支。取出它：

```bash
ssh root@8.163.59.118 'grep ^INTERNAL_ACCESS_TOKEN= /opt/1688-agent/backend/.env'
```


---

## 阶段 4：只读验证 —— **这是分水岭**

```bash
cd /opt/1688-agent
backend/.venv/bin/python scripts/read_draft_state.py 6aa66093e4b0b49e2e8873c4
```

它只读、不写。**过了它**，说明"服务器上能看见平台页面"，后面失败只可能是"写"的问题；
**过不了**，后面全是白费，先在这一步解决。

同时要在这里观察**风控**——机房 IP 比住宅 IP 可疑得多，
第一次被拦大概率就发生在服务器上第一次打开 1688 页面时。

---

## 阶段 5：写草稿 E2E（人工在旁边）

跑 `scripts/run_create_draft_3c.py` 新建一条草稿。**不发布。**

---

## 阶段 6：ICP 备案（**这是唯一卡时间的一步，尽早开始**）

### 我们的实际情况（实测）

| 项 | 值 | 影响 |
|---|---|---|
| 域名 | `fcmediaagent.com`，状态 `active` | ✓ |
| 注册时间 / 到期 | 2026-09-04 / **2027-09-04** | ✓ 管局要求距到期 >45 天 |
| **注册商** | **`Cloud Yuqu LLC`**（IANA 3824），NS 在 `NS3/NS4.WEST.CN` | ⚠️ **域名在西部数码注册，不是阿里云** |
| 备案服务码 | 该实例 `0/5`（用过 0 个；一个实例最多 5 个，每个只能用一次） | 还没用过 |

**关键规则（阿里云官方原文）**：
> **非阿里云注册的域名：需要等待 2~3 天，域名入库后再提交备案申请。**

也就是说 —— **不是"点一下就开始"，而是先提交域名核验、等 2~3 天入库**。
这条正好卡住我们（域名在西部数码）。**所以这一步今天就该启动。**

### 域名必须同时满足（官方原文）

- 通过**工信部批复的域名注册服务机构**注册或管理；
- 顶级域名已获工信部批复（`.com` ✓）；
- **在有效期内**；
- **已完成实名认证，且实名信息与备案主办单位一致**（这条最容易翻车：
  个人备案要求域名持有人与主办者一致；企业备案要求与主办单位或主体负责人一致，
  且证件类型吻合）。

### 流程与时长（官方原文）

```
① 填写信息（阿里云账号 + 上传资料）
② 阿里云初审        1~2 个工作日，会打电话核验
③ 工信部短信核验     初审通过后约 5 分钟收到短信，**必须在 24 小时内完成**
④ 管局审核          最长约 20 个工作日
⑤ 备案成功          下发备案号，然后还要做**公安联网备案**
```

**整体约 3~22 个工作日。** 备案订单**有效期 45 天**，超期自动删除。

### 材料

- 个人：身份证扫描件/照片（负责人要**人脸核验**）
- 单位：营业执照/组织机构代码证 + 负责人证件
- **网站备案真实性核验单**：在备案流程的「上传资料」页面**下载对应省市的模板**
  （不要用别处下载的模板，各省要求不一样）
- 视管局可能还要：**域名证书**（要去**西部数码**下载，因为域名在那儿注册）、
  法人授权委托书、居住证等

### 另外两条要提前知道

- **只能用阿里云中国站账号**（国际站账号不支持备案）。
- **只备案主域名**（`fcmediaagent.com`）即可，其下子域名无需额外备案。

### ⚠️ 一处我观察到的变化，需要你确认

14:05 我读「可备案实例管理」时，那台实例列在表里（`0/5`）；
14:45 再读，变成 **「没有查询到符合条件的记录」**。**原因我没查清**——
可能你已经启动了备案流程（服务码被占用）、可能控制台的地域上下文变了、
也可能别的。**你自己进控制台确认一下**，别只看我这句话。

### 备案之后再做

- 域名解析 `fcmediaagent.com` → `8.163.59.118`
- nginx 反代 + certbot 证书
- 两处 `secure=False` 的 cookie 打开（`SESSION_COOKIE_SECURE=true`）

---

## 要改的三处（部署包与真机对不上）

1. **文档里的域名占位 `workbench.example.com` 要换成 `fcmediaagent.com`**，
   而且第 6 阶段要整体推迟到备案下来 —— 前面 1–5 阶段用 IP + SSH 隧道就够。
2. **文档里"临时直连 `http://服务器:8131` 排查"那条建议，在这台机器上做不到** ——
   `8131` **不在安全组里**。要么加规则，要么老实走隧道。建议走隧道（不加规则更安全）。
3. **要提醒收一收多出来的端口**：`8888`（宝塔面板默认端口）和 `5173`（Vite 开发服务器
   默认端口）**对全网开放**是公认的高危面。部署之后如果不用了，建议删掉这两条规则；
   `22` 也建议限制到你自己的出口 IP，而不是 `0.0.0.0/0`。

---

## 副作用预告（提前说，免得到时候意外）

- 服务器上会新增：`/opt/1688-agent`、两个 systemd 单元、一个 `appuser`、一个 venv。
- **不动**那五个已经开着的端口和跑在上面的东西。
- **不动** `backend/data/` 里的既有数据（是同步过去的副本，不是覆盖线上）。
- 第一次真机跑通之前，**不会**碰你的店铺（阶段 5 才写，而且只写草稿）。
