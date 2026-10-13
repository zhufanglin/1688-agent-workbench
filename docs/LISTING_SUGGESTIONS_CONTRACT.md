# 商品资料建议契约 v1（2026-09-13）

双方实施共用：本任务负责后端，另一任务负责 runninghub-clone 新前端。现有旧版 ListingPreparation 是演示页，本轮不在旧页重复接入。以下为已确定的实现目标，测试结果在末尾追加。

## API

- `GET /api/listing-offline/model-roles`：只读目录。返回 `api_key_configured`、`official_endpoint`、`executes_model:false`、`roles[]`。角色含 role/model_id/display_name/protocol/connectivity/verified_at/last_probe，另加 `suggestions_available`（配置就绪，不是业务实测）和 `request_ceiling_cny`。缺密钥/非官方北京地址时不可执行。
- `POST /api/listing-offline/tasks/{task_id}/suggestions`：请求 `{"role":"planner","request_id":"浏览器生成的UUID"}`。role 仅 planner/reviewer，不接受任意 instruction、模型ID或URL。显式点击才调用；把此任务的商品文字提交方舟（不含图片、店铺登录信息、文件路径）。
- `GET /api/listing-offline/tasks/{task_id}/suggestions`：只读历史，返回 `{"items":[记录...]}`，从新到旧。任何读取/轮询都不会调用模型。
- 所有接口沿用 Cookie 会话。列表和 POST 均校验 task 所有者。无权限返回404（不泄露存在性）；无会话401；不合法请求422；request_id被用于不同role返回409。

POST 同步等待一次模型请求，最多60秒SDK超时，无自动重试。另一并发请求可取得 RUNNING，返回202；完成或复用返回200。客户端超时后通过GET恢复，不自动发起新的付费任务。服务器进程中断遗留RUNNING不自动恢复调用，显示“结果待核实”。

## 记录结构

```json
{
  "suggestion_id": "server-uuid",
  "task_id": "task-uuid",
  "snapshot_hash": "original-snapshot-hash",
  "request_id": "client-uuid",
  "role": "planner",
  "model_id": "glm-5-3-flash-260828",
  "status": "SUCCEEDED",
  "suggestions": [{"field":"title","proposed_value":"建议标题","reason":"调整语序"}],
  "unresolved_fields": [{"field":"attributes.材质","reason":"请核实材质来源"}],
  "usage": {"input_tokens":100,"output_tokens":200,"total_tokens":300},
  "latency_ms": 2000,
  "created_at": "2026-09-13T00:00:00Z",
  "completed_at": "2026-09-13T00:00:02Z",
  "error": null,
  "retryable": false,
  "request_ceiling_cny": "0.05"
}
```

status 为 RUNNING/SUCCEEDED/INVALID_OUTPUT/FAILED/UNKNOWN/BLOCKED。error 为 null 或 `{code,message}`。usage 未返回则 null，不计作零费用。只有 SUCCEEDED 可以显示采纳操作。模型字段只允许 title/description，每字段最多一条；价格库存、资质等只能进入 unresolved_fields 提醒。模型输出文本按纯文字显示，禁止 innerHTML。

## 幂等和采纳

- 同一owner+task+role最多一份结果，换request_id也复用原结果，避免刷新/并发重复付费。原request_id仍保留。
- 同一owner+task+request_id绑定一个role，改role是409。
- 服务端先检查归属、重验任务/素材及配置，再落RUNNING占位、预留预算、调用。历史结果恢复不重新调用模型。
- 后端不修改原商品。不在该接口自动生成新快照，不提供发布操作。
- 用户采纳时前端从该任务原始product复制，只合并title/description，再调用现有 `POST /api/listing-offline/tasks`，携带原material_bundle_id；该字段见现有任务投影。后端重新校验。建议基于snapshot_hash，不能无提示套用到不同任务。
- 暂不提供未知/失败记录“自动重试”。修正资料产生新的任务后可明确发起新建议。

## 模型和费用

planner=`glm-5-3-flash-260828`（thinking enabled，reasoning_effort low）；reviewer=`deepseek-v4-pro-ga-260813`（本轮最小文字模式thinking disabled）。输出上限2048，包含系统说明的请求文字总量不超过32 KiB。

按2026-09-13已核实方舟定价，为本接口两个固定版本的每次请求保守预留0.05/0.40元：以不超过36,864输入tokens（32KiB文字加4096协议裕量）和2048输出tokens计算。价格上限仅用于该输入/输出限制内的文字请求，不用于图片或其他模型。复用现有a5-budget.sqlite3，保留现有全局开关。本接口不改.env；预算不足产生BLOCKED，无模型请求。每条记录显示上限，实际账单以方舟为准。

本轮实现验收只使用假客户端，不触发真实付费模型。此前短句连通性结果不等于本接口商品建议质量已验收。

## 后端交付记录

已实现 `backend/app/services/listing_suggestions.py` 和现有 `api/listing_offline.py` 中三个新路由。原任务快照不被建议接口修改；输出按Pydantic白名单解析，RUNNING在付费请求前落库。logistics仅投影已声明三字段；请求编号绑定在SQLite写事务内完成。

2026-09-13最终后端定向验证：59 passed，1项现有Pydantic copy字段warning。其中建议接口新增17项：归属/会话、读取无调用、跨role编号冲突、重复恢复、并发、预算拒绝、超时、非法输出、输入过大、素材失效、采纳新快照及额外物流字段不外传。独立代码审查两项P2已回归复现、修复并复核关闭，无剩余阻断。未新增真实模型调用。

```powershell
# 在backend目录运行
.\.venv\Scripts\python.exe -m pytest tests/test_listing_suggestions.py tests/test_ark_listing_models.py tests/test_listing_offline_http.py tests/test_listing_offline_unit.py -q --tb=short
```

前端由另一协同任务接入 runninghub-clone；服务由该任务检查活跃工作后统一加载。本记录不单独宣称前端验收完成。

后续联合交付确认：协同前端任务完成235项测试（新增12）、生产构建和独立审查；8131已统一加载。后端任务再次只读检查运行中的openapi.json，确认model-roles及suggestions路由均已存在，并确认新产物 `runninghub-clone/dist/client/assets/index-DXW9Kg73.js` 已生成。前端详细报告为 `runninghub-clone/docs/listing-suggestions-ui-progress.md`。本轮没有额外付费模型POST，没有真实上架；尚未做真实商品建议质量或浏览器视觉验收。当前真实资料任务为0，需要先创建商品资料快照。
