# 方舟模型与上架资料接口交接

更新：2026-09-13（北京时间）。接收方：正在接入前后端的 Agent。

后续进展：GLM 与 DeepSeek 的准确 ID 已核实，两个固定短文本请求已于 2026-09-13 成功验通；资料 HTTP 包装也已在共享源码出现。最新实现边界和调用证据见 [ARK_LISTING_MODEL_STATUS.md](ARK_LISTING_MODEL_STATUS.md)。下文保留初次交接时的实现快照，不应将“尚未验通/尚无 HTTP”视作最新状态。

本文是当前代码说明及建议接口契约，不代表新增 HTTP 接口已实现。本次仅新增本文档，不修改接收方正在编辑的前后端代码，也不修改密钥或模型配置。下文“现有”来自本次源码核对，“建议”由接收方实现并验证后才能供前端调用。

## 1. 当前可确认的事实

- 已在用户登录的火山方舟北京区域「开通管理 → 语言模型」核实：GLM-5.3-Flash、DeepSeek-V4-Pro正式版、DeepSeek-V4-Flash正式版、Doubao-Seed-2.0-mini、Doubao-Seed-2.0-lite、Doubao-Seed-2.1-pro 均显示已开通。
- 开通状态不等于具体模型 ID 已配置、不等于 API 调用成功、不等于已支持工具调用或浏览器控制。智谱和 DeepSeek 的准确 API model ID 尚未从调用示例核实，不要按展示名称猜测。
- 本次未读取密钥，未进行模型连通性或付费调用测试。控制台“安心体验”已开启，适用模型额度用尽会暂停；不要为了联调自行关闭。
- 1688 浏览器访问在本会话曾被工具安全策略明确拒绝。现阶段交接的是本地资料准备和模型建议能力，不得通过其他浏览器、脚本或 Agent 绕过该拒绝，也不得把本地预览描述成真实上架。

## 2. 建议模型分工

这是待实测的初始路由，不是已验证的模型排名。一次任务只调用所需角色，不默认轮流调用所有模型。

| 业务角色 | 候选模型 | 工作 | 当前接入状态 |
|---|---|---|---|
| `extract` | Doubao-Seed-2.0-mini | 整理用户已有文字、提取字段 | 现有 fast 配置指向该系列；本次未验通 |
| `vision` | Doubao-Seed-2.0-lite | 图片/截图理解、发现资料不一致 | 存在独立视觉配置；通用 ModelGateway 不接受图片 |
| `planner` | GLM-5.3-Flash | 整理步骤、资料建议、分析异常 | 已开通；具体 ID、协议、工具参数待验证 |
| `reviewer` | DeepSeek-V4-Pro正式版 | 复杂文字规则、冲突复核 | 已开通；具体 ID、协议待验证，不预设视觉支持 |

上传、数值校验、文件哈希、状态落库由确定性后端代码负责。模型不得补造材质、认证、价格、库存、发货承诺或店铺类目 ID。先做本地资料建议，真实浏览器执行不在本轮接口范围。

## 3. 已有代码与接口

路径均相对项目根目录 `1688-agent-workbench`。

| 文件/接口 | 已有行为 | 对接注意 |
|---|---|---|
| `backend/app/config.py` | Settings 环境配置 | 下面列出的旧配置应保持兼容 |
| `backend/app/services/model_gateway.py` | `ModelGateway.run(ModelRunRequest)` | 仅纯文本 Responses 调用，无工具执行循环 |
| `backend/app/domain/schemas.py` | 模型请求/结果结构 | 是 Python 内部类型，不是独立 HTTP 路由 |
| `GET /api/models` | 三档模型目录 | `availability: unchecked`；不执行连通性检查 |
| `POST /api/session` | 用内部访问口令建立 Cookie 会话 | 请求 `{"access_token":"用户输入的内部口令"}`；不是方舟 API Key |
| `GET /api/session` | 查询本地会话 | 新接口复用现有会话中间件 |
| `GET /api/budget` | 本地预算台账状态 | 不能代替方舟余额/免费额度查询 |
| `backend/app/services/listing_offline/core.py` | 商品校验、计划、HTML、SQLite | 目前没有对应 HTTP 路由 |

当前环境配置名与源码默认值（不是已读取的 `.env` 实际值）：

```text
ARK_API_KEY=<仅后端配置；本文不包含凭证>
ARK_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
ARK_MODEL_FAST=doubao-seed-2-0-mini-260428
ARK_MODEL_BALANCED=doubao-seed-2-0-lite-260428
ARK_MODEL_DEEP=doubao-seed-2-1-pro-260628
ECOMMERCE_VISION_MODEL=doubao-seed-2-0-lite-260428
```

建议单独增加业务角色配置，例如 `ARK_AGENT_PLANNER_MODEL`、`ARK_AGENT_REVIEWER_MODEL`；这些变量当前不存在，必须先加 Settings 字段才会生效。不要直接替换三档旧配置，影响现有聊天与预算映射。密钥不进入前端代码、URL、接口响应、日志或本文档。

现有 `ModelRunRequest` 字段：`conversation_id`、可选 `task_run_id` / `skill_run_id`、`model_mode`、`reasoning_effort`、`input_items`、`safety_identifier`。

- 三档执行模式：`manual-luna` / `manual-terra` / `manual-sol`，对应 fast / balanced / deep；这些是本地模式名，不是方舟模型 ID。
- `auto-preview` 不执行模型调用。
- 当前只接受 `{"role":"user","content":"纯文本"}` 这类消息；图片或附加字段会被拒绝，输入限制 32 KiB。
- 当前网关使用 `client.responses.create`，输出上限 4096，`store=False`，关闭 caching。`low` 映射 thinking disabled，其余允许值映射 enabled；不能宣称实现了各档原生推理强度。
- 不能直接把这组 Responses / thinking / caching 参数套给新模型；先核实方舟托管版本支持的协议，必要时实现独立适配器。
- 现有预算守卫在调用前预留额度；客户端自动重试已关闭。新角色必须纳入预算规则、失败记录和用量记录。

现有 `ModelRunResult`：`response_id`、`model`、`output_text`、`usage`、`latency_ms`、`raw_status`。`usage` 包含 input/output/cached_input/reasoning/total tokens。新增适配器遇到上游不返回用量时应标记未知，不能把缺失记作免费调用。

## 4. 本地资料模块可直接复用的函数

```python
from app.services.listing_offline.core import (
    validate_product, build_plan, render_preview, TaskStore,
)

issues = validate_product(product, material_root)  # list[str]
# 必须无 issues 才能继续；build_plan 本身不做校验
plan = build_plan(product)                       # list[dict]
html = render_preview(product, plan)             # 已转义的 HTML 字符串
store = TaskStore(database_path)
task_id = store.create(product)                  # 规范 JSON 的 SHA256
record = store.get(task_id)                      # snapshot 是 JSON 字符串
# store.transition(task_id, status, note) 显式流转
```

商品对象样例见 `examples/listing-offline/product.json`，版本固定 `listing.local.v1`。关键字段：

| 字段 | 类型/规则 |
|---|---|
| `platform` / `test_data` | `1688` / 必须为显式布尔值 |
| `product_id, store_name, category, title, description` | 非空字符串；category 目前只是文字，不是平台验证结果 |
| `attributes` | 非空字符串键值对象 |
| `minimum_order` | 正整数 |
| `logistics` | shipping_template、dispatch_from、lead_time 三个非空字符串 |
| `media[]` | id、path、role(main/detail/sku)、sha256；至少一张 main |
| `skus[]` | id、specs、price、stock、image_id；规格组合不重复且维度一致 |
| `skus[].price` | 正数两位小数字符串，如 `19.90`；不支持阶梯价 |
| `skus[].stock` | 非负整数，布尔值无效 |

图片必须为资料目录内 PNG/JPEG/WebP，SHA256 必须匹配，SKU 图片引用必须存在。默认样例没有 main.png，校验失败是预期结果。`test_data:false` 不代表事实已经核验。

CLI 已有：在 backend 目录执行 `.\.venv\Scripts\python.exe -m app.services.listing_offline ..\examples\listing-offline\product.json --output ..\artifacts\listing-offline`。成功退出 0，其余业务状态退出 2。HTTP 对接建议直接复用函数，不拼接用户输入执行 CLI。

## 5. 建议新增的 HTTP 契约（全部待实现）

建议独立前缀 `/api/listing-offline`，避免混入现有聊天任务状态。所有接口复用 Cookie 会话；前端同源调用。服务端必须验证资料包、任务与当前用户的归属。

### 5.1 资料包来源

后端为已上传素材登记 `material_bundle_id`，映射到服务端受控目录。前端只提交此 ID，不提交任意绝对路径。这个资料包登记层目前尚未实现；接收方应与正在建设的上传接口对齐。不能直接把 file_id 当目录用，也不能暴露本地文件系统路径。

### 5.2 校验与预览

| 方法与路径 | 请求 | 返回与语义 |
|---|---|---|
| `POST /api/listing-offline/validate` | `{product, material_bundle_id}` | 200 `{valid, issues}`；只读校验、不调用模型 |
| `POST /api/listing-offline/tasks` | `{product, material_bundle_id}` | 首次 201、复用 200；保存快照、校验、生成离线预览 |
| `GET /api/listing-offline/tasks/{task_id}` | 无 | 200，任务快照状态及最新检查结果；GET 不调用模型 |
| `GET /api/listing-offline/tasks/{task_id}/preview` | 无 | 200 text/html；无有效预览时 409 |
| `POST /api/listing-offline/tasks/{task_id}/revalidate` | `{}` | 200，重新读取素材并更新最新检查结果，不改写历史事件 |

创建/读取任务响应建议：

```json
{
  "task_id": "opaque-server-task-id",
  "snapshot_hash": "sha256-of-product-snapshot",
  "mode": "offline_only",
  "status": "OFFLINE_READY",
  "validation": {
    "status": "VALID",
    "checked_at": "2026-09-13T00:00:00Z",
    "issues": []
  },
  "preview_url": "/api/listing-offline/tasks/opaque-server-task-id/preview",
  "store_connected": false,
  "browser_executed": false,
  "published": false
}
```

这是结构示例，不是真实运行结果。`validation.status` 建议限定 `VALID/INVALID/UNCHECKED`；`issues` 初版保留现有 `list[str]`，不要依赖中文错误文本解析字段路径。资料不合格是正常业务结果：任务为 BLOCKED、validation 为 INVALID、preview_url 为 null；请求类型不合法才返回 422。

历史 OFFLINE_READY 后图片被替换：历史任务 status 仍可为 OFFLINE_READY，最新 validation 为 INVALID，必须清空可用 preview_url，前端禁用后续操作，预览接口返回 409。GET 可返回最近一次检查及时间，实际提供预览前应重新校验；不得拿历史就绪掩盖当前素材错误。

TaskStore 的 ID 只包含商品 JSON 哈希，不含用户和资料包。HTTP 层应另设用户/资料包归属映射或独立账本，不能直接以全局哈希当访问权限。相同用户、资料包和快照复用任务；不同用户/资料包不能错误复用。相同坏快照即使图片恢复也可能命中终态 BLOCKED：需要修订资料包版本并创建新的 HTTP 任务及隔离账本记录，不要强行修改终态。

### 5.3 状态映射

当前核心合法流转：

```text
NEW -> PREPARED | BLOCKED | CANCELLED
PREPARED -> OFFLINE_READY | PAUSED | BLOCKED | CANCELLED
PAUSED -> PREPARED | CANCELLED
OFFLINE_READY / BLOCKED / CANCELLED -> 终态
```

前端文案：NEW 待检查；PREPARED 资料检查通过；OFFLINE_READY 离线预览已生成；BLOCKED 资料需修正；PAUSED 已暂停；CANCELLED 已取消。任何状态都不等于“已上架”。

初版同步生成很快，不必虚设暂停/恢复按钮。若以后接入队列，再暴露动作接口，并按上述状态拒绝非法流转（409）；重复相同请求不能造成双重任务或重复执行。

### 5.4 可选模型建议接口（待模型适配器验证后实现）

建议 `POST /api/listing-offline/tasks/{task_id}/suggestions`，初版只支持文字资料：

```json
{
  "role": "planner",
  "request_id": "unique-client-request-id",
  "instruction": "检查已有商品资料是否存在矛盾，不补充未知事实"
}
```

建议返回 `{suggestion_id, task_id, role, model_id, suggestions, unresolved_fields, usage, latency_ms}`；每条 suggestions 包含 `field`、`proposed_value`、`reason`。模型输出经服务端 schema 校验后才能返回；建议只用于展示，不自动改商品快照。用户采纳后由前端提交新 product，重新校验并生成新快照。

此请求属于模型执行动作，不能由组件挂载、GET、状态轮询或刷新自动触发。request_id 需按用户和任务做幂等记录；处理中返回明确状态，已完成复用结果，上游超时但可能计费时标记未知，不盲目重试。role 为服务端白名单，前端不能传任意模型地址、模型 ID 或工具代码。

视觉建议另行扩展已授权素材 ID 列表；先验证托管模型图片输入格式和尺寸限制，不要绕过现有网关的纯文本检查。浏览器执行、发布、调价接口不在此契约中。

## 6. 错误、费用与就绪状态

沿用现有错误结构：`{"error":{"code":"...","message":"...","retryable":false,"details":{}}}`。

建议错误分类：401 session_required；404 task_not_found；409 invalid_transition / preview_unavailable；422 validation_error；503 model_not_configured / capability_unverified；429 budget_exceeded。上游错误脱敏，不透传凭证、请求头或完整私有资料。

建议新增独立角色目录 `GET /api/listing-offline/model-roles`，返回角色、展示名、配置是否存在及 `connectivity: unchecked/verified/failed`、`verified_at`。不改现有 `/api/models` 结构；配置存在或控制台已开通时 connectivity 仍为 unchecked。工具调用、视觉、JSON 输出能力分别验证，不能用一次文本成功推断全部就绪。

角色预算必须包含最大输出、调用次数、超时和单次最坏费用上限；沿用现有 BudgetGuard，未登记模型费用上限时停止调用。不要直接把控制台每千 token 单价填入 `trial_request_ceiling_cny`，该字段要求每次封顶请求的人民币费用。价格需按实际模型版本和当前官方计费规则复核。

## 7. 接收方实施顺序与验收

1. 先为现有资料模块增加受控资料包映射及 HTTP 包装，前端完成资料错误展示和离线预览；不需要模型即可联调。
2. 核实智谱/DeepSeek 的准确 model ID、支持协议、工具/视觉能力，新增角色配置和适配器，保持旧聊天模式兼容。
3. 用最小测试文字验证连通性、用量记录和预算扣账，再上线显式触发的建议接口。
4. 后续如需工具循环，单独实现参数校验、允许的工具清单和有限步骤执行；不能把模型输出当可执行代码。

验收重点：无 Cookie 为 401；跨用户资料不可读；图片越界/哈希错误/未知图片引用被拦截；金额保持字符串；相同提交可复用；素材失效后旧预览不可继续使用；刷新不触发模型；未知 model ID 不冒充已接通；模型建议不会自动改价格库存；全程不会出现“上架成功”状态。

现有离线单测：在 backend 执行 `.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_listing_offline_unit.py -v`。此前记录为 9 项通过；本次只写说明，未重跑代码测试。新增 HTTP 与模型适配器需由接收方补对应契约/失败用例测试。

本次交接仅新增 `docs/ARK_AGENT_INTERFACE_HANDOFF.md`。其他文件可能正由另一个 Agent 修改，合入前请以其最新源码为准核对本文路径和字段。
