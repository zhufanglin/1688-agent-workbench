# 技能来源投影与界面验证

本轮只补现有素材规划的来源可见性，不重构聊天交互，不增加直接生图按钮或审批入口。

## 变更

- `backend/app/api/agent.py`：只向客户端投影白名单技能名、安全版本号、64 位内容 SHA-256 与已知目标比例；不暴露资源路径。旧无元数据槽位保持原结构。
- `src/components/agent/ImageAssetBoard.jsx`：在现有素材槽位说明中展示“设计技能”；新详情规划标注“3:4 · 尺寸待适配（仅规划）”。不会显示假图片或已批准状态。
- 更新路线图、技能包 README 和清单，明确只是两套规划配置接入，其他六套、特殊尺寸和付费验收未完成。

## RED → GREEN

- `node --test tests/visualSkillSource.test.mjs`：修改前 1 failed（未显示国内详情图来源）；修改后 1 passed，覆盖来源、旧计划、异常元数据、主图比例与不虚构生成结果。
- `backend/.venv/Scripts/python.exe -X utf8 -m pytest backend/tests/test_visual_skill_projection.py -q`：修改前 1 failed / 1 passed（API 丢弃来源）；修改后 2 passed。
- 现有 `test_agent_api.py` 的新生成计划断言按扩展契约调整；历史手工种入的旧计划断言未改。`pytest backend/tests/test_agent_api.py backend/tests/test_visual_skill_projection.py -q`：26 passed，含历史刷新保留技能来源及付费步骤仍等待审批。
- `npm run build`：通过，输出 `index-CHJqPrvP.js`。

## 全量前端检查的遗留问题

- 默认并发 `npm run test:frontend` 出现 Vite 24678 端口冲突及模块缓存加载错误。
- 改用 `node --test --test-concurrency=1 --test-reporter=dot tests/*.test.mjs` 后，仅剩 `tests/dashboardLayout.test.mjs` 的“Agent 输入区保留添加资料与语音入口且不再显示受控访问标签”失败：未改动的 `AgentWorkbench` 在 SSR 的 `readSourceTarget` 中访问 `window`，抛出 `ReferenceError`。
- 不宣称全量前端测试通过。本轮不扩大到工作台 SSR 兼容性改造；新增功能的专项渲染测试通过。

开发和离线验证没有真实模型调用、付费生图、自动审批、密钥变更或主动修改生产任务内容。部署时重启既有本地服务，沿用标准启动恢复逻辑；健康接口和首页均返回 200，新 bundle 已生效。
