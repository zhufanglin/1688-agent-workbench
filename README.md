# 1688 专项 Agent 内部试用版

这是面向制造业企业和电商采购团队的本地 Agent 工作台。FastAPI 同时提供业务 API 与编译后的 React 页面，只启动一个本地进程；页面、会话、任务、文件、人工确认、图片版本、审计和用量记录均保存在本机。

## 首次安装

需要 Node.js 20+ 与 Python 3.12。本机如果 `py -3.12` 不可用，可使用已安装的 Astral Python 标识。

```powershell
cd "C:\Users\30290\Desktop\电商部署\1688-agent-workbench"
py -V:Astral/CPython3.12.13 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -e ".\backend[test]"
Copy-Item backend\.env.example backend\.env
npm ci
```

打开 `backend\.env`，至少修改：

- `OPENAI_API_KEY`：Runtime Key，只供 Responses 和 Images API 使用。
- `INTERNAL_ACCESS_TOKEN`：内部登录口令，交给试用操作员，不要与 API Key 相同。
- `SAFETY_HASH_SECRET`：用于签名会话和生成隐私安全标识，应为独立随机值。

可选配置：

- `OPENAI_ADMIN_KEY`：仅用于组织级 Usage/Costs 对账，不参与模型调用。
- `OPENAI_PROJECT_ID`：把官方用量和 Costs 限定到本试用项目。

## 启动

双击或在 PowerShell 运行：

```powershell
.\start-agent-pilot.bat
```

脚本会构建前端，并由一个 FastAPI 进程在 `127.0.0.1:8131` 提供页面和 `/api`。首次打开页面需输入 `INTERNAL_ACCESS_TOKEN`。

## 自动验证

```powershell
npm run check
```

该命令依次运行前端单元测试、Vite 生产构建和后端测试。测试使用假的 OpenAI 客户端，不产生真实模型费用。

生产构建也可以运行：

```powershell
.\build-production.bat
```

## 模型与执行规则

- Luna：快速理解、提取和普通整理。
- Terra：业务分析、Skill 执行和常规规划。
- Sol：复杂规划、异常恢复与重要结果审核。
- Image 2：商品图生成和参考图编辑；生成结果必须人工选择版本。
- 普通数据库查询、文件校验、流程状态机和费用汇总由后端代码完成，不调用模型。

自动建议模式只推荐模型，不发起付费调用。发布、采购、付费、联系供应商和外部写入等动作必须进入人工确认；在聊天框输入“通过”不能绕过确认 API。

## 用量说明

每次文本和图片调用会保存模型、tokens/图片、耗时、状态和错误码。用量页面有两类金额：

- 本地估算：根据 SQLite 中生效日期对应的价格快照计算，明确标注“非发票”；没有价格快照时不虚构费用。
- 官方 Costs：使用 `OPENAI_ADMIN_KEY` 调用组织 Costs 接口，单独显示并与本地估算对比。

官方 Usage 与 Costs 的记账方式可能存在细微差异，财务核对以 Costs/账单为准。

## 本地数据、备份与恢复

默认目录：

- SQLite：`backend\data\agent-pilot.db`
- 上传和生成文件：`backend\data\storage\files`
- 临时上传：`backend\data\storage\tmp`

备份时先停止服务，再复制整个 `backend\data` 目录。恢复时同样在服务停止状态下覆盖该目录。

若只需重置试用数据库而保留上传源文件：

1. 停止服务。
2. 备份 `backend\data\agent-pilot.db`。
3. 删除该数据库文件，不要删除 `backend\data\storage`。
4. 重新启动，后端会创建空数据库和试用用户。

数据库重置后，保留的存储文件没有数据库索引，不会自动出现在文件中心；如需继续使用应重新上传或恢复数据库备份。

## 安全边界

- API Key、Admin Key、平台密码、Cookie 和 Token 不写入前端源代码、LocalStorage 或构建产物。
- 会话 Cookie 为 `HttpOnly`、`SameSite=Strict`，只包含签名后的用户 ID 和过期时间。
- 发送给 OpenAI 的 `safety_identifier` 是用户 ID 的 HMAC-SHA256，不含邮箱、显示名、IP 或本地路径。
- 服务重启会把遗留的 `running` 运行记录标为 `interrupted`，并让对应任务进入 `needs_attention`。
- 完整人工验收步骤见 [AGENT_PILOT_CHECKLIST.md](verification/AGENT_PILOT_CHECKLIST.md)。
