# 上架 Agent 模型接入进度（2026-09-13）

本文更新 `ARK_AGENT_INTERFACE_HANDOFF.md` 的模型状态。已与负责前后端的任务协同：对方继续生图模式和素材来源集成，本任务只增加独立模型检查模块、测试和说明，未修改 main.py、config.py、旧 ModelGateway、前端或 .env。

后续进展：商品资料建议的后端接口现已实现（只在显式POST调用），最新契约及59项回归结果见 [LISTING_SUGGESTIONS_CONTRACT.md](LISTING_SUGGESTIONS_CONTRACT.md)。下面保留最初文本探测的记录；其中“尚无HTTP路由”现已由该后续接口补齐。

## 已验证

方舟控制台模型详情明确给出：

| 角色 | API model ID | 本次请求参数 | 实测结果 |
|---|---|---|---|
| planner | `glm-5-3-flash-260828` | Chat Completions；thinking enabled；reasoning_effort low；max_tokens 2048 | SUCCEEDED，返回 ARK_OK，输入 28 / 输出 80 tokens，约 5.7 秒 |
| reviewer | `deepseek-v4-pro-ga-260813` | Chat Completions；thinking disabled；max_tokens 2048 | SUCCEEDED，返回 ARK_OK，输入 20 / 输出 2 tokens，约 1.5 秒 |

测试完成时间：2026-09-13 13:19（北京时间）。仅证明这两个版本的固定短文本调用成功；没有测试商品建议质量、JSON 输出、图片、Function Call、工具执行循环或浏览器自动上架。reviewer 本次关闭思考以执行最小连通性测试，复杂业务复核的思考模式应另行验证。

关键兼容性：GLM-5.3-Flash 始终启用思考，`thinking.type=disabled` 会失败；低强度应使用 `enabled + reasoning_effort=low`。旧 ModelGateway 对 low 使用 disabled，所以不能只替换旧模型名称。

官方核实位置：[GLM 模型详情](https://console.volcengine.com/ark/region:cn-beijing/model/detail?name=glm-5-3-flash)；[方舟开通管理](https://console.volcengine.com/ark/region:cn-beijing/openManagement) 点击 DeepSeek-V4-Pro正式版进入详情。以上模型详情均列出 Chat Completions 和 Responses 支持范围。本次只验证了 Chat Completions。

## 可供接入的代码

`backend/app/services/ark_listing_models.py`：

```python
from app.services.ark_listing_models import inspect_readiness, build_text_request

# 只读检查：不触发网络，不展示密钥。
directory = inspect_readiness(request.app.state.settings)

# 请求构建器：只返回参数，不发送、不保存、不扣账。
payload = build_text_request('planner', '这里放已授权使用的商品文字')
```

`inspect_readiness(settings)` 返回：

- `api_key_configured`、`official_endpoint`、`executes_model:false`。
- `roles[]`：role、model_id、display_name、protocol、connectivity、verified_at、last_probe。
- 当前调用的 connectivity 仍为 unchecked；历史验证在 last_probe 中，包含 status、scope、verified_at、completed_at、usage、latency_ms。这样密钥更换后不会把过去成功误报成刚刚验通。
- 这不是 HTTP 路由。负责 API 的 Agent 可在原交接建议的只读 `/api/listing-offline/model-roles` 路由中调用，并复用现有会话鉴权。不要通过 GET 或前端刷新触发 `probe_role`。

`build_text_request(role, text)` 只接受 planner/reviewer 和不超过 32 KiB 的非空纯文本。它没有价格校验、授权、幂等、用量落库等执行职责；正式建议接口必须先接业务任务、预算守卫和输出 schema，再发送请求。构建器不是完整业务网关，探测费用上限也不可用于任意商品输入。

## 本地运行方式

在项目 backend 目录：

```powershell
# 默认只读配置和历史结果，无付费请求
.\.venv\Scripts\python.exe -m app.services.ark_listing_models

# 显式诊断：每个确切模型只做一次固定短句；已执行则复用台账
.\.venv\Scripts\python.exe -m app.services.ark_listing_models --live
```

诊断记录保存在 Settings.storage_dir 下的 `ark-listing-probes.sqlite3`。STARTED/UNKNOWN 也不会自动重试，避免请求超时或进程中断造成重复计费。模型名称是记录键；更换密钥后需要另行设计明确的重新验证流程，本模块不会自动重测。

本次对两个固定请求分别预留人民币 0.02 和 0.10 元，写入现有 `a5-budget.sqlite3`；这是保守预留，不是实际账单。计算依据为控制台输入/输出单价：GLM 0.8/2.8 元每百万 tokens，DeepSeek 9/27 元每百万 tokens，并按固定短句预留 4096 输入 tokens、最大 2048 输出 tokens。仅对本次小输入诊断有效；未自动退款，未调整现有全局限额开关。

测试只向方舟官方北京 API 发送固定非敏感短句，使用本地已有密钥认证，未读取浏览器 Cookie、未传商品图片、未登录或操作 1688。

## 接口对齐与剩余工作

本次源码核对已发现资料模块的 HTTP 包装并已挂载 `/api/listing-offline`：bundles、validate、tasks、revalidate、preview。已将其与模型检查一起纳入定向回归；本次没有对运行中的前端进行完整验收，也没有重启另一个 Agent 的服务。

后续要接的业务链为：已授权的任务快照 → 明确触发模型建议 → 调用前预算与幂等 → 按字段返回建议与待核实事项 → 用户采纳后生成新快照。价格、库存、资质不得由模型补造。Function Call 和真实浏览器执行是后续阶段，不能将本次文本验通当作已完成。

验证命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_ark_listing_models.py tests/test_listing_offline_unit.py tests/test_listing_offline_http.py -q --tb=short
```

本轮新增测试覆盖准确模型参数、输入限制、配置脱敏、重复请求复用、超时不重试、预算拒绝、截断与用量缺失、崩溃后的执行占位，以及历史验证结果投影。真实调用的结构化只读快照见 `artifacts/ark-listing-models/readiness.json`。

最终定向验证：42 passed，1 warning（现有 ecommerce_generation/contracts.py 的 Pydantic `copy` 字段遮蔽提示）。其中新增模型测试 14 项；没有执行全项目或前端端到端测试。
