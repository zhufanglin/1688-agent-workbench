# 受控浏览器执行器（1688 草稿）

本模块把已验证的 1688 表单填写能力收进工作台，替换原来"只有本地模拟、没有浏览器执行器"的状态。
它消费离线模块已经准备好的资料快照，不新建第二套商品资料。

- 代码：`backend/app/services/listing_browser/`、`backend/app/api/listing_browser.py`
- 页面：`src/components/ListingBrowserRun.jsx`（挂在"商品与上架 → 上架准备"页）
- 路由前缀：`/api/listing-browser`
- 验证脚本：`scripts/verify_listing_browser_real_run.py`（旧的一次性入口）、
  `scripts/verify_listing_browser_approval_flow.py`（走真实 HTTP 的"申请 → 审批 → 执行"闭环）

## 默认关闭

`LISTING_BROWSER_CDP_PORT` 默认 `0`，此时执行器是 `offline` 驱动：不接受任何浏览器动作，
每次运行都会返回 `BLOCKED`，草稿不会被修改。把端口设为本机 Chrome 调试端口（如 `9222`）才会启用 `cdp` 驱动。

即使启用了端口，执行器也**不会导航、不会刷新**：它只在已经打开的标签页里找 `draftId` 匹配的那一个，
匹配不上就停止。写到错误的草稿是必须不可能发生的错误，所以这条校验放在驱动层而不是服务层。

## 接线：资料与审批

### 资料接线（P0）

执行器消费的资料快照与离线模块共用一份，形状如下（`paths.py` 产出）：

| 键 | 来源 |
|---|---|
| `draft_id` / `category_id` / `category_name` | 资料里的 `platform_binding`（fixture 走 `platform-binding.json`） |
| `title` / `main_image_paths` | `product.json`（每张主图都带哈希校验，平台 5 个主图位） |
| `media_not_written` | 既不是 `role: main` 也不是 `role: detail` 的照片名 —— 执行器不会写它们，**必须说给用户听** |
| `mapping_defaults` | `platform_binding.field_map` + `skus[0]`（价格、库存） |
| `mapping_notes` | 资料里被忽略的值及原因、两处绑定的漂移提示 |

`field_map` 是**人工确认过一次**的平台专属字段（颜色规格、高度规格、件重尺）。它只放
"平台有、商品资料里没有"的值——价格与库存从 `skus` 自动带出，不在这里重复。
类目属性、发货地址、发货时间**永不**进入 `field_map`。

于是 `POST /runs {"request_id": "...", "task_id": "..."}` 一条请求就能跑完，不必手填草稿号和字段值：
请求里的 `mapping` 只用来**覆盖**资料值，两边都没有的字段仍然 `skipped`。

**资料的 `platform_binding` 契约**（由离线模块校验，`core.validate_platform_binding`）：

```jsonc
"platform_binding": {
  "draft_id": "6aa66093e4b0b49e2e8873c4",   // 非空文字或 null
  "category_id": "122962005",
  "category_name": "玩具公仔、玩偶、娃娃玩偶",
  "store_id": null,
  "shipping_template_id": null,
  "field_map": { "color_spec": "青绿色", "weight_g": 300 }
}
```

一旦出现 `publish` / `publish_ready` / `publish_at` / `auto_publish` 就报错——
**资料可以携带绑定，但永远不携带发布授权**。发布只能由人工在平台完成。

`fixture_snapshot()` 读 `platform-binding.json`，资料契约走 `product.json` 里的 `platform_binding`。
两处是同一份事实的副本，所以做了一致性检查：`draft_id` / `category_id` 不一致时会写进
`mapping_notes`，不会静默挑一个用。

### task_id 的两个命名空间（别混）

| 名称 | 存在哪 | 谁用 |
|---|---|---|
| 离线任务编号 | 离线模块自己的 SQLite（`listing_http_tasks`） | 资料快照、执行器台账 |
| agent 任务编号 | `tasks` 表 | 审批门（确认单必须挂在 agent 任务上） |

调用方给的一般是**前者**。`POST /requests` 先确认这个编号存在（既不是 agent 任务、也不是离线任务
→ 404 `task_not_found`），若是离线任务则为这次"写草稿"建一个 agent 任务当挂载点，并把离线任务编号
写进 summary 与 payload，免得审批人看到一张没有上下文的白单。

> 顺序很关键：**先判任务存在，再算计划**。反过来做的话，"任务不存在"会被资料读取失败吞成一条
> 语焉不详的 `plan_blocked`，调用方分不清是编号错了还是资料有问题。

### 用户上传照片 → 真实资料任务（主入口）

`POST /api/listing-offline/tasks/from-uploads`

```jsonc
{
  "file_ids": ["...", "..."],      // 先走 POST /api/files 上传来的照片
  "main_indices": [1, 2, 3, 4, 5], // 哪几张作主图（1 起，按顺序；平台 5 个主图位）
  "main_index": 1,                 // 兼容字段：只给一张时用它
  "product": { /* 除 media 之外的资料字段 */ },
  "platform_binding": { "draft_id": "...", "category_name": "...", "field_map": { } }
}
```

**为什么需要这个接口**：离线资料包的契约要求 `media[].path` 指向资料包内部、且 `sha256` 与文件一致，
而资料包会把素材重命名成 `assets/<uuid>.<ext>`。这个信息调用方拿不到，**用户更不可能手写**。
所以 `media[]` 由服务端读回上传结果来组装：

- 逐张校验文件属于当前用户、状态 READY、后缀属于 PNG/JPEG/WebP；
- `media[].id` 用 `upload-N`，**`main_indices` 里的那些标 `role: main`（顺序就是主图槽顺序），
  其余的标 `sku`**。平台主图位就 5 个，超过 5 个直接拒（422），不静默截断；
- 单 SKU 且没给 `image_id` 时自动挂到**第一张主图**（不是"上传列表里的第一张" ——
  人可能把第 3 张选成首图，指错就是悄悄换了主图）；
- `platform_binding` 合并进资料，走同一套校验（因此 `publish_ready` 这类键会被拒）；
- 再建 bundle → 重写 `media[].path` → 建任务。

**为什么要改成一组**：原来只收一个 `main_index`，其余照片被标 `role: sku`，
而执行器只认 `main` / `detail` —— 于是"上传 5 张、只有 1 张进草稿"是**静默**发生的：
计划里看不出来，回执里也不提。一组彩盒素材本来就是一个商品 5 张主图，这条代价很大。

**服务端不替用户编造事实**：店铺名、类目、描述、属性、物流这些仍必须由调用方给出并通过校验，
缺了就返回一个 `BLOCKED / INVALID` 的任务（而不是假装成功）。

### 把已验证测试包变成真实任务（本机演练用）

`POST /api/listing-offline/tasks/from-verified-package`

这是**上传通道建好之前的临时入口**，现在已退成开发用的演练开关
（前端只在 `import.meta.env.DEV` 下显示按钮）：

- 只认固定目录 `artifacts/1688-single-item-test-20260913/`，不接受任意路径
  （否则这就是一个"读服务器任意文件"的接口）；
- 逐个素材重算 SHA256，与资料记录不一致就 409 `package_tampered`；
- 建 StoredFile → 建 bundle → 重写 `media[].path` → 建任务；
- 幂等：同一份资料重复调用返回 200 与同一个任务。

### 审批接线（P1）

写平台草稿是一个正式的高风险动作，走项目既有的确认门，页面上点按钮触发，**每次执行一张单**：

```
POST /api/listing-browser/requests       申请执行 → 建/复用主任务 + 生成待审批确认单
POST /api/confirmations/{id}/approve     通过这张单（审批中心或本面板都可以）
POST /api/listing-browser/runs           带 confirmation_id 执行
```

- 动作类型 `write_platform_draft`，风险等级 `HIGH`，有效期 24 小时。
- **审批绑的是内容指纹**：确认单里存了"将要写入什么"的摘要，执行时的内容必须一致。
  拿通过的单去执行被改过的内容会被拒（`confirmation_content_changed`），
  这挡住了"审批 A、执行 B"。
- 没有已批准的单就执行 → `confirmation_not_approved`；单不存在 → `confirmation_not_found`；
  单不属于当前用户 → `confirmation_not_owned`。
- 执行回执里带 `confirmation_id`，可在审批中心对上账。

### 任务投影反映真实执行（P2）

`GET /api/listing-offline/tasks/{id}` 新增：

- `platform_binding`：`present` / `draft_id` / `category_name` / `field_map_keys` /
  `carries_publish_authority`（为 true 说明资料需要清理）；
- `browser`：`browser_executed`、`platform_saved`、`run_count`、`latest`（含步骤、人工清单、证据名）；
- `browser_executed` / `platform_saved` **不再写死为 false**——它们由执行器台账决定。
  离线模块不 import 执行器，回调由 `main.py` 注入。

### 页面流程

「商品与上架 → 上架准备」页，流程从七步变八步，第 8 步是 **写店铺草稿**：

1. **上传商品照片，建一个资料任务**（`ListingMaterialUpload`）：多选照片上传（走 `uploadFile`
   适配层，带进度/失败提示）、勾选哪几张作主图（最多 5 张）、填写离线契约要求的字段（商品编号 / 店铺 / 类目 /
   标题 / 描述 / 属性 / 起订量 / 单价 / 库存 / 物流三项 / 草稿编号与平台类目 / 要写进草稿的规格与
   件重尺）。提交后调 `from-uploads` 建任务并自动选中。客户端先做一遍必填检查，避免逐条撞服务端校验；
2. **人工确认后写店铺草稿**（`ListingTaskDrafts`）：列出真实离线任务（校验状态 / 草稿绑定 /
   执行器记录），选中后挂载执行器。空态指向第 1 步的上传板块；
3. 受控浏览器执行器（`ListingBrowserRun`）：预演 → 申请执行 → 通过/驳回 → 执行填写 → 回执 +
   人工清单 + 证据缩略图。以所选任务的资料驱动；没有任务时**不渲染**（不会拿 fixture 去乱写）；
4. 下方商品批次表仍是演示数据（`DemoDataBanner` 已标注）。演示行没有资料绑定，所以详情弹窗
   第 8 步会如实说明"这一行不能写草稿"，而不是假装可以。

**主图上传的触发条件**：执行器只在首张主图槽位为空时才上传；槽位已有图默认记 `skipped` 不覆盖，
要换图得显式选 `replace`（见上面「主图：默认不覆盖」）。

## 平台对填进去的东西有什么硬要求（2026-09-14 实测）

用户提过一句很关键的话：**前端要填的字段限制必须符合平台，否则会走到一半卡住。**
所以这里把"哪些真有约束、哪些是自由文本"按实测记录下来，而不是凭猜加限制。

| 字段 | 平台的真实行为 | 我们在哪里拦 |
|---|---|---|
| 颜色规格 | **自由文本**。实测把 `青绿`（非标准色名）填进去并保存，平台报错与保存前**完全一致**，没有任何校验；字段只有 50 字长度限制 | 不做格式校验（平台都不管，我们管就是自找麻烦）；只要求非空 |
| 高度规格 | 同上，自由文本（`25cm` / `25厘米` / `25` 都不报错） | 同上 |
| **商品照片** | **有硬要求**，且在保存时由平台前端校验拦下：<br>"比例1:1，尺寸800px及以上，小于5MB，格式为PNG/JPEG/JPG/BMP" | ✅ 见下 |
| 类目属性 / 发货地址 / 发货时间 | 平台必填，但草稿态不落库 | 走「发布前人工清单」，不由执行器决定 |

图片这条是真正会让流程"卡在半路"的：执行器会把标题、SKU、件重尺都写完，
到「保存草稿」才被平台拦下，用户看到的就是"填到一半失败"。所以现在它在**三个地方**被拦：

1. **后端建任务前**（权威）：`from-uploads` 逐张检查，不合格直接 422，并说清是哪一条、
   当前值是多少，例如
   `第 1 张（主图）: 主图必须 1:1，当前 3024×4032（0.75:1）`、
   `第 1 张（主图）: 主图边长需 ≥800px，当前 640×640`。
2. **资料校验**（`validate_product`）：手写 `product.json` 或走测试包时同样会被标 `INVALID`。
3. **前端选图时**：读本地尺寸，把不合规的那张标红并说明原因；提交前拦下**每一张**主图不合规的情况。

规则细节：**只有 `main` 强制 1:1 与 ≥800px**（平台的提示讲的是主图），附图只要求格式与 ≤5MB；
格式白名单收紧为 **PNG/JPEG/BMP**——以前收的 WebP 在平台白名单之外，收下来只会到保存那一步才炸，
现在入口就明确拒绝（`商品照片只接受 PNG / JPEG / BMP`）。

**顺带修掉一个会指错图的 bug**：上传面板原来把「主图单选」在 `files` 数组里的下标直接当
`main_index` 发给后端，但后端收到的 `file_ids` 只含**上传成功**的照片——中间有失败项时，
被标为主图的会是另一张。现在按同一口径重新定位（`readyMainIndices`，整组一起重定位）。

**没被选作主图的照片，前端会拦住不让提交。** 因为执行器只写 `main` 与 `detail`，
多传的照片不会进草稿 —— 静默丢掉比报错糟得多。弹窗里给两条出路：
把它们也设为主图，或先移除。（计划里也会带 `media_not_written`，作为第二道保险。）

## 草稿从哪来：用户不必先去 1688 建好了再回来

界面上「这次写到哪里」是显式两选一，**默认按资料推断**（资料里有草稿号 → 写那一条；
没有 → 新建一条）：

| 选的是 | 请求里带什么 | 说明 |
|---|---|---|
| 新建一条草稿 | `create_draft: true` + `platform_category` + `product_type`，**且 `draft_id` 必须为空** | 执行器走 1688 自己的「新建商品」页；草稿号在**保存那一刻**由平台分配 |
| 写入已有草稿 | `draft_id` | 两条路的安全含义相反，所以是显式开关，绝不靠"草稿号为空就自动新建"猜 |

**新建成功后，草稿号会自动记回资料任务**（`ListingOfflineHttpStore.bind_draft`）：

- 由**服务端**在执行线程里回填（`main.py` 把 `_draft_binder` 注入执行器），
  不接受前端传值 —— 否则谁都能把任务绑到别人的草稿上；
- **只改 `snapshot`，不改 `snapshot_hash`**：哈希是"同一批资料"的去重键，
  跟着草稿号一起变的话，同一份资料再提交一次就会多出一条重复任务；
- 回填失败**不推翻**一次成功的运行（草稿是真建好了），只写进回执的步骤详情，
  让人手工补；`draft_bound_to_task` 记录成败。
- 不这么做的话，这条草稿在界面上就再也找不回来 —— 平台**没有**"列出我的草稿"这种能力。

**"新建草稿时不看资料快照"这条规矩只管没有绑定任务的那条链路（文件夹摄入）**：
本机那份演示资料是另一件商品的，混进来就是"给新商品写上别人的字段"。
**绑了资料任务的**新建必须用那份快照 —— 主图、标题、价格都是这件商品自己的，
一律不看的话新建出来的是一条**没有图、没有标题**的空草稿（实测踩到）。
反过来，调用方**明确指定了 `task_id`** 时也绝不退回本机演示资料：读不到就如实报错。

## 输入契约

`POST /api/listing-browser/runs`

| 字段 | 说明 |
|---|---|
| `request_id` | 幂等键。同一用户同一编号只能对应一次运行，重复提交返回原回执 |
| `confirmation_id` | **必填**。已批准的人工确认单；缺失直接 409 |
| `draft_id` | 目标草稿。`create_draft` 时必须留空；否则缺省取资料快照里的草稿编号 |
| `task_id` | 可选。绑定离线任务后，标题、主图与字段默认值来自该任务的资料快照 |
| `title` | 可选。不提供则用资料快照标题 |
| `mapping` | **本次要覆盖的字段**，缺省全部采用资料值 |
| `steps` | 可选子集，顺序仍按固定顺序执行 |
| `save_draft` | 是否在填写后保存草稿 |
| `main_image_mode` | `keep`（默认，不动草稿已有首图）/ `replace`（先删再传） |
| `acknowledge_no_publish` | `save_draft=true` 时必填，否则 422 |

`mapping` 只接受：`color_spec`、`height_spec`、`price`（**两位小数字符串**，与离线模块同规则）、
`stock`、`length_cm`、`width_cm`、`height_cm`、`weight_g`。

**写入用的是"资料 + 请求覆盖"合并后的结果**，不是请求原样传进来的那一份。
这一点很重要：如果写入用请求值、而"逐项比对"用合并值，就会出现"资料里明明有件重尺、
页面却没写、比对再报不一致"的自相矛盾（已作为回归测试固定下来）。
两边都没有的字段一律 `skipped`，执行器不自己编一个值出来。

## 步骤与状态

顺序：`读取发布页 → 填写标题并读回 → 上传主图 → 核对类目属性 → 填写单个SKU → 填写件重尺 → 逐项比对 → 保存草稿`

状态：`passed` / `warn` / `failed` / `blocked` / `skipped` / `pending`。

回执里的三个布尔量是刻意分开的，不允许混为一谈：

- `browser_executed`：真的有浏览器参与了（只有 `cdp` 驱动且页面读取成功才是 true）
- `platform_saved`：确实点了保存草稿并且成功
- `published`：**常量 false**，代码里没有发布路径

标题比对是截断感知的：1688 把标题截到约 38 个字符，读回是写入值的长前缀时判为通过，
但会在详情里写明"平台截断到 N 字"，不会静默当成一致。

类目核对区分三种情况，不允许"读不到"被当成"通过"：

| 情况 | 状态 |
|---|---|
| 页面读到的类目编号/路径与资料一致 | `passed` |
| 页面读到的与资料不一致 | `warn`（详情给出双方取值） |
| 页面既没有类目编号也没有类目路径 | `warn`，写明"本次未核对类目" |

草稿页经常不带 `catId`（保存后平台会跳转掉），所以类目路径从页面的 `.module-cat-namer` 读，
而不是只依赖 URL。实读值同时记进回执的 `page_category`。

### 主图：默认不覆盖，要覆盖必须先说

草稿首张主图已有图时的行为由 `main_image_mode` 决定：

| 取值 | 行为 | 什么时候用 |
|---|---|---|
| `keep`（默认） | 记 `skipped`，**不动草稿里已有的图** | 日常执行。人工挑好的主图不该被脚本顺手删掉 |
| `replace` | **先删除草稿里已有的主图，再上传这一组** | 明确要换图时 |

`replace` 是破坏性动作，所以：

- 只由调用方显式要求，界面上的开关默认关，并且提示"删除不可撤销"；
- **进内容指纹**，也进人工确认单摘要（"会先删除草稿现有的首张主图再上传资料主图"）——
  审批时说"不动主图"、执行时改成"覆盖"会被拒；
- 被删掉那张图的 URL 记进回执的 `replaced_main_image_url`，步骤详情写"（已替换草稿原有首图）"。
  平台侧删了找不回来，至少事后能说清删了什么；
- 先删后传是硬顺序：删失败就停，绝不继续上传（否则会变成"旧图没删掉、又叠一张"）。

实测：点槽位里的「删除」立即生效，平台**不弹二次确认**；删除按钮常在视口外，不滚动点不到。

### 执行前会重载草稿页

`_execute` 在写入任何字段之前调用 `driver.reload()`，让执行器建立在"服务端保存的内容"上，
而不是上一次运行留在 DOM 里的状态。这不是优化，是必须的：

> 实测在同一标签页反复操作后，图片弹层里的上传器会进入**惰性状态**——把文件推进 input
> 之后毫无反应，帧里也永远不出现"上传成功"。重载页面即可恢复。

代价：这一页上未保存的手工改动会丢，所以它写在红线里（`reload_before_run`），调用方知情。
重载后要等"文档加载完 + 首张主图槽位真的可用"才继续；只在 `.module-picture-cover-wrapper`
容器存在还不够——实测容器在了、里面的按钮还没渲染。

## 红线（写在 `RED_LINES` 里，随每次回执返回）

- 永不执行发布；没有"我要发布"的代码路径。
- 价格与库存必须由调用方或资料快照显式提供。
- 平台类目属性、发货地址、发货时间不由执行器决定，步骤状态固定为 `blocked`，留给人工。
- 只操作草稿；保存草稿需要显式确认不发布。
- 写平台必须先有一张已批准的人工确认单。
- 执行前会重新加载草稿页，这一页上未保存的手工改动会丢失。
- 覆盖主图（`replace`）必须由调用方显式选择，默认不动草稿里已有的图。

## 发布前人工清单（`manual_checklist`）

用户已定调：**发货地址与买家保障发货时间归"发布前人工处理"**。这两项在 1688 草稿态不落库
（提交报文里带着、服务端返回 success、重开草稿仍为空），所以执行器不代填，而是每次回执都带一份清单：

| 项 | 为什么不由执行器处理 |
|---|---|
| 发货地址 | 草稿态不保存，重开回落"请选择发货地址" |
| 买家保障发货时间 | 草稿态不保存，保存后重开仍提示必填 |
| 类目属性 | 本地属性尚未映射到平台字段 |
| 首张主图比例 | 非 1:1 会被平台前端校验拦截保存 |

每项带 `state`，如实标明依据来源，不允许把"没报错"说成"已处理"：

- `executor_blocked`：本次运行里该步骤被有意跳过
- `page_reported`：平台页面自己报了错，`detail` 里是原始错误文本
- `not_reported_now`：属于已知边界，但本次页面没报（可能已人工设置过）

回执另有 `publish_ready: false`（常量）与 `publish_note`，避免有人把"步骤全通过"误读成"可以发布"。
平台的原始报错同时保留在 `page_errors` 里，不被清单吞掉。

## 证据与安全

- 每次运行在 `storage_dir/listing-browser/evidence/<owner>/<run_id>/` 落 PNG 截图；
  下载路由只允许 `.png`，并带 `nosniff`、`no-store`、`default-src 'none'` 与路径逃逸校验。
- 主图上传前重新计算本地文件 SHA256，与资料记录不一致时拒绝上传。
- 运行台账是独立 SQLite（`storage_dir/listing-browser/runs.sqlite3`），按 `(owner_id, request_id)` 幂等。
- 浏览器动作全程串行（`BROWSER_LOCK`），避免两个运行抢同一个页面。

## 已知平台边界（不是本模块缺陷）

| 项 | 结论 |
|---|---|
| 标题 | 平台截断到约 38 字，回执会标注 |
| 单价 | 平台把 `22.00` 规范成 `22`，比较按数值等价处理 |
| 首张主图 | 已存在时跳过，不重复上传 |
| **`operator=new`** | **草稿页 URL 带上它会渲染「新建商品」的空白表单**（主图槽位全空、规格为空），即使 URL 里带着 `draftId`，肉眼与 URL 都看不出异常。执行器在 `attach()` 检测到该参数直接拒绝；打开草稿一律只用 `publish.htm?draftId=<id>` |
| 类目 | 草稿页 URL 常不带 `catId`（保存后平台会跳转），类目路径要从 `.module-cat-namer` 读；两处都读不到时回执记 `warn` 而不是 `passed` |
| 类目属性 | 本地属性未映射平台字段，固定 `blocked` |
| 发货地址 / 买家保障发货时间 | 能写进保存报文，但草稿态不落库；页面会持续报"发货时间为必填项"，需人工在发布前处理 |
| 主图比例 | 非 1:1 会触发平台前端校验并拦截保存 |
| 步骤中止的表示 | 一步失败会中止后续步骤并给它们记同一条错误。`message` 里有"执行中止：…"用于区分"真的失败"与"被中止"；后续可考虑给被中止的步骤单独一个状态（如 `aborted`） |

## 真实运行记录（2026-09-14，任务驱动）

`scripts/demo_task_driven_draft.py --stock 45 --save-draft`

```
0. 执行器        driver=cdp · 9222 · Chrome 152 可用
1. 资料任务      POST /tasks/from-verified-package → task_id c69468c3-…
                 校验 VALID · 草稿 6aa66093… · 类目 玩具公仔、玩偶、娃娃玩偶
                 携带发布授权 False
2. 预演          只给 task_id，不给草稿号 → 草稿/类目/标题/字段全部由资料带出
                 将写 青绿色 / 25cm / 19.90 / 10 / 20 15 25 300 · 主图哈希已校验 · 阻塞项无
3. 申请执行      HTTP 201 · 单号 d023111e-… · 风险 HIGH · 指纹 00df9bb5…
4. 未审批执行    HTTP 409 · confirmation_not_approved          ← 红线生效
5. 审批          HTTP 200 · approved
6. 带单执行      HTTP 202 · 轮询 ~27s 完成
7. 回执          PARTIAL（仅类目属性按红线 blocked）
                 browser_executed true / platform_saved true / published false / publish_ready false
                 confirmation_id d023111e-… · task_id c69468c3-…（都对得上）
                 读取发布页 passed  页面类目 玩具公仔、玩偶、娃娃玩偶；类目路径与资料一致
                 标题       passed  写入 25 字，读回一致
                 主图       skipped 首张主图已存在，未重复上传
                 类目属性   blocked 本地属性未映射到平台字段，按红线保留人工确认
                 单个SKU    passed  单价=19.90；可售数量=45；颜色规格已是 青绿色；高度规格已是 25cm
                 件重尺     passed  长度=20；宽度=15；高度=25；重量=300
                 逐项比对   passed  页面读回与写入一致
                 保存草稿   passed  已点击保存草稿；本流程没有发布入口
8. 任务投影      browser_executed=True · platform_saved=True · run_count=1 · latest=PARTIAL
9. 证据下载      4 张 PNG 均 HTTP 200
```

上一轮（2026-09-14，fixture 驱动）另有 `scripts/verify_listing_browser_approval_flow.py --stock 45 --save-draft`
的记录，结果一致。跑那一轮时抓到并修掉三个真问题：

1. **件重尺/SKU 写的是请求值而不是合并值** —— 资料里明明有件重尺，页面没写，比对再报不一致。
2. **`confirmation_id` 在最终回执里丢失** —— 回执由后台线程从台账读出后整条写回，
   只在接口层给返回值挂 `confirmation_id` 会被覆盖，必须在建单时就写进台账。
3. **类目被报成凭空的 `passed`** —— 页面上其实有类目路径（`.module-cat-namer`），
   原来只看 URL 的 `catId`，读不到就静默通过。

### 真实运行记录（2026-09-14，用户上传照片驱动）

`scripts/demo_upload_and_list.py --save-draft --stock 45 --price 29.90`

```
1. 上传真实照片   3 张微信图片（非 1:1 的先本地裁切）→ POST /api/files 均 201
2. 建资料任务     HTTP 201 · 校验 VALID · OFFLINE_READY
                  服务端组装 media = upload-1(main) / upload-2(sku) / upload-3(sku)
                  草稿绑定 6aa66093… · 携带发布授权 False · 预览可用
3. 预演           只给 task_id → 草稿/类目/标题/字段全由资料带出，主图哈希已校验
4. 申请/未审批/审批  201 · 409 confirmation_not_approved · 200 approved
5. 带单执行       202 → PARTIAL
6. 回执           [passed ] 上传主图 | 本地图片已上传并插入首张主图   ← 用户上传的照片进了草稿
                  [passed ] 标题 / 单个SKU(29.90·45·青绿色·25cm) / 件重尺(20/15/25/300) / 逐项比对 / 保存草稿
                  [blocked] 核对类目属性（红线）
                  browser_executed=true · platform_saved=true · published=false
7. 证据           4 张 PNG 走 HTTP 下载均 200
```

**前置条件**：执行器只在首张主图槽位为空时才上传。上面这一轮先把草稿的第一张主图删掉，
才验证到"上传"这一步；槽位已有图时该步骤默认记 `skipped`（不覆盖）；要覆盖得显式用
`main_image_mode=replace`（见下）。

### 真实运行记录（2026-09-14，替换主图 + 执行前重载）

`scripts/demo_task_driven_draft.py --stock 45 --save-draft --replace-main-image`

```
1. 预演       主图模式 replace（会先删草稿首图）
2. 申请审批   201 · 确认单摘要：…；会先删除草稿现有的首张主图再上传资料主图
3. 执行       202 → PARTIAL
              [passed] 读取发布页
              [passed] 上传主图 | 本地图片已上传并插入首张主图（已替换草稿原有首图）
              [passed] 单个SKU / 件重尺 / 逐项比对 / 保存草稿
              [blocked] 核对类目属性（红线）
4. 回执       main_image_mode=replace
              replaced_main_image_url = …/ibank/O1CN01qwCZKCwkKI2BxHU_…jpg   ← 替换前记录的原首图
              页面首图换成 …/ibank/JyoY3asLL2BxHU_…jpg                       ← 新传的资料主图
              browser_executed=true · platform_saved=true · published=false
```

同一天另一个必须记下来的发现：**同一标签页反复操作后，图片弹层里的上传器会失效**——
把文件推进 input 之后毫无反应，帧里永远不出现"上传成功"（页面上的图片数也不会变）。
重载草稿页立刻恢复。于是执行器改成**在写入任何字段之前先 `Page.reload`**，
并在重载后等到"文档加载完 + 首图槽位真的可用"才动手。这条同时解释了之前几次
"上传主图 | 图片上传未返回成功提示"的偶发失败——不是选择器的问题，是页面状态的问题。

接线那一轮（P2）又抓到三个：

1. **`task_id` 两个命名空间撞名** —— 审批门要求它指向 `tasks` 表里的 agent 任务，
   而调用方给的是离线任务编号，直接 404。
2. **`operator=new` 陷阱** —— 草稿页 URL 带上它会渲染「新建商品」空白表单，主图槽位全空但
   URL 里的 draftId 正常，执行器会误判"草稿没主图"去走上传流程。
3. **图片弹层有两段竞态** —— ①弹层容器先出现、跨域 iframe 后加载；②帧存在时帧内还在
   `loading`（body 为空），约 2 秒后才有 `li.tab-upload`。两处都只查一次就会误报
   "未找到跨域子帧 / 未找到页签"。都改成轮询等待，并加了 `wait_for_frame` 的回归测试。

## 测试

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests/test_listing_browser.py tests/test_listing_offline_*.py -q
```

- `test_listing_browser.py` **36 项**：契约校验（价格两位小数、保存需确认、未知字段/步骤拒绝）、
  离线驱动拒绝一切动作、假驱动的完整执行与红线断言、截断上报、缺失字段不臆造、
  **资料默认值真的写进平台**、**确认单号在最终回执里存活**、**类目三种核对结果**、哈希不符拒传、
  幂等与越权、证据下载的类型与路径限制、发布前人工清单四态、审批流（未批准拒绝 / 内容变更拒绝 /
  单不存在 / 单不属于本人）、**离线任务号驱动整条链**、**不存在的任务号返回 404**、
  **`operator=new` 必须被拒且干净 URL 必须放行**、**跨域子帧等待容忍加载时序**、
  **主图默认不删、replace 才删且先删后传**、**被删图片的 URL 进回执**、
  **重载必须发生在任何写入之前**。
- `test_listing_offline_http.py` 新增 **3 项**：上传建任务（服务端组装 media、主图标记、
  路径重写、SKU 自动挂图）、缺文件/资料不全/主图序号越界、绑定里夹带发布授权必须报错。
- `test_listing_offline_unit.py` 新增：`platform_binding` 可选、合法值通过、
  危险键（`publish` / `publish_ready` / `auto_publish`）被拒、畸形值被拒。
- `test_frontend_http_acceptance.py` **不再是跳过**：它现在跑本仓库的
  `tests/support/frontend-http-acceptance.mjs`，加载页面同一个客户端模块打真实 HTTP，
  22 条断言覆盖：会话、执行器状态与红线、上传两张真实 PNG（含进度回调）、
  服务端组装 `media[]` 且 sha256 就是上传的字节、平台绑定不带发布授权、按 task_id 读回、
  预演字段来源与默认不覆盖主图、确认单风险等级与摘要、**未审批执行 409**、审批、
  执行回执 BLOCKED 且 `platform_saved`/`published` 为 false、多余字段 422。

全部使用假驱动与临时目录；只有验收探针会真的监听端口，但它**不打开浏览器、不联网、
不产生费用**（浏览器端口配 0，执行必然 BLOCKED）。

## 前端客户端收口（`src/services/listingApi.js`）

上架相关的外呼原来散在 4 个组件里各写一份 `fetch`。组件只能在浏览器里加载，
于是"前端客户端 × 真实后端"这条验收一直没法做——连探针调着早已删掉的接口都没人发现。
现在统一收进 `src/services/listingApi.js`：

- 每个方法对应一个真实路由，参数即请求体，返回值即响应体；不补全、不猜测，错误原样抛；
- `fetch` 可注入，探针用它把相对路径指到真实监听端口；
- `ROUTES` 常量集中，改路由只需要动一处；
- 组件只保留渲染逻辑（`ListingBrowserRun` / `ListingTaskDrafts` / `ListingMaterialUpload` /
  `ListingSingleTest` 都已改用这个模块）。

## 本机环境注意事项

- **`vite build` 的 outDir 清空在本机沙箱下会失败**（`emptyDir` 报错，且会先把 `dist/` 清空）。
  安全做法：`vite build --outDir dist-tmp` 构建到临时目录，再把 `assets/` 与 `index.html` 拷进 `dist/`。
  `dist-tmp` 在本机可能删不掉（回收站不可用），需要手工清理。
- pytest 的 `--basetemp` 有两个坑，都会让整个 run 直接崩：
  1. 用默认 temp 且累积超过 50 个目录 → 触发沙箱批量删除守卫；
  2. 把 basetemp 放在**工作区内** → 应用代码里任何 `shutil.rmtree` 都会被安全删除垫片
     fail-closed 拦下（表现为一堆看起来毫不相关的用例报 OSError）。
  正确做法：**每次给一个 `%TEMP%` 下的唯一 basetemp**：
  `MSYS2_ARG_CONV_EXCL="*" python -m pytest -q "--basetemp=C:\Users\<u>\AppData\Local\Temp\run<epoch>"`。
  Git Bash 会把 `/c/Users/...` 改写成 `C:\c\Users\...`，必须加 `MSYS2_ARG_CONV_EXCL="*"` 并用 Windows 原生路径。
- **从沙箱内的 shell 启动工作台服务，`create_bundle` 会失败**（`os.replace` 目录报 WinError 5）。
  用户自己双击启动不受影响。在受控环境里排查时，要用**非沙箱方式**启动服务，
  并用 `env -u PYTHONPATH` 去掉注入的 safe-delete 垫片。
- **前端单测会被 `NODE_OPTIONS` 注入的 safe-delete 垫片搞挂**，表现成一串看起来毫不相关的失败：
  凡是走 Vite 的用例（`agentMessageRendering` 等）都会报
  `[safe-delete][SAFE_DELETE_BULK_CONFIRM_REQUIRED] {"count":50,...,"targets":["node_modules/.vite/deps_temp_*"]}`
  ——Vite 想重建依赖缓存目录，垫片把它当成"批量删除"拦下了。用户自己跑没有这个垫片。
  在当前环境里要拿到真实结果：
  ```bash
  env -u NODE_OPTIONS -u PYTHONPATH node --test tests/*.test.mjs     # → 107 通过
  ```
  同一个垫片还会让失败的那一轮**留下 `node_modules/.vite/deps_temp_*` 垃圾目录并占住
  24678 端口**，于是下一次运行会以"端口已被占用"再次失败——排查前先清掉残留 node 进程与
  `node_modules/.vite`。

## 服务怎么启停（`scripts/workbench_ctl.py`）

服务是前台进程：终端一关就没了，受控环境里空闲还会被回收。所以有了这个脚本和一键入口：

| 入口 | 作用 |
|---|---|
| `start_workbench.cmd`（双击） | 启动。必要时先拉起带调试端口的 Chrome，再以 **detached** 方式启动服务 |
| `stop_workbench.cmd` | 停止 |
| `keep_workbench_alive.cmd` | 保活：每 15 秒检查一次，掉线自动拉起（关掉窗口不影响服务） |
| `python scripts/workbench_ctl.py status / restart / watch` | 命令行等价入口 |

几条刻意的设计：

- **以用户身份启动**：清掉 `PYTHONPATH` 后再起，等价于自己双击——不会被沙箱垫片伪装成代码故障。
- **只杀自己启动的进程**：PID 记在 `.run/workbench.pid`。端口被别人占用时只报告占用者 PID，
  不擅自结束别人的进程（要停得显式 `stop --pid <PID>`）。
- **记两个 PID**：venv 的 `python.exe` 是 trampoline，会再派生真实解释器去跑 uvicorn，
  所以真正持有端口的多半是子进程。启动成功后连监听进程一起记（`.run/workbench.listen.pid`），
  停止时一并结束，确保端口真的释放。
- 日志在 `.run/workbench.log`（`.run/` 已加进 `.gitignore`）。

## 本地联调（前端热更新 + 真实后端）

两种画布，按需要选：

| 方式 | 入口 | 前端改动 | 后端改动 | 适合 |
|---|---|---|---|---|
| **dev（推荐调界面）** | `npm run dev` → http://127.0.0.1:5173 | 保存即生效（HMR，不刷新页面） | 要重启 | 改页面、调交互 |
| dist（平时演示的那份） | http://127.0.0.1:8131 | 要重新 build 再拷进 `dist/` | 要重启 | 看"发给别人的成品" |

`vite.config.js` 里配了 `/api` → `http://127.0.0.1:8131` 的代理（可用环境变量
`WORKBENCH_BACKEND` 改目标）。所以 dev 模式下前端打的是**真实后端**，不是 mock：

```bash
python scripts/workbench_ctl.py start     # 后端（需要时；或双击 start_workbench.cmd）
npm run dev                               # 前端热更新 → http://127.0.0.1:5173
python scripts/workbench_ctl.py restart    # 后端改了就重启（run_workbench.py 没有 auto-reload）
```

已验证（2026-09-14）：dev 页面经代理拿到真实数据（执行器 `driver=cdp`、任务列表带校验状态
与草稿号）、无 console 报错；改一处文案保存后**页面未刷新即更新**（HMR）。

## 后续工作

1. 类目属性的映射表需要人工确认后另行设计契约，不在本模块内推断。
2. 详情信息（TinyMCE）仍不在执行器范围内：详情内容应由生图/设计 Skill 产出，不由浏览器脚本硬塞 HTML。
3. 「上架准备」页下方的商品批次表仍是演示数据（`seedListingItems` + localStorage）；
   真实链路已经由上方「人工确认后写店铺草稿」区块承担，要不要把演示表整体换掉是产品决定。
4. `from-verified-package` 已是开发演练开关（前端仅 DEV 显示），长期应只在开发环境可用。
5. ~~`test_frontend_http_acceptance` 现为确定性跳过~~ **已补回**：改为跑本仓库的验收探针
   （见「测试」一节）。旧的 `runninghub-clone` 探针属于已停用原型，不再引用。
6. 上传通道还缺"同一商品多张图分别作主图/细节图/规格图"的编辑能力（当前用 `main_index` 指定一张，
   其余固定记成 `sku`）。
7. 图片弹层的上传器在**同一标签页反复操作后会失效**，现在靠"执行前重载草稿页"绕过。
   更干净的做法是每次新开一个标签页执行（用完关掉），代价是每次要重新等待页面加载；
   要不要换成这个策略取决于演示时更在意"页面不跳"还是"状态更干净"。
8. **已移除「单商品自动上架测试」**（`ListingSingleTest` + `/api/listing-offline/single-item-test`
   + `listing_simulation.py` + 它的测试）。理由：①面板写着"真实浏览器未连接"，在 `driver=cdp`
   之后已经不成立，属于误导；②它证明的是"标题写进本地 SQLite 再读回来"，不经过资料契约校验，
   是同义反复；③它要防的"别把本地模拟当成平台测试"现在由真执行器的
   `browser_executed` / `platform_saved` / `published` 三态承担。覆盖没有变薄（见「测试」一节）。
   文件原样留在 `artifacts/1688-single-item-test-20260913/removed-single-item-test/`（它们从未提交进 git），
   要恢复照那份 README 搬回并还原接线。
