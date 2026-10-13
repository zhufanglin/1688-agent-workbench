# 电商生图模板库 · 首期交付

> 当前入口已扩充为18项，素材角色与八项Skill单张适配状态见 [SKILL_ENTRY_STATUS.md](SKILL_ENTRY_STATUS.md)。下文保留首期六模板交付记录，不表示当前全部能力或当前模板数量。

日期：2026-09-10。入口： http://127.0.0.1:8131/#/templates 。

## 已完成与尚未验收

- 已完成：6 个模板的浏览、用途筛选、详情、商品上传、卖点、准备确认、后台单张生成、轮询状态、刷新恢复、结果预览与下载。
- 已接通：现有 Seedream / Ark 后端、ConfirmationGate、AgentImageHandler、FileStore、SQLite 任务与 ImageCall 用量记录。没有创建第二套密钥配置。
- 已实测：隔离数据库与模拟图片提供者下的端到端流程；正式服务的鉴权和目录接口。测试图片不是商品样图，没有写入正式素材库。
- 待真实验收：同一真实商品在星河/Open Design 两种设计适配下的保真与风格对比、实际延迟与费用、六模板效果样图。当前没有可确认来源的真实商品原图，因此没有调用真实付费图片接口。

这不是“已验证可商用的六套效果模板”。页面明确展示待验证状态，不使用网络样图、旧生成结果或离线测试结果冒充模板效果。

## 使用

1. 打开上述地址，沿用原有内部访问口令登录。空路由默认进入模板库；任务看板、Agent 等路由仍可用。
2. 选择一个模板，上传 PNG/JPEG/WebP 商品原图，填写商品名称与真实卖点。
3. 点“准备单张预览”：仅上传、校验、生成固定提示词和审批记录，不调用文本或图片模型。
4. 确认页面上的尺寸及单张付费说明，再点“确认并生成 1 张”。一次审批仅授权一个请求，不自动重试。
5. 生成期间可刷新页面，URL 中的 job 标识会恢复本次任务。成功后对照原图检查并下载；生成结果默认待人工检查，不自动采用。
6. 网络超时或服务中断时先刷新状态、查看任务和用量，不通过新建任务盲目重放可能已计费的请求。

原启动命令 `start-agent-pilot.bat` 仍适用。新增依赖 Pillow 已加入 `backend/pyproject.toml` 并安装到项目虚拟环境，用于完整解码校验上传图片；其他机器更新依赖后启动。

## 六个模板

模板选择依据是现有保温杯商品清单业务示例，不把示例参数或历史生成杯图视为真实 SKU 证据。

| 模板 ID | 名称 | 用途 | 设计来源 | 效果样图 / 状态 |
|---|---|---|---|---|
| studio-white | 杯具 · 纯白商品主图 | 主图 | Open Design | 无 / 待真实验证 |
| studio-material | 杯具 · 材质细节主图 | 主图 | Open Design | 无 / 待真实验证 |
| desk-daylight | 杯具 · 日光办公桌 | 场景 | Open Design | 无 / 待真实验证 |
| kitchen-morning | 杯具 · 清晨厨房 | 场景 | 星河创意 Ark 配置 | 无 / 待真实验证 |
| color-podium | 杯具 · 色彩展台创意 | 营销创意 | 星河创意 Ark 配置 | 无 / 待真实验证 |
| warm-gift | 杯具 · 暖色礼赠创意 | 营销创意 | 星河创意 Ark 配置 | 无 / 待真实验证 |

所有任务输出一张 2048×2048 方图。营销模板只生成画面并留文案空间，本期不包含可编辑文字排版器。每条配置含输入要求、prompt_rule、工作流、尺寸、example、validation_status；位于 `skills/templates/catalog.json`。

个人安装的 8 套星河原版保持原样，现有 `skills/ark` 保持原样。8 套用途与当前接入状态记录在 catalog 的 skill_mapping 中；本期不宣称场景专属 8 张套图、模特两阶段或 Amazon 21 张套图已经接通。

## 实现边界

- `backend/app/api/templates.py`：认证目录与单图任务 API；模板名单、真实图片解码、归属校验、请求幂等、准备与执行分离。
- `backend/app/services/template_catalog.py`：只加载固定路径的设计文本、记录版本/SHA-256、编排单图提示词；不执行第三方脚本。
- `backend/app/services/workflow_registry.py`：增加模板专用单步工作流。
- 生图仍经过 AgentOrchestrator → ConfirmationGate → AgentImageHandler → ImageService。旧 `/api/images/generate` 仍关闭。
- `/api/template-jobs/{id}/run` 只安排已批准任务；后台派发记录持久保存，重复请求不再次计费。启动时的派发窗口中断会进入“需要核对”，不会自动重放。
- `src/pages/TemplateLibrary.jsx` 与专属 CSS：正式工作台新增页。未修改独立 runninghub-clone 和旧 ui-prototype。
- `actual_cost_cny=null` 表示服务商账单金额不可得，不代表免费。已有用量页可展示本地估算，最终以服务商账单为准。
- 本期后台执行使用单机进程任务，进程退出不会在重启后自动续费重试，不是多节点分布式队列。

## 上游审查

### Open Design

仓库：https://github.com/nexu-io/open-design

固定提交：`be0887b39273993d939e83c4768922115f104bed`。

已读该目录的 SKILL.md、references/checklist.md 及根 LICENSE。仓库许可证为 Apache-2.0，原文与来源/修改说明保存在 `skills/vendor/open-design`。

该 Skill 不是独立图片 SDK：原调用依赖 OpenDesign 的 OD_NODE_BIN、OD_BIN、OD_PROJECT_ID 和 media generate/wait 调度器。本项目不具备这套环境，因此不照搬安装或调度脚本，只选取 Step 1–3 商品身份锚点、画面角色与提示词规则，通过既有 Ark 管线执行。默认三张改为用户批准的单张，统一方图；此修改明确记录为 `template-single-v1`，不声称执行了上游全部工作流。

### dLazy

仓库：https://github.com/dlazy-ai/ecommerce-skills

固定提交：`f1c3351cab9b71f8107b3e36007bbdb3f70d18e4`。

已检查 LICENSE、package.json、shared/scripts/batch.mjs、run_loop.mjs、check_listing.py、lib/providers.mjs；MIT 许可证，Node≥20，像素检查依赖 Pillow。原文审查快照位于项目上一级的 `audit-evidence/template-library-review/ecommerce-skills`。没有运行安装脚本、npm install 或任何 provider 调用，没有全量安装技能。

发现与本项目不兼容的执行策略：

- batch 默认并发 3、重试 2，按进程非零退出执行重试，无法充分区分“未请求”和“已扣费但本地失败”。
- run_loop 会根据质量报告再次生成，超出一次确认一次请求的授权范围。
- 本地 .batch-state.json 按 SKU 记完成，不能直接替代本项目按用户、任务、审批和图槽的数据库执行占位。
- credits 预估不是本项目的人民币账单，不直接用于展示费用或预算。
- check_listing 的格式、尺寸等像素检查有参考价值，但不能验证产品 Logo/结构保真，也不能把内置平台规则当作实时上架保证。

结论：本期不接其运行脚本。未来可借鉴清单/断点续跑设计，但必须复用逐张确认、幂等执行和不明计费状态处理。

## 验证记录

- 后端全量：276 passed。运行时为依赖测试默认配置的既有用例提供离线测试口令与签名值，ARK_API_KEY 置空；没有使用真实密钥调用模型。
- 新模板 API 回归 9 项：目录真实状态、准备幂等与确认、单张下载和防重放、文件类型/归属、跨用户隔离、超时脱敏、派发前重启恢复、缺接口配置、准备确认窗口恢复。
- 新前端纯函数测试 3 项通过；生产 Vite 构建通过。
- Playwright 使用真实 HTTP + 独立临时 SQLite + 模拟图片提供者，验证登录、筛选、上传、准备、确认前刷新、单张生成、真实文件下载、生成后刷新与手机无横向溢出。明确属于离线集成测试，不算商品效果验收。
- 页面截图：`verification/template-library/desktop.png` 与 `mobile.png`。文件完整性检查已通过。
- 独立代码审查发现的准备/派发崩溃窗口与历史选择异步竞态均已修复并复核。
- 前端全量串行回归：90 项，89 通过、1 失败。既有 SSR 测试发现 AgentWorkbench 中 readSourceTarget 直接读 window，导致 Node SSR 环境报 window is not defined；本次未修改该 Agent 组件，不将其计为模板验收通过。最终日志见 `verification/template-library/frontend-tests.log`。

## 真实图片验证的下一步

提供一张有来源的真实商品照片及对应商品名称/真实卖点。先选择 studio-white 生成一张并对照原图；通过后，用相同照片、尺寸和画面要求对比星河/Open Design 适配，再逐个验证其他模板。每张记录请求 ID、模型、参考图哈希、提示词来源、耗时、usage、可得费用和人工结论。

人工检查维度为颜色、轮廓/结构、材质、Logo/标签位置、文字正确性、产品占比、场景匹配及比例。未返回账单金额填 null；没有试验分母时成功率填 null。通过人工检查后才制作可公开使用的效果样图，不自动将用户私有生成图片发布到目录。
