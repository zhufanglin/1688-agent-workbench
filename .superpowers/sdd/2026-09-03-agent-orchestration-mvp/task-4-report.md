# Task 4 执行报告：确定性 Agent 编排与意图路由

## 状态

已完成。新增 `AgentOrchestrator.handle_message(...)` 和 `resume(...)`：模型只负责用 Mini 生成结构化意图，后端只通过 `WorkflowTemplateRegistry` 白名单选择工作流，并在一个 Task 内按持久化步骤状态执行已注册的安全文本 Skill。

未调用 Ark，所有模型和 Skill 输出均由测试 fake 提供；未初始化或使用 Git；未启动子代理或评审代理；未增加 API、前端或付费生图执行。

## 修改文件

- `backend/app/services/agent_orchestrator.py`
  - 新增确定性编排器、五步预算、状态持久化、步骤输入衔接、受控暂停和父 TaskRun 收尾。
  - 新任务先用固定 Mini 路由解析意图，再把 `suggested_skill` 作为纯字符串交给工作流白名单映射；未知或空建议不创建 Task、不执行业务 Skill，并请求澄清。
  - 工作流步骤从注册模板生成，恢复时再次核对 `step_key`、`skill_name` 和稳定幂等键，拒绝持久状态篡改或注册表失配。
  - 已完成步骤跳过；`possibly_billed` 永不自动重放；`failed_retryable` 仅在显式 `resume` 中重试。
  - Skill 输出及完成状态先独立提交，再推进 `next_step_index`，避免崩溃窗口导致已完成步骤重跑。
  - 缺失信息和 image handler 边界创建确认并停止；本任务不调用图片服务。
- `backend/app/skills/intent_extract.py`
  - 新增固定 Mini/low 的意图请求构造和严格输出解析助手。
  - 输出 schema 禁止额外字段；模型不能通过额外字段注入风险、批准或可执行动作。
- `backend/app/repositories/tasks.py`
  - 新增 `update_input(...)`，以整体替换 JSON 的方式可靠持久化嵌套 AgentState。
  - `finish_run(...)` 新增默认开启的 `update_task` 兼容开关；既有调用行为不变，编排器可只结束本轮 TaskRun 而保留 `waiting_confirmation`、`needs_attention` 或 `queued` 的父 Task 状态。
- `backend/tests/test_agent_orchestrator.py`
  - 新增 9 个编排测试，覆盖识别成功、未知路由、缺失信息、五步上限、恢复权限、完成步骤跳过、可重试步骤、可能扣费拒绝重放、图片确认边界、未持久输出不推进以及不可恢复注册失配。

## 红/绿证据

### 初始红灯

先创建全部核心编排测试，再从 `backend` 运行：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_agent_orchestrator.py -q
```

结果：退出码 1，`8 failed in 13.84s`。8 个测试均因预期的缺失实现失败：

```text
ModuleNotFoundError: No module named 'app.services.agent_orchestrator'
```

### 自审补充红灯

为不可恢复的工作流/执行器注册失配补充测试后，单测先以未捕获的 `UnknownSkillError` 失败；最小修复后由编排器标记步骤和父任务失败并收尾 TaskRun。

为“每轮最多五步”补充意图步骤计数边界后，测试先观察到 Task 错误地完成（意图加五个业务步骤共执行六步）；最小修复把本轮已经完成的意图步骤计入预算。

### 最终绿灯

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_agent_orchestrator.py -q
```

结果：退出码 0，`9 passed in 5.64s`。

## 最终验证

从 `backend` 运行完整后端套件：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：退出码 0，`77 passed in 41.77s`。

语法编译验证：

```powershell
.\.venv\Scripts\python.exe -m compileall -q app
```

结果：退出码 0，无输出。

## 自审

- 逐项核对 Task 4 简报：公开方法签名、单 Task、AgentState、白名单模板、安全文本步骤、未知/歧义澄清、五步上限、全部停止条件、稳定幂等、恢复所有权、父 TaskRun 最终裁定均已覆盖。
- 路由只调用 `for_suggested_skill(...)`，不会动态导入或执行模型生成的名称；风险等级来自注册的 SkillDefinition，代码没有调用 `approve()`。
- `resume(...)` 首先使用 `TaskRepository.get_for_user(...)`，外部用户得到与不存在对象相同的 `LookupError`，且 Skill 没有调用。
- 每个成功步骤分两次持久化：先提交输出和 `completed`，再提交游标；恢复时遇到已完成状态只推进游标，不重复执行。
- `finish_run(update_task=True)` 仍为默认值，Task 1–3 的独立 Skill 行为保持兼容；完整后端回归全绿。
- 仅 image handler 产生受控 `generate_paid_assets` 确认，本任务没有图片客户端或付费执行路径。

## 顾虑

- 意图提取发生在识别并创建业务 Task 之前，因此该 Mini `ModelCall` 没有关联 TaskRun/SkillRun；这是“一次识别后再决定是否创建单一业务 Task”的最小实现。后续若要求意图调用也必须挂到业务审计树，需要先裁定未知/歧义请求是否也应创建 Task。
- 本任务只负责在缺失信息和付费图片边界暂停；补充信息合并、批准后继续以及真实图片执行属于后续任务，当前 `resume(...)` 不会绕过 `waiting_confirmation` 或 `possibly_billed`。

---

## 修复轮 1/5

### 状态

已完成评审修复。采用 Controller 裁定的无迁移事务方案：外部 Skill 调用前提交稳定步骤、幂等键、`running` 和父 TaskRun；`execute_in_task(...)` 只 flush；调用成功后把 SkillRun/ModelCall、AgentState 输出与游标、Task 和 TaskRun 终态作为同一事务提交。恢复遇到持久化 `running` 时保守转换为 `possibly_billed` + `needs_attention`，不会重放外部调用。

未调用 Ark，未使用 Git，未启动子代理或评审代理。

### 本轮修改文件

- `backend/app/services/agent_orchestrator.py`
  - `resume(...)` 先做所有权和完整计划校验；`waiting_confirmation` 或仍有 `missing_fields` 时只返回暂停结果，不执行 Skill。
  - 新消息意图调用无条件占用一格五步预算；resume 重新获得五格预算。
  - 调用前原子写入 `running` 屏障；调用后原子写入 Skill 审计、步骤输出、游标及父终态。
  - 新 Session 恢复 `running` 步骤时转为 `possibly_billed`，父 TaskRun 转 `interrupted`，Task 转 `needs_attention`。
  - 恢复到末尾游标时复用并完成遗留的 running TaskRun，不创建第二个父运行。
  - 加强持久计划验证：绑定 `Task.skill_name`、工作流键、完整模板、稳定幂等键、游标范围、游标前/后状态，以及 completed 输出对应的已完成 SkillRun。
  - 未知工作流、模板替换、游标越界、注册表删除或缺少 completed 审计均一致终结为不可恢复失败。
  - 非法意图 JSON/schema 返回无 Task、无 Skill 的澄清结果，并在消息中保留 `invalid_intent_output` 诊断。
- `backend/app/services/skill_registry.py`
  - `execute_in_task(...)` 的成功和失败路径均从自行 `commit` 改为 `flush`。
  - standalone `execute(...)` 仍由包装器结束父 TaskRun 并 commit，保持 Task 3 接口兼容。
- `backend/app/services/workflow_registry.py`
  - suggested Skill 保存全部候选工作流；候选数不是 1 时返回 `None`，不再依赖模板注册顺序。
- `backend/app/repositories/tasks.py`
  - 新增 `get_running_run(...)`，用于崩溃恢复时复用/终结现有父运行。
- `backend/tests/test_agent_orchestrator.py`
  - 新增恢复门、非法意图、无 intent 工作流预算、提交故障注入、新 Session 恢复、确认原子回滚、末尾游标收尾、工作流绑定/游标/模板篡改、completed 审计和未知工作流等待态测试。
  - FakeExecutor 现在写入真实 SkillRun，仅 fake 外部输出，不再绕过持久审计边界。
- `backend/tests/test_workflow_registry.py`
  - 新增共享 Skill 多候选澄清测试，同时保留 `product_asset_plan` 唯一路由断言。
- `backend/tests/test_skills.py`
  - 新增 nested `execute_in_task(...)` 回滚测试，证明它只 flush、不提交调用方事务。

### 红灯证据

第一组评审行为测试首次运行结果：退出码 1，`4 failed in 3.96s`。

- shared Skill 被第一个模板静默接管；
- 缺失信息确认后直接 resume 会执行 Skill 并完成 Task；
- 不含 `intent_extract` 的五业务步工作流在新消息内全部执行；
- 非法 intent JSON 抛出 Pydantic ValidationError。

第二组数据库和计划一致性测试首次运行结果：退出码 1，`8 failed in 6.02s`。

- `execute_in_task(...)` 自提交，rollback 后 SkillRun 仍存在；
- 外部结果后的 commit 故障被拆分提交吞没，无法留下可识别的 in-flight 状态；
- Confirmation、step 和 Task 不在同一提交；
- 末尾游标恢复留下 running 父 TaskRun；
- Task/workflow 绑定、越界游标和模板替换未一致终结；
- forged completed 输出没有匹配 SkillRun 仍被接受。

最后补充“等待确认不能绕过未知工作流校验”测试，首次运行退出码 1；实际结果仍为 `waiting_confirmation`，预期为 Task/步骤/父 TaskRun 一致 `failed`。调整校验顺序后转绿。

### 绿灯与最终验证

Tasks 2–4 聚焦回归（包含 Task 3 pilot 兼容）：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_agent_orchestrator.py tests\test_workflow_registry.py tests\test_skills.py tests\test_pilot_workflow.py -q
```

结果：退出码 0，`35 passed in 37.31s`。

完整后端：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：退出码 0，`89 passed in 43.82s`。

语法编译：

```powershell
.\.venv\Scripts\python.exe -m compileall -q app
```

结果：退出码 0，无输出。

### 自审

- 故障注入发生在真实 SkillExecutor 完成外部 fake 调用、但事务 commit 之前；关闭原 Session 后，新 Session 只看到调用前持久化的 `running`，看不到未提交 SkillRun。resume 将其转为 `possibly_billed`，模型请求数保持不变。
- Confirmation commit 故障后，新 Session 中 Task、TaskRun、Confirmation 均为 0，证明新任务的 step、Task 状态和确认没有部分落库。
- completed 业务步骤只有在同一 Task 的已完成 SkillRun 输出匹配时才可信；直接意图步骤是创建业务 Task 前得到的受控例外。
- 共享 Skill 的路由与模板顺序无关；零候选和多候选都澄清，唯一候选才可执行。
- `finish_run(update_task=True)` 默认兼容未变；standalone Skill 执行和 Task 2 工作流注册测试均通过。
- 未新增字段、迁移、API、前端或图片执行。

### 顾虑

- `running -> possibly_billed` 是刻意保守的裁定：若进程在外部请求真正发出前中断，也需要人工处理，代价是少量可安全重试的工作不会自动恢复。
- 意图 Mini 调用仍发生在业务 Task 创建之前，无法使用业务步骤的 TaskRun 屏障；其结构化结果只有成功识别并映射到唯一模板后才进入 AgentState。若未来要求意图调用本身也具备跨请求幂等恢复，需要先为“尚未识别工作流”的请求定义持久化归属，而本轮未新增临时 Task 或数据库结构。

---

## 修复轮 2/5

### 状态

已完成复审剩余两项修复，并补齐直接恢复 provisional intent Task 的断路覆盖。意图 Mini 现在与业务 Skill 采用同样的保守付费调用边界：调用前提交内部 Task + TaskRun + 稳定请求指纹和 `running` 屏障；结果、SkillRun/ModelCall 关联、AgentState 与父运行终态在后续单一事务中提交。恢复或重复消息发现未决的意图屏障时，转为 `possibly_billed` + `needs_attention`，不再调用模型。

本轮未调用 Ark，未初始化或使用 Git，未启动子代理或评审代理，未新增数据库列/迁移、API、前端或生图执行。

### 本轮修改文件

- `backend/app/services/agent_orchestrator.py`
  - 在 Mini 前创建并提交 provisional internal Task、TaskRun、SHA-256 请求指纹、稳定 intent 幂等键和 `running` 屏障。
  - 意图通过默认 `intent_extract` SkillExecutor 执行，ModelRunRequest 带有 TaskRun/SkillRun id；识别成功后将同一 Task 转为真实 workflow，不再伪造 intent completed。
  - 歧义或非法意图保留内部审计 Task/TaskRun/SkillRun；开放屏障的重复 `handle_message(...)` 或直接 `resume(...)` 都不重放 Mini。
  - 业务步骤传入后端保留执行元数据；completed 校验要求同 Task 下恰好一条 SkillRun 同时匹配 step key、idempotency key、Skill 名/版本、业务输入和输出。`intent_extract` 不再豁免。
- `backend/app/services/skill_registry.py`
  - 新增禁止额外字段的 `AgentExecutionMetadata`，`execute_in_task(...)` 可选接收 Agent 执行元数据。
  - 将 `step_key`、`idempotency_key`、`skill_version` 写入 `SkillRun.input_json._agent_execution`，并拒绝版本不匹配；模型仍只收到 Pydantic 验证后的业务输入。
  - 审计输入保留调用者实际提供且验证通过的字段，不把模型 schema 默认值伪造成原始业务输入。
- `backend/app/repositories/tasks.py`
  - 新增 `find_open_intent_attempt(...)`，不改 schema，仅在同用户+同会话+同内容指纹且 intent 仍处于 `running/possibly_billed` 时识别开放尝试。
- `backend/tests/test_agent_orchestrator.py`
  - 新增/调整真实 SQLite 边界测试，覆盖 intent 结果后提交故障、新 Session 重复消息与直接 resume 不重放、歧义/非法输出审计 Task、重复 Skill 步骤独立证据、元数据伪造、版本/输入不匹配、重复证据和 intent 无证据。
  - 第一轮旧故障断言按新裁定更新：后续事务回滚时，预先提交的 intent 屏障/审计记录必须保留。
- `backend/tests/test_skills.py`
  - 新增 Agent 元数据只落 SkillRun、不进模型 payload 的测试。

### 红灯证据

首先运行本轮核心新测试：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_skills.py::test_execute_in_task_persists_agent_metadata_but_sends_only_business_input tests\test_agent_orchestrator.py::test_intent_post_call_crash_keeps_barrier_and_duplicate_message_never_replays tests\test_agent_orchestrator.py::test_completed_step_requires_exactly_one_fully_matching_skill_run tests\test_agent_orchestrator.py::test_completed_intent_step_without_skill_run_evidence_is_rejected -q
```

结果：退出码 1，`7 failed in 5.81s`。失败分别证明：`execute_in_task` 尚不接收元数据；Mini 结果后崩溃没有 provisional Task；元数据、版本、输入、重复证据均被宽松接受；intent 无 SkillRun 仍被豁免。重复 Skill 步骤测试亦单独以缺少 `_agent_execution` 红灯失败。

最小实现后首次 Tasks 2–4 聚焦回归为 `4 failed, 39 passed in 19.76s`：两个手工构造的“合法 completed”旧夹具缺少新元数据；两个旧故障测试仍期望意图屏障随后续事务回滚。按新裁定修正夹具/断言后转绿。

自审发现直接 `resume(provisional_task_id)` 还会走无效 AgentState 失败路径，补测首次运行退出码 1，`1 failed in 9.73s`；最小修复后退出码 0，`1 passed in 21.44s`。

### 绿灯与最终验证

Tasks 2–4 聚焦回归：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_agent_orchestrator.py tests\test_workflow_registry.py tests\test_skills.py tests\test_pilot_workflow.py -q
```

结果：退出码 0，`44 passed in 19.94s`。

完整后端：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：退出码 0，`98 passed in 66.12s`。

语法编译：

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests
```

结果：退出码 0，无输出。

### 自审

- intent 调用前唯一的 commit 落下 internal Task、running TaskRun、fingerprint、稳定输入/幂等键和 `running` 标记；SkillExecutor 仍只 flush，不改变 standalone wrapper 的 commit 兼容性。
- Mini 返回后至事务 commit 之前的任何崩溃都只会在新 Session 看到预提交屏障；重复消息或 resume 把 TaskRun 终结为 interrupted，不会再发 ModelRunRequest。
- 意图成功时将同一 SkillRun 的元数据绑定到 allow-listed workflow 的 intent 步骤；其 TaskRun/SkillRun id 传入 ModelRunRequest，因此真实 ModelGateway 的 ModelCall 可关联它们。
- 完成证据比对使用后端保留元数据和原始业务输入，不信任 AgentState 自报的 completed；两个相同 Skill 步骤必须分别找到自己的唯一审计记录。
- 歧义意图以 completed 内部 Task 保留成功 SkillRun；非法 schema/JSON 以 failed 内部 Task 保留失败 SkillRun 和诊断，两者都不删除证据。
- 第一轮的确认旁路、业务步骤原子状态、歧义路由、五步预算、持久计划校验和非法意图受控返回均在聚焦及全量回归中保持通过。

### 顾虑

- 遵循无迁移裁定，指纹和 intent 屏障保存在 Task JSON，查找时先按用户/会话/开放状态取候选后在 Python 中比对指纹；MVP 数据量下可接受，大规模时需要可索引字段。
- `possibly_billed` 是有意的保守终态：崩溃可能发生在实际网络请求发出前，但系统仍不自动重试；本 MVP 没有人工裁定/补录结果流程。
- provisional internal Task 会作为审计记录保留，包括歧义、非法输出和不确定扣费尝试；后续产品化可能需要在任务列表区分内部审计 Task 与用户业务 Task。

---

## 修复轮 3/5

### 状态

已完成并发 provisional Task 去重和冲突证据 fail-closed 修复。同用户、同会话、同请求指纹的并发开放尝试使用同一个确定性 Task 主键；唯一键冲突方 rollback 后读取胜出 Task，将其标记为 `possibly_billed` / `needs_attention` 并返回，不会调用 Mini。已终态的同文本请求通过下一 terminal-attempt ordinal 获得新的确定性主键，仍可发起合法新尝试。

本轮未调用 Ark，未初始化或使用 Git，未启动子代理或评审代理，未扩大到数据库迁移、API、前端或生图执行。

### 本轮修改文件

- `backend/app/services/agent_orchestrator.py`
  - provisional Task id 改为 UUIDv5，材料为 `user_id + conversation_id + request_fingerprint + next terminal-attempt ordinal`。
  - 创建/提交屏障捕获 `IntegrityError`；rollback 后按确定性 id 读取胜出 Task，严格复核用户、会话、fingerprint 和 ordinal，然后走既有不重放断路。
  - completed 证据校验先仅按 step key、idempotency key、Skill 名/版本和业务输入收集 identity 记录；必须恰好一条后才比较 output。同 identity 的两条记录即使输出不同也一律失败。
- `backend/app/repositories/tasks.py`
  - `create(...)` 新增可选 `task_id`，既有随机 id 调用保持不变。
  - 新增 `next_terminal_intent_attempt_ordinal(...)`，只基于同 fingerprint 的终态 intent 尝试递增，开放 `running/possibly_billed` 尝试不推高 ordinal。
- `backend/tests/test_agent_orchestrator.py`
  - 新增双线程/双 Session/SQLite 真实并发测试，仅把查询窗口用 Barrier 同步，实际 Task 写入、PK 冲突、rollback、ModelGateway、UsageRecorder 和 ModelCall 全部走生产路径。
  - 断言两个调用都没有未处理异常，仅 1 个 Task、1 条 ModelCall、1 次底层模型请求，且冲突方返回 `possibly_billed` / `needs_attention`。
  - 新增终态同文本二次请求测试，验证 ordinal 从 1 递增到 2，Task id 不同且 Mini 合法调用两次。
  - 扩展严格 completed 证据用例，新增“同 identity、不同 output”的两条 SkillRun，断言 Task/TaskRun 失败而非 completed。

### 红灯证据

先运行并发去重与冲突证据新测试：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_agent_orchestrator.py::test_concurrent_identical_messages_share_one_provisional_task_and_model_call "tests\test_agent_orchestrator.py::test_completed_step_requires_exactly_one_fully_matching_skill_run[conflicting_output]" -q
```

结果：退出码 1，`2 failed in 3.57s`。

- 并发测试实际持久化 2 个 Task（预期 1），验证随机 provisional PK 无法封闭查询/创建竞态窗口。
- 冲突证据测试中，AgentState 选中其中一个 output 后 Task 错误地 completed（预期 failed），验证 output 过早参与过滤。

### 绿灯与并发稳定性

两个最小修复各自的定向测试均为 `1 passed`。并发用例随后连续独立运行 5 次，每次均退出码 0，用时为 1.60–1.82s，没有间歇性锁失败或双调用。

Tasks 2–4 聚焦回归：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_agent_orchestrator.py tests\test_workflow_registry.py tests\test_skills.py tests\test_pilot_workflow.py -q
```

结果：退出码 0，`47 passed in 21.61s`。

完整后端：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：退出码 0，`101 passed in 51.49s`。

语法编译：

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests
```

结果：退出码 0，无输出。

### 自审

- 确定性 UUID 的材料包含 Controller 指定的四项信息；相同开放请求在查询竞态中仍必然冲突到 Task PK，不依赖应用进程内锁。
- ordinal 只推进已终态的同指纹尝试；已提交但尚未终结的胜出 Task 不会使竞争者算出不同 id。
- `IntegrityError` 处理不盲信任意 PK 冲突；只有胜出 Task 的所有者、会话、fingerprint 和 ordinal 都与本请求相符时才转入可能扣费断路，否则以显式内部错误失败。
- 证据唯一性的边界已从“identity + output 匹配数”收紧为“identity 记录数”；因此同 identity 的相同输出、不同输出或其中一条被 AgentState 选中，都无法绕过重复证据检查。
- 双线程测试使用独立 Session，保留真实 SQLite 唯一键和事务行为；Barrier 只强制两方都在开放查询看到 miss，没有 mock Task 创建、commit、rollback 或 ModelCall 记录。
- 前两轮的确认门、崩溃不重放、歧义路由、计划校验、五步预算和严格 SkillRun 元数据绑定在聚焦/全量回归中均保持通过。

### 顾虑

- 无迁移裁定下，terminal ordinal 需从 Task JSON 候选集中计算，与指纹查找一样不可用数据库索引直接定位；数据规模扩大后应增加结构化列/索引。
- 本方案依赖所有服务实例使用相同确定性 id 算法和固定 UUID namespace；修改材料编码或 namespace 属于幂等协议变更，需要兼容旧的开放尝试。
- 失败安全优先于自动恢复：并发冲突时即使胜出方最终能完成意图调用，竞争方仍以 `possibly_billed` / `needs_attention` 返回；本 MVP 不尝试合并两个请求的同步结果。

---

## 修复轮 4/5

### 状态

已关闭 delayed-ordinal 并发竞态。意图入场现在从同一次候选 Task 查询结果中同时捕获“已有开放尝试”和“下一个终态 ordinal”。编排器在入场快照后不再重新扫描终态尝试；因此，两个初始都观察到 miss 的请求即使其中一个被延迟到胜出方终结后，仍都保留 ordinal 1，并通过确定性主键冲突复用同一 Task。真正在前一尝试终态后才入场的顺序请求仍获得 ordinal 2。

本轮未调用 Ark，未启动子代理或评审代理，未增加 schema/migration，未修改 API、前端、图片执行或身份优先的证据唯一性逻辑。

### 本轮修改文件

- `backend/app/repositories/tasks.py`
  - 新增不可变 `IntentAttemptAdmissionSnapshot`，并用单个候选 Task 集合同时派生 `open_attempt` 和 `next_terminal_ordinal`。
  - 保留旧查询助手的兼容入口，但二者都委托到新快照方法。
- `backend/app/services/agent_orchestrator.py`
  - `handle_message(...)` 只读取一次入场快照；开放尝试判定和 provisional Task ID 的 ordinal 均来自该快照。
- `backend/tests/test_agent_orchestrator.py`
  - 新增双线程、双 Session、真实 SQLite 的 delayed-ordinal 回归：两方完成初始入场后，一方延迟至另一方已完成 intent 并提交终态才继续。
  - 断言仅 1 个 Task、1 条 ModelCall、1 次底层 Mini 请求、ordinal 为 1，且冲突方 fail-closed 为 `possibly_billed` / `needs_attention`。
  - 既有并发测试改为在完整入场快照后同步，继续覆盖真实主键冲突路径。

### 红灯证据

先新增精确调度的回归测试，再运行：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_agent_orchestrator.py::test_delayed_ordinal_request_reuses_first_attempt_after_winner_finishes -q
```

结果：退出码 1，`1 failed in 1.74s`，断言明确显示实际 `(Task 数, ModelCall 数, Mini 请求数) = (2, 2, 2)`，期望 `(1, 1, 1)`。这证明延迟方在胜出方终结后重新扫描 ordinal，错误地选择了 ordinal 2。

### 绿灯与最终验证

最小修复后定向回归首次转绿：退出码 0，`1 passed in 1.39s`。并发、延迟 ordinal、顺序 ordinal 2 和全部严格证据唯一性参数的聚焦回归结果为退出码 0，`8 passed in 4.47s`。

在最终文件状态下，delayed-ordinal 用例以 10 个独立 pytest 进程连续运行 10 次：10/10 退出码均为 0，每次 `1 passed`，用时 1.31–2.17s。

完整编排器测试：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_agent_orchestrator.py -q
```

结果：退出码 0，`31 passed in 16.36s`。

完整后端：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：退出码 0，`102 passed in 41.09s`。

语法编译：

```powershell
.\.venv\Scripts\python.exe -m compileall -q app tests
```

结果：退出码 0，无输出。

### 自审

- 入场查询只生成一个候选 Task 集合；同一集合决定开放尝试和终态最高 ordinal，不存在两个方法之间的时间窗口。
- 两个初始快照都为 miss/ordinal 1 的请求总是构造同一 UUIDv5；延迟方不因胜出方后来进入终态而改用 ordinal 2。
- 已有顺序测试从新的入场快照中观察前一尝试已终态，仍生成不同 Task ID 和 ordinal 2，并允许第二次合法 Mini 调用。
- `_has_skill_evidence(...)` 未修改；“identity 记录数必须恰好为 1，再比较 output”的失败关闭逻辑由全部 5 个参数变体继续覆盖。
- 未变更所有权查询、intent/Skill 调用前崩溃屏障、不重放、审计记录或无迁移约束。

### 顾虑

- 入场快照仍需要在 Python 中扫描 Task JSON；无迁移裁定下这是可接受的 MVP 代价，数据量扩大后仍需结构化列与索引。
- 同时入场的冲突方仍按既定保守策略把共享 Task 标为 `possibly_billed` / `needs_attention`，即使胜出请求已成功完成；这保持不重放安全，但后续仍需人工裁定流程改善用户恢复体验。
