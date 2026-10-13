# Step8C 既有 Agent 路由回归报告

## 状态

`DONE_WITH_CONCERNS`

既有 5 项失败已修复，聚焦回归与完整 backend 套件均通过。统一终审另外发现一项本次新增早期套图拦截的闲聊误判，按单一 fix-wave 指令未在本分支继续修改，详见“剩余关注”。

HEAD 核对：`89552c96efd1b02893426c75383b9366e6d603e9`。未 commit，未 reset，未启动/重启服务，未调用真实或付费模型，未修改真实数据、密钥或配置，未使用子 Agent。

## 编辑前快照

修改任何现有文件前已复制到：

`C:\Users\30290\AppData\Local\Temp\step8-routing-ab98844a30db46a5bc5f8846d9bf0097`

快照包含：

- `detail_chat.py`
- `agent.py`
- `test_skill_entries.py`

## 根因调查

基线命令：

```powershell
.venv/Scripts/python.exe -m pytest tests/test_agent_end_to_end.py tests/test_message_sources.py tests/test_skill_entries.py tests/test_task_field_contracts.py -q --tb=short
```

结果：`5 failed, 20 passed, 1 warning in 12.54s`。

五项都是真实路由/校验回归，不是过时 fake fixture。共同根因是新增的 `detail_chat.route` 确定性图像模板预路由位于 Agent orchestrator 之前，但它的“模板预览”与“Agent 商品素材工作流”边界过宽且不对称。

1. `test_fake_agent_task_links_usage_groups_image_and_audits_confirmation[False]`
   - 源请求：“为 316 不锈钢保温杯规划素材并生成一张主图”。
   - 实际响应：HTTP 200，但 `task=None`/`confirmation=None`，assistant 是 `template_selection_request`；`FakeResponses.requests == 0`。
   - 路径：`wants_product_asset_workflow` 因文本中存在“一张”而将明确的“规划素材”判为非 Agent 工作流，随后模板预路由吞掉请求。
   - 分类：真实路由回归。

2. `test_fake_agent_task_links_usage_groups_image_and_audits_confirmation[True]`
   - 与上一项相同的首轮路由失败；尚未进入预算拦截/恢复分支。
   - 分类：真实路由回归，不是预算 fake 过时。

3. `test_multiple_products_require_explicit_source_before_paid_call`
   - 未选来源时仍正确在付费调用前返回 `409 product_source_required`，候选任务也正确；跨 conversation 来源仍返回 422。
   - 选中合法 `source_task_id` 后，源解析已成功，用户消息也持久化了该 ID，但请求仍先进 `detail_chat.route`，返回 `template_selection_request` 且 `task=None`，fake gateway 请求数保持 6。
   - 分类：真实路由回归；来源选择校验本身没有失效。

4. `test_full_suite_request_is_not_silently_reduced_to_preview`
   - 请求：“生成 21 张亚马逊 A+ 整套图”。
   - 应由已选中的 specialist 模板路由明确返回“完整套图尚未接通”，不得静默缩成单图。
   - 实际由早期 `wants_product_asset_workflow` 先行放给通用 orchestrator；测试环境没有 ARK key，因此得到 HTTP 503 `ARK_API_KEY is not configured`，顶层自然没有 `assistant`。图像 fake 调用数仍是 0。
   - 分类：真实路由回归，fake 的无 key 配置正好证明请求走错路径。

5. `test_explicit_price_poster_does_require_price`
   - 请求：“制作显示价格的杯子促销主图”。
   - 实际在 fake gateway 任何调用前即被模板预路由转成 `template_selection_request`，`task=None`/`confirmation=None`。
   - 这绕过了 `required_product_facts`：价格虽默认是视觉素材选填项，但用户明确要求在画面上显示时必须阻塞并追问；厂家仍应保持选填。
   - 分类：真实校验路由回归。

## 修改

### `backend/app/services/detail_chat.py`

- `wants_product_asset_workflow` 现在将明确“规划/策划素材”交给 Agent，不再因同一请求还要先生成一张而降级为模板选择。
- 明确制作需展示价格的视觉请求交给 Agent，以便执行现有 `required_product_facts` 后端合同。没有放宽或跳过缺失字段校验。
- 提取 `is_multi_image_request`，用同一多图判定在模板已唯一选中时早期返回“完整套图尚未接通”，不进入外部模型，不创建单图 native job。
- 保留明确单图 `模板：...` 请求对 native preview 的优先级，修复首轮全量回归暴露的“3 个 SKU 尺寸标注”被当成多图数量的边界问题。

### `backend/app/api/agent.py`

- 合法 `source_task_id` 已经 `resolve_message_sources` 做过所有权/conversation 校验后，不再进入不消费该来源的 native template 预路由，直接交给 Agent orchestrator 完成语义路由和产品上下文继承。
- 未改动“多候选商品必须显式选源”的 409 门禁，也未改动跨 conversation 的 422 校验。

### `backend/tests/test_skill_entries.py`

- 将整套 A+ 请求回归扩展为两种表述：
  - `生成21张亚马逊A+整套图`
  - `制作整套亚马逊A+套图`
- 两者都断言明确 unsupported 回复、无 `native_job_id`、无付费图像调用。

Step8A 托管文件 `app/config.py` / `app/main.py` / `app/frontend_hosting.py` / `app/api/session.py` / `tests/test_frontend_hosting.py` 未编辑；`tests/test_frontend_http_acceptance.py` 也未编辑。

## RED / GREEN 证据

1. 既有基线 RED：`5 failed, 20 passed`。
2. 新增备选表述 RED：单跑 `test_full_suite_request_is_not_silently_reduced_to_preview` 时两个参数均因错误进入 Agent/503 而缺少 `assistant`，结果 `2 failed`。
3. 首轮 GREEN：原指定四文件现为 `26 passed, 1 warning in 23.99s`。
4. 首轮完整 backend 回归：`1 failed, 447 passed`。失败为已有 `test_sku_count_in_single_image_is_not_rerouted_as_whole_asset_plan`，它证明单图显式模板中的 SKU 数量不能被新的素材规划判定偷走。
5. 修正后聚焦 GREEN：

```powershell
.venv/Scripts/python.exe -m pytest tests/test_agent_end_to_end.py tests/test_message_sources.py tests/test_skill_entries.py tests/test_task_field_contracts.py tests/test_template_routing.py -q --tb=short
```

结果：`35 passed, 1 warning in 24.97s`。

6. 最终完整 backend GREEN：

```powershell
.venv/Scripts/python.exe -m pytest -q --tb=short
```

结果：`448 passed, 1 warning in 479.12s (0:07:59)`。唯一 warning 是已有 `ecommerce_generation/contracts.py:48` 中 Pydantic `Plan.copy` 字段遮蔽提示，与本次路由修改无关。

## 自审

- 已使用编辑前快照与当前文件做 `git diff --no-index`，实际差异只有上述 3 个文件的局部路由/测试改动。
- 付费审批未削弱：工作流仍在 `generate_paid_assets` confirmation 等待审批时停住；fake image 在审批前为 0。
- 来源选择未削弱：无显式选择的多商品场景仍 409，非本 conversation 来源仍 422，选定合法来源后 task 记录 `inherited_product_context.task_id` 且继承对应容量。
- 任务字段未削弱：价格明确用于海报时，仍由原有 `required_product_facts` 筛选为唯一阻塞项；“厂家”仍是本次未明确需要的选填项。
- unsupported 整套处理未静默缩减：两种 A+ 整套表述均返回明确未接通，不创建 native job，不发起 fake image 调用。
- 已有的明确单图模板请求与 SKU 数量边界由 `test_template_routing.py` 保护；主题切换/待处理对话取消的原有路径未编辑。
- 未做广泛 orchestrator 重构；数据模型、审批仓库、工作流定义和付费 handler 均未改动。

## 剩余关注

### 已确认的闲聊误判（需统一 fix wave 处理）

统一终审在最终完整套件执行期间额外复现：

```python
detail_chat.route(..., '昨天拍了三张白底照片，今天感觉不错', [])
```

当前新增的早期“specialist 模板 + 多图”守卫只检查了 `select_template(content)` 和数量，“白底”会选中 `studio-white`，“三张”会命中多图，因此在识别是否存在“做/制作/生成/设计”行动请求之前就错误返回 unsupported-suite 文案。

这不在 448 项 backend 套件中，所以完整套件为绿仍不能覆盖该已知行为缺口。建议统一修复波先添加一条可观测路由回归，再将早期 multi-image specialist guard 限制在明确的视觉创作请求上（与下方 `matched_request` / `visual_request` 的动作词门禁保持一致）。修复时需重跑两个整套 A+ 断言、单图 SKU 数量断言、闲聊断言和全量 backend。

按主执行者“统一终审后单次 fix wave”要求，本 Step8C 未继续修改该项。
