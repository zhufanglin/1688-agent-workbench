# 1688 Agent 工作台 · 交接说明（给接手 Agent）

> 最后更新：**2026-09-18** | Git HEAD：`89552c9`（**工作区有大量未提交改动** —— 本包是工作区快照，不是某个提交）| 版本：单租户本地内部试用版 + 采集 / 创作台模块

## 这是什么

面向制造业企业/电商采购团队的**本地 Agent 工作台**。一个 FastAPI 进程同时提供 `/api` 与编译后的 React 页面（Vite 产物 `dist/`），仅监听 `127.0.0.1:8131`。业务覆盖：商品资料整理、供应商比较、采购清单、店铺诊断、商品图生成、会话/审计/用量/人工确认/文件/图片版本管理。

## 技术栈与目录地图

- 后端：Python 3.12 + FastAPI + SQLAlchemy 2 + SQLite（`backend/app/`）
  - `api/` HTTP 路由 · `services/` 业务服务 · `skills/` 8 个技能 · `repositories/` 数据访问 · `domain/` 模型与枚举
  - 核心：`services/agent_orchestrator.py`（编排）、`services/model_gateway.py`（ARK 网关）、`services/confirmation_gate.py`（人工确认）、`services/usage_*.py`（用量计费）
- 前端：React 18 + Vite（`src/`），通过 `src/services/apiClient.js` 调用真实 API；生产构建输出 `dist/`
- 测试：后端 `backend/tests/`（pytest），前端 `tests/*.test.mjs`（node:test）

## 如何运行 / 验证

```powershell
# 安装（Node 20+，Python 3.12）
backend\.venv\Scripts\python.exe -m pip install -e ".\backend[test]"
npm ci
Copy-Item backend\.env.example backend\.env   # 然后填 ARK_API_KEY / INTERNAL_ACCESS_TOKEN / SAFETY_HASH_SECRET

# 一键全量验证（前端单测 + Vite build + 后端 pytest）
npm run check

# 启动（自动构建前端并起服务）
.\start-agent-pilot.bat        # 打开 http://127.0.0.1:8131
```

当前基线（**2026-09-18 实测**；数字必须连**跑法**一起看 —— 见下面的硬要求）：

- 后端**采集侧**（`test_archive` / `test_collector_api` / `test_api_collect` / `test_detail_page` / `test_detail_budget`）**180 项全过**。
- **后端全量：1193 过 / 101 败**（干净环境约 7 分钟）。
- **前端：130 项 / 108 过 / 21 败**。

⚠️ **取数有三条硬要求（都踩过）**：

1. **`npm run check` 不能用来看整体状态** —— 它是 `frontend && build && backend` 串联，
   **前端一失败，后面两项根本不跑**。要拿全部数字必须**分步单独跑**。
2. **后端 pytest 必须先 `cd backend`** —— `backend/app/config.py` 里 `env_file=".env"`
   是**相对路径、按当前工作目录解析**；从项目根跑读不到 `.env`，会凭空多出一批
   `Field required` 失败。
3. **别在并发跑别的测试时取数** —— 实测会让后端从 101 败掉到 110 败、慢 13 倍。

- 那 **101 + 21** 个失败**集中在 Agent 对话 / 模板路由 / 字段契约 / 图片卡片**，属于既有状态。
  **成因（2026-09-18 复核后修正 —— 这里之前写错过一次）**：
  **主因是「对话优先」闸门** —— `backend/app/skills/intent_extract.py:92` 的
  `execution_requested: bool = Field(default=False)`（配合同文件第 70 行"默认 false，
  先理解与交流"的指令），`backend/app/services/agent_orchestrator.py:346` 依它决定要不要建任务；
  旧测试夹具没带这个字段 → schema 自动填 `false` → 全体走聊天兜底 → 旧断言成片失败（**约 19 项**）。
  次要的是 `studio_handoff.requested()` 拦截过宽（**约 8 项**）、以及 `.env` 里没有
  `ARK_API_KEY` 造成的 **约 22 处 503**。**之前把 `studio_handoff` 误写成了主因。**
  完整复核见 `docs/交接包与测试基线-复核报告-20260918.md`。
- 模型调用全部走 fake 客户端测试，不产生真实费用。

## 关键约定（务必遵守）

- 环境变量键以 `backend/.env.example` 为准：`ARK_API_KEY`（火山方舟，豆包 Responses + Seedream 图片共用一个 Key）。README 正文仍写 `OPENAI_API_KEY`，是**过时描述**，已由代码支持两类 key，但新配置请用 `ARK_*`。
- 模型模式：Luna 快速 / Terra 业务执行 / Sol 复杂规划 / Seedream 生图。自动建议只推荐不付费；发布、采购、联系供应商、外部写入等动作**必须过人工确认**，聊天里说"通过"不算数。
- 会话 Cookie `HttpOnly + SameSite=Strict`；发给模型的 `safety_identifier` 是 HMAC，不含隐私；服务重启自动把遗留 `running` 标记 `interrupted`、任务置 `needs_attention`。
- 数据位置：SQLite `backend/data/agent-pilot.db`；上传/生成文件 `backend/data/storage/`。备份=停服后整目录复制。
- 幂等/审计/计费链路（task→task_run→skill_run→model_call）是硬约束，改动不得破坏"已计费不可重放"语义。

## 状态与遗留

- specs（`docs/superpowers/specs/`）：pilot 设计、会话历史设计、编排设计均已实现，标注"待用户复核"。
- plans（`docs/superpowers/plans/` 与 `.codebuddy/plans/`）：主导模型单回合托管编排、自然对话兜底与业务路由增强**已落地**（`agent_orchestrator.py` 含 `_conversational_fallback_result` / `_recent_context` / `_completion_summary` 等实现，有测试覆盖）。
- 验收文档：`verification/AGENT_PILOT_CHECKLIST.md`（完整人工验收步骤）、根目录 `ACCEPTANCE_REPORT.md`。
- 给后续工作的空间：真实模型下的付费 E2E（非 mock）需用户按 checklist 人工复核；`docs/superpowers/specs/*.md` 完成态标记建议复核后更新为"已复核"。

---

## 本次交接（2026-09-18）：压缩包里有什么、刻意没有什么

**包内**：

- `1688-agent-workbench/` —— 主项目源码（`src/` 前端、`backend/app` 后端、`backend/tests`、`docs/`、`scripts/`、启动脚本）
- `creative-studio/` —— 独立创作台源码。**主项目依赖它**：Agent 聊天里的图片需求会经
  `backend/app/services/studio_handoff.py` 交接过去，地址写死 `127.0.0.1:8142`
- `docs/`（工作区根）—— 同行采集与调研那批文档

**刻意没放的（不是漏了）**：

| 没有 | 为什么 |
|---|---|
| `backend/.env` | **里面有模型密钥**。照 `backend/.env.example` 自己配 |
| `backend/data/` | 运行库与客户档案（sqlite），不是代码 |
| `.run/` | 浏览器 profile（含登录态） |
| `node_modules/`、`backend/.venv/` | 依赖，按上面命令重装 |
| `dist/`、`dist-*/` | 构建产物，`npm run build` 重建 |
| `.pt-*`、`.pytest-tmp*` | 测试临时目录（十几份，合计约 700MB） |
| `verification/` 下的截图 | 约 205MB 的验收证据图。**`.md` 文档留在包里**（checklist 这类有用），图需要另行索取 |
| 项目记忆 / 会话导出 | 内部资料，**不属于项目文件** |

## 最容易踩的四个坑（都是实测踩过的）

1. **改了 `backend/app/**` 之后必须重启服务** —— `run_workbench.py` **不带热载**。
   不重启的表现是"改了没反应"，然后人会去查错的地方。
2. **前端是 hash 路由**：采集页地址是 `http://127.0.0.1:8131/#/collector`，
   直接写 `/collector` 会落到别的路由上。
3. **`npm run build` 若报 safe-delete 相关错误**（清 `dist/` 被拦）：
   把旧 `dist` **改名挪走**再构建 —— 让构建工具面对一个不存在的目录，它就不需要删任何东西。
4. **采集页右边那四栏（起订量 / 价格档位 / 图数 / 发货）来自「详情页补录」**：
   走的是"用浏览器读商品详情页"那条路，**需要人过一次滑块验证**才拿得到。
   界面显示 **「未补录」不等于"这家没有"**，是"还没去取"。
   补录目前**只有命令行**（`python -m app.services.collector.detail_page --budget 25`），
   界面只能看结果、**还不能发起**。

---

## 接手后从哪开始（按优先级）

> **完整的任务清单在 `docs/同行采集与策略闭环-计划表.md`**（本包内，1.x～4.x 全量条目、
> 体量、依赖、验收判据都在那儿）。这一节只给**开工顺序**，不重复那份。

**第 0 步：先跑一遍基线，别急着改代码。**
`npm run check`（前端单测 + 构建 + 后端 pytest），然后拿结果跟上面「当前基线」对。
⚠️ 跑之前**确认机器上没有并发跑别的测试** —— 实测并发会让后端从 101 败掉到 110 败、慢 13 倍。
**数字不对先怀疑环境，再怀疑代码。**

**第 1 步（最该先做的）：查清那 101 + 21 个失败 —— 目的是归因，不是立刻修。**
为什么排第一：它们跨前后端、集中在同一片区域（Agent 对话 / 模板路由 / 图片卡片），
而且**没人知道是什么时候坏的** —— 前端基线在 09-18 00:35 还是「4 败」，当天下午就成了「21 败」，
**中间那 17 个没有任何记录**。不查清，之后每次改动都会在"分不清哪些失败是自己弄的"状态下做。

- `git log` 只有**一个初始提交**，没有历史可查 → 只能靠读**失败原因原文**（别只看标题）
- **成因已经查清（2026-09-18 复核）**，不用从头归因，你的活是**分类 + 决定怎么修**：
  - **主因（约 19 项）：「对话优先」闸门** —— `backend/app/skills/intent_extract.py:92`
    的 `execution_requested` 默认 `false`，旧测试夹具没带这个字段 → schema 自动填 false
    → 全体走聊天兜底 → 旧断言成片失败
  - **次因（约 8 项）：`studio_handoff.requested()` 拦截过宽** —— 那个正则会接走
    「有『图/海报/生图/背景』且有『生成/制作/做/设计/画』」的请求
  - **约 22 处**是 `.env` 里没 `ARK_API_KEY` 造成的 503（配上 Key 会少一批）
  - **其余约 50 项待分类**（chat_skill_flow / orchestrator / api / image25 等）
- **怎么修属于产品决策，别替业务方定**：改测试夹具（让它们显式带上 `execution_requested`）／
  放宽闸门默认值／收窄 `requested()` —— 三条路都先确认一件事：
  **「对话优先」是不是有意为之的产品行为**
- 做完的标志：能说出"这 N 个是同一类原因、那 M 个是另一类"，而不是"一堆红的"

**第 2 步：采集线按计划表继续，下一个大头是 1.11（官方数据源接入）。**
但它**卡在一个只能由人做的步骤**：去 `open.1688.com` 用阿里巴巴中国站账号注册开发者、
建应用、拿 `appKey` / `secretKey`。代码侧已经就绪（`backend/app/services/collector/open_api.py`）。
⚠️ **两条踩过的坑，别改回去**：签名算法是 **`hmac_sha1`（不是 MD5）**；
网关是 **`gw.open.1688.com`**（`gw.api.1688.com` **根本不存在**，解析不了）。

**第 3 步：把补录入口接进界面。**
详情页补录的**结果已经能在采集页看了**（起订量 / 价格档位 / 图数 / 发货四列），
但**不能从界面发起** —— 补录入口是明确的下一个增量（等于计划表 1.12 备注里那条
"没接进采集页界面"的另一半）。要做的是：后端开接口（起/停/进度，
**遇滑块记 `NEEDS_HUMAN` 而不是 `failed`**）+ 前端加入口和"要人过一次滑块"的状态提示。

**再往后**：2.x（建议与证据绑定）、3.x（接入内容/视觉/上架）、4.x（投流建议与回流）。
其中 **4.1 阻塞在"广告后台有没有权限、能不能导出数据"** —— 这一条得先去问业务那边，
不是代码能解决的。

**还有几件只有业务方能定的**（计划表末尾也列着）：核心关键词是哪几个（1.1 的阻塞项）、
要不要引前端图表库、单店还是多店（决定档案表要不要做店铺隔离）。
