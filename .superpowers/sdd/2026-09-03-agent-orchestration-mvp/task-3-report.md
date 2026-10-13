# Task 3 执行报告：同一 Task/TaskRun 的多 Skill 执行

## 状态

已完成。`SkillExecutor.execute_in_task(...)` 可以在一个既有 `Task` 和一个运行中的 `TaskRun` 内串行执行多个文本 Skill；每次只创建并完成/失败自己的 `SkillRun`，不关闭父 `TaskRun`。既有 `execute(...)` 保持独立执行兼容：它仍创建自己的 Task/TaskRun，委派给 `execute_in_task(...)`，然后由包装器结束该独立运行。

未使用 Ark；测试全部使用已有的假模型网关。未初始化或使用 Git。

## 修改文件

- `backend/app/services/skill_registry.py`
  - 新增 `SkillExecutor.execute_in_task(...)`。
  - 文本 Skill 的输入、输出、状态记录留在嵌套执行路径；父 TaskRun 保持运行中。
  - `execute(...)` 改为创建独立父对象后委派，并在成功或失败时结束其独立运行。
  - 保持专用 image handler 在文本路径中被拒绝；无效输出在独立包装器中保留错误详情。
- `backend/app/repositories/tasks.py`
  - 新增 `get_run_for_task(...)`，验证传入 TaskRun 属于指定 Task。
- `backend/tests/test_skills.py`
  - 新增两段 fake text Skill 复用一个既有 Task/TaskRun 的测试。
  - 新增专用 image handler 在 `execute_in_task(...)` 前置拒绝的测试。
  - 扩展无效输出的独立执行断言，确认兼容路径保留错误详情。

`backend/tests/test_pilot_workflow.py` 未修改；按任务要求参与指定回归验证。

## 红/绿证据

### 红灯

新增的 `test_execute_in_task_records_multiple_text_skills_without_finishing_parent_run` 首次运行失败：

```text
AttributeError: 'SkillExecutor' object has no attribute 'execute_in_task'
```

该失败直接证明新增接口尚不存在，而不是测试装配错误。

兼容性自审后，新增的 `task.error_json["message"]` 断言在最小实现缺少错误详情透传时失败：

```text
KeyError: 'message'
```

随后为 `InvalidSkillOutput` 保留失败详情，并由独立包装器写入父 TaskRun。

### 绿灯

最终新增双 Skill 测试验证：两个结果引用同一 Task；数据库中只有一个 Task、两个 SkillRun；两个 SkillRun 都关联同一 TaskRun；父 TaskRun 状态仍为 `running` 且 `finished_at` 为 `None`。专用 image handler 在创建 SkillRun 或调用模型前被拒绝。

## 测试命令与结果

在 `backend` 目录执行：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_skills.py tests\test_pilot_workflow.py -q
```

结果：`8 passed in 4.04s`

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：`68 passed in 22.66s`

## 自审

- 已逐项核对任务简报中的接口、同一父运行、SkillRun 成功/失败记录、独立执行兼容、专用 handler 拒绝和指定测试要求。
- `execute_in_task(...)` 不调用 `finish_run(...)`；因此不会提前关闭父 TaskRun。只有独立 `execute(...)` 包装器根据最终结果调用 `finish_run(...)`。
- 输入在创建 SkillRun 前经 Pydantic 校验；输出在模型调用后经结构化 schema 校验。
- TaskRun 与 Task 的归属通过仓储查询验证；非运行中的父 TaskRun 也会被拒绝。
- 未改变 workflow key、Skill 名称、前端或 API 行为。

## 顾虑

无已知阻塞或失败。当前 `execute_in_task(...)` 对嵌套 Skill 的异常只标记 SkillRun 失败并继续保持父 TaskRun 运行；这是本任务“后续工作流步骤可能仍存在”的要求。上层工作流应在自身终止时决定父 TaskRun 是否失败或完成。
