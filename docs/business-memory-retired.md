# 经营记忆模块退役

2026-09-13 用户要求完全移除，不仅隐藏入口。

- 删除经营记忆页面、选择弹窗、候选卡、前端调用器和专用后台查询/保存/复用服务。
- 不再挂载 /api/memories；Agent 请求不接受 memory_refs；聊天不查询、生成候选或注入经营记忆，恢复任务不再读取该表。
- 历史消息保留为文本；旧任务的 memory_sources / memory_conflicts 快照不再传给商品模型。当前对话上下文、商品任务事实和已有文件保留。
- business_memories 表仅封存（部署前有 2 条），不删用户数据库记录。源码备份在 C:/Users/30290/Desktop/电商部署/module-backups/business-memory-3fd3646283df41e9aa500dfed63f54f0，可恢复。
- ImageSizePicker 原借用记忆组件按钮样式，已迁到自己的样式文件，避免移除记忆后影响生图设置。

验收：相关后端 42 passed，前端 15 passed；独立只读复核 Approved。新增测试验证 API 退役、旧引用拒绝、SQL 监听下聊天不读写记忆表、历史快照过滤，以及历史消息/普通任务保留。原业务测试明确关闭 ecommerce 新路由并隔离 .env，image25 使用独立启用的测试。

本轮未跑全量回归或真实付费模型。构建 index-jjZS1iwR.js / index-DlrFGOSY.css，包含另一个任务已验收的 image25 修正循环与质检卡片。部署后以 health、OpenAPI 与实际 bundle 校验为准。
