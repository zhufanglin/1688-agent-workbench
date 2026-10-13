# 任务结果、确认与恢复

任务详情读取 `/api/tasks` 与 `/api/tasks/{id}`。输入是提交资料和执行上下文，不能在输出为空时冒充业务结果。`__intent_route__` 是内部识别记录，不是业务交付。

## 状态与操作

| 状态 | 页面动作与含义 |
| --- | --- |
| queued / needs_attention / interrupted | 存在 agent_state 时可请求 resume，由后端核对执行状态和步骤证据。 |
| waiting_confirmation | 到原会话补参，或到确认中心审核。不得直接 resume 绕过确认。 |
| running | 刷新状态，避免重复提交。 |
| failed | 查看原会话和错误原因。暂不提供“从断点重试”按钮：现有 retry 接口只创建运行记录，不能保证实际编排执行。 |
| completed | 核对产出；业务工作流可导出，不表示已发布或已人工审核。 |

`POST /api/tasks/{id}/resume` 对不可恢复状态返回 409。前端遇到 409 应刷新任务，不自动反复提交。网络异常也不代表服务端未执行，应先核对状态。

## 导出和存储

完成的 Agent 工作流通过 `/api/conversations/{conversation_id}/agent/tasks/{task_id}/export?format=md|csv|json` 下载。后端检查账号、会话归属与完成状态，按执行步骤生成内容。CSV 是表格文本，不是 XLSX；Markdown 文本不是 Word 文档。

任务和会话保存在服务数据库，当前默认 `backend/data/agent-pilot.db`。上传与生成文件默认在 `backend/data/storage/files`。下载导出文件由浏览器保存，不自动写入文件中心。部署到云端后，数据库与存储目录位于云服务器，用户下载副本仍在各自设备。

页面区分输入、产出与运行日志，但目前没有逐字段来源核验，也没有将完成状态视为外部发布成功的依据。
