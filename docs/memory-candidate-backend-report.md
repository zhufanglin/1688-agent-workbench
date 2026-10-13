# 聊天经营记忆候选后端报告

日期：2026-09-08

## 实现结果

- `POST /api/conversations/{conversation_id}/agent/messages` 在普通 Agent 工作流之前识别明确肯定的“记住这些/记住这个系列的资料”请求，不调用模型。
- 否定请求、能力询问和普通“保存图片”等指令不会被候选路由拦截。
- 否定可出现在句尾（如“保存这份资料，但不要放进经营记忆”），“别存到经营记忆”也不会创建候选。
- 仅从当前及最近的用户消息中提取“标签：值”，不读取助手文本。当前消息已有范围时只用当前消息；否则只引用最近一条具有明确范围的用户资料，避免跨系列/SKU 污染。
- 范围必须由 `店铺：` / `系列：` / `SKU：` 明确给出。字段继续复用 `MemoryInput` 白名单、SKU 系列约束、失效时间和秘密/联系方式检查。容量、重量、颜色、尺寸等不会写入系列记忆。
- 高置信凭证防线包含 `ghp_` / `github_pat_` / `AKIA` / JWT / PEM private key，以及 `token` / `access token` / `访问令牌` 标签。候选被拒绝时不在助手文本中回显输入值。
- 候选以 `BusinessMemory(status="pending")` 持久化，助手消息持久化为 `{type:"memory_candidate", text, memory_id}`；后端不自动确认。缺少范围或没有合法字段时返回同类型引导消息，但不带 `memory_id`。
- `source` 保存实际证据字符串：`conversation:{id};messages:{message_id[,message_id]}`。
- 相同用户、范围、主体、系列和字段的重复请求返回已有 pending/confirmed ID，不新建、不覆盖。SQLite 在查重前使用 `BEGIN IMMEDIATE` 串行化候选查询与插入。
- 同主体不同字段会新建待确认候选，保留原记忆，并在 `content.memory_candidate_conflicts` 返回 `{memory_id,status,field,memory_value,current_value}` 逐字段差异。
- 所有查重均限定 `user_id`。聊天已有待审批任务时，候选响应仍返回原 task/confirmation/actions，且不修改该任务。

## TDD 与验证证据

- RED：首次运行 `python -m pytest -q tests/test_memory_candidates.py` 得到 `4 failed`，失败点分别为仍进入普通模型流程、未创建候选、无幂等 ID、缺少引导响应。
- GREEN：候选专项最终 `8 passed in 5.79s`。
- 相关回归：`tests/test_memory_candidates.py tests/test_memories.py tests/test_memory_reuse.py tests/test_agent_api.py` 最终为 `40 passed in 22.63s`。P1 审查项先观察到 2 个预期 RED（敏感候选和 `ghp_` 直接创建原本被接受），收紧后转绿。
- 完整后端回归：`python -m pytest -q` 为 `198 passed in 78.22s`。全部使用临时测试库和 fake model，无真实付费调用。

## 局限

- 这是保守的确定性标签提取，不理解未标注的自然语言同义句；这类输入会引导用户补标签或手动新建。
- 不自动推断系列归属，不扫描整个历史，不从助手回复或未结构化任务结果中提取事实。
- 并发临界区针对当前部署的 SQLite；如切换为其他数据库，应增加该数据库的唯一索引/事务级冲突策略。
