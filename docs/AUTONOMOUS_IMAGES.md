# 独立运行的电商生图后端

本流程不依赖 Codex、桌面工具、人工写提示词或人工划文字区域。图片由配置的生图 API 直接输出；后端视觉 API 负责商品分析、文案审校和图像检查，RapidOCR 负责独立识别校对。禁止本地拼接、排字、改图。只使用用户上传原图及同一任务当前最佳候选，不自动检索任何历史生成图。

## 配置与启动

后端 `.env`（仅服务端；已在 gitignore 中）需要：

```dotenv
ECOMMERCE_GENERATION_ENABLED=true
ECOMMERCE_IMAGE_BASE_URL=https://api.hanhegufei.online/v1
ECOMMERCE_IMAGE_MODEL=gpt-image-2.5
ECOMMERCE_IMAGE_KEY=服务端填写
ECOMMERCE_VISION_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
ECOMMERCE_VISION_MODEL=doubao-seed-2-0-lite-260428
ECOMMERCE_VISION_KEY=服务端填写
```

生图模型仍是目前实测的寒鹤接口模型名，不是将生图切回 Seedream。视觉模型只输出分析/检查 JSON。密钥不返回前端、不写日志。现有数据库、登录口令、storage_dir 配置继续有效。

在 `backend` 目录，使用现有 Python 3.12 虚拟环境：

```powershell
.venv/Scripts/python.exe -m pip install -e '.[test]'
.venv/Scripts/python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8135 --workers 1
```

部署时必须使用单个 ASGI worker；任务队列在该进程内顺序执行，SQLite持久化状态、请求和调用记录，不存供应商密钥。不是分布式队列。停止服务会等待当前任务完成；崩溃重启将未完成任务标为 `interrupted`，不会自动再次调用收费接口。新任务需要新的 request_id；不要在未查清旧任务结果时重提。

## 前端调用

先按原登录方式建立会话，再上传商品图。已有前端封装 `src/services/ecommerceApi.js`，无需暴露API密钥：

```javascript
const file = await ecommerceApi.upload(selectedFile);
const requestId = crypto.randomUUID(); // 保存，网络响应丢失时沿用同一个ID
const job = await ecommerceApi.create({
  request_id: requestId,
  reference_file_id: file.id,
  brief: '做一张中秋月饼电商详情长图',
  image_type: 'detail', // main / detail / sku
  style: '暖金、绛红，中秋团圆', // 或 auto 自动按品类规划
  confirmed_facts: [], // 只填真实、已确认资料；没有就留空
  max_iterations: 2,
});
// 此时仅waiting_confirmation，未调用付费模型。
// 在界面呈现job.approval及完整请求，等待用户本人点击确认后，
// POST /api/ecommerce-jobs/{id}/approve，JSON {version:job.approval.version}。
// 拒绝使用对应 /reject，JSON同上；模型工具不能代替此人工动作。
// 然后只轮询GET，不循环POST；停止条件见下方。
const progress = await ecommerceApi.get(job.id);
// progress.result.preview_url 用于预览；download_url 用于下载。
```

SKU 必须另外提供 `sku_label`，例如已确认的“单枚”；缺少时返回422，不推断口味、克重或包装。主图和SKU为1024×1024，详情为1440×3120。主图最多3条文案，详情按标题与短说明规划五段，SKU冻结用户提供的规格文字。模型未知资料保存在plan.unknowns，不打印在商品图上。

2026-09-13起：`POST /api/ecommerce-jobs` 仅创建待确认申请，返回202**不执行**。`POST /api/ecommerce-jobs/{id}/approve` 校验归属、版本、30分钟有效期、配置指纹和商品原图指纹，通过后仅首次批准派发一次；拒绝、重复点击、GET和服务重启均不自动生图。审批绑定冻结的参数、原图快照及模型配置，不能代替人工采用或发布。

同一用户相同request_id和payload只创建一次；同ID不同payload返回409。`GET /api/ecommerce-jobs/by-request/{request_id}`用于网络结果不确定后的只读核对。创建时配置revision不符返回422，需重新检查；批准时配置/图片不符返回409，过期返回410并持久化expired。任务/文件/可选conversation_id都校验用户归属。

新黑绿前端入口为“生图审批／任务”；图片模式检查通过后可提交申请，再由用户单独批准。默认不自动修正（1次生图），可显式选修正次数。规划含2次视觉调用，最多每张候选1次质检；实际费用仍由供应商用量决定。本轮采用隔离供应商验证，未重新做付费生图验收。

## 状态与迭代

- waiting_confirmation → 用户本人批准 → queued → planning（商品分析、生成前文案审校）→ generating → reviewing。
- rejected / expired：未批准执行；拒绝不等于取消正在运行的任务。
- 不通过时 correcting → reviewing，最多 max_iterations 轮，允许0至4轮。
- `completed`：全部冻结文字同时通过OCR与视觉审核，商品和版式均判consistent，没有额外问题。这是自动检查通过，不是人工验收或100%准确保证。
- `needs_review`：已达到上限或候选没有改善；保留更好的已保存版本，不能显示“已验收”。
- `failed_or_uncertain`：接口、返回JSON或质检失败；不会自动重放。已生成图片仍在attempts里可下载。
- `interrupted`：重启发现未完成任务，不自动恢复收费步骤。

GET响应含plan、attempts、selected、result、calls、total_api_seconds、actual_cost。calls分别记录视觉与生图模型、usage及耗时。实际账单未由接口返回时actual_cost为null，不能按tokens编造费用。未执行的步骤不计入调用数。

候选接受条件：此前通过的文字不能退步；商品/版式必须consistent；问题数量不能增加，并须有文字或视觉改善。文字定位由视觉模型自动提供，OCR在对应区域逐项匹配，不能用别处正确文字抵消某处错字。未分配的OCR文字也不能自动忽略。模糊、低置信度、缺框、重叠框都不能宣称通过。

## 代码位置与边界

- `backend/app/services/ecommerce_generation/`：请求/规划/质检契约，双API适配，持久化任务，自动执行引擎；复用独立测试runner的已验证调用和OCR逻辑，部署不需要独立测试目录。
- `backend/app/api/ecommerce_jobs.py`：接口、鉴权归属、后台执行及文件保存，复用现有FileStore。
- `backend/app/main.py`、`app/config.py`：生命周期与独立配置。
- `src/services/ecommerceApi.js`：旧前端调用封装；尚未替换所有旧首页/Agent入口。新 `runninghub-clone/src/backendClient.js`、`imagePreparationState.js`、`imagePreparation.js` 已接参数检查、申请、人工批准、状态核对。完整结果轮询/图库及默认入口切换仍为后续步骤。

当前限制：单进程队列，无分布式续跑或自动收费重放；真实蒙版编辑未验证，修正仍是整图编辑；视觉模型可能误判，OCR也会误识别；未知实物细节仍需更多照片。需要人工验收的图不会伪装为通过。

同一任务存储目录有进程锁，第二个服务实例会拒绝启动，以免重启恢复逻辑误标仍在运行的任务。文字定位优先使用视觉模型分配的唯一OCR行号，完整包含换行，禁止跨字段重复使用同一行；未识别或未归属文字仍不能通过。

## 验证

```powershell
.venv/Scripts/python.exe -m pytest tests/test_ecommerce_generation.py tests/test_ecommerce_api.py tests/test_files.py tests/test_persistence.py -q
```

真实月饼HTTP端到端记录存于 `verification/autonomous-images/`，最终结论见 `LIVE_RESULT.md`。四次调试任务保留了文案、换行定位和坐标格式问题及修复证据；最终实测全程自动规划、生成、检查和修正，未人工改写本次成品提示词或圈选文字区域。最终状态为 `needs_review`，不能宣传为图片质量已验收通过。
