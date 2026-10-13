# 星河视觉 Skill · 火山方舟项目副本

这 8 个副本来自本机已安装的星河 Skill，名称统一加 `-ark` 后缀，原版未修改。
保留视觉策略、商品保真、版式、风格、品类与合规参考；替换的是供应商调用和交付规范。

## 当前范围

**8 套技能包已适配；创意主图和国内详情图的设计配置已接入现有素材规划器，离线回归通过。**
本目录不是一个新的生图服务，也没有独立直连方舟的批量脚本。
当前可读取技能整理商品视觉方案；真正生图必须通过已有项目任务和人工审批。
后端仅通过白名单加载上述两套的设计内容，分别用于主图、详情图槽位；不是注册 8 个可直接执行的工具。其余六套尚未启用。完整尺寸、专属套图与真实付费验收仍在后续阶段。

| 副本 | 用途 | 原版设计默认值 | 当前限制 |
|---|---|---|---|
| xinghe-ecommerce-creative-image-ark | 创意主图、广告图 | 1 张方图 | 接入现有 6 主图规划；专属张数待适配 |
| xinghe-ecommerce-detail-ark | 国内详情页 | 8 张 3:4 | 接入 8 详情图规划；3:4 生成暂不开放 |
| xinghe-crossborder-detail-3-ark | 跨境详情页 | 8 个 16:9 模块，可按方案调整 | 16:9/平台尺寸待接入 |
| xinghe-amazon-visual-suite-ark | Amazon 主副图与 A+ | 21 张，含桌面及移动 A+ | 套图槽位及 A+ 尺寸待接入 |
| xinghe-model-image-generation-ark | 真人模特图 | 先 1 张基准图，再 7 张 | 两阶段依赖工作流待接入 |
| xinghe-reference-image-remix-3-ark | 参考图二创 | 1 张，跟随参考比例 | 需商品图和参考图；特殊比例待接入 |
| xinghe-scene-image-generator-ark | 场景图 | 8 张方图 | 专属路由待接入 |
| xinghe-wanneng-shengtu-3-0-ark | 通用生图与商品图编辑 | 1 张方图 | 专属路由待接入 |

默认数量不是付费授权。用户只批准第一张时，不能自动执行整套。
上述 8 个均为静态图片技能，不包含图生视频。

## 唯一生图配置

沿用 `backend/app/config.py` 的 `Settings` 和后端运行环境：

- `ARK_BASE_URL`：当前核对为 `https://ark.cn-beijing.volces.com/api/v3`。
- `IMAGE_MODEL`：当前核对为 `doubao-seedream-5-0-260128`（Seedream 5.0）。
- `ARK_API_KEY`：只在现有后端配置，不复制到技能目录或前端。

不另建密钥或模型设置。模型以后调整时，仍读取项目配置。
文生图和图生图都走项目 `ImageService` 的方舟 `images.generate`；参考图由后端转换后放入 `extra_body.image`。
每个技能内的 `references/ark-project-entry.md` 是完整交接规范，并标明内部 payload 与对话 HTTP body 的区别。

## 保护规则

- 付费生图进入 `AgentOrchestrator -> 人工审批 -> AgentImageHandler -> ImageService`。
- 旧的 `POST /api/images/generate` 已关闭，不能用于绕开审批。
- 不切换 GPT 或其他供应商，不运行旧安装器 helper，不自动重试、批量并发或自动采用结果。
- 超时、结果不明或可能扣费时，核对真实调用记录后再处理；不因本地没文件就重新发请求。
- 结果继续交给项目 FileStore、聊天图片、素材版本和资料库来源链管理。
- 当前只支持 1:1 / 3:2 / 2:3 的请求映射，不静默把 3:4 或 16:9 改成另一比例。

跨境详情的两个旧 Python 生图脚本、参考二创的旧 Node 包装脚本在副本中替换为拒绝执行提示，退出码为 78，不读取密钥、不联网。
Amazon 的尺寸处理与联系表工具保留；它们不负责生图，也不能假冒后端已完成尺寸/文件登记。

## 验证与溯源

- `manifest.json` 记录源技能、适配版本、配置字段及 92 个原文件的 SHA-256；不包含真实密钥。
- 清单的 `backend_registered: false` 表示没有新增独立可调用工具；`planning_profile` 表示作为现有 `product_asset_plan` 的分组设计配置接入，二者不是同一状态。
- `agents/openai.yaml` 是保留的 Codex 技能展示元数据，文件名不表示使用 OpenAI 模型。
- 每个副本均使用 skill-creator 的 `quick_validate.py` 校验。
- 项目根目录执行 `node --test tests/ark-skill-entrypoints.test.mjs`，验证旧脚本不能绕开入口。
- 技能包适配与加载器验证均不调用收费文字/图像 API，不生成测试图片，不改项目密钥。后续用户真实提交素材规划仍可能产生文字模型费用。
- 规划槽位记录 `visual_skill.name/version/content_sha256` 和目标比例；后端运行适配版本为 `ark-planning-v1`，与技能包副本版本 `1.0.0` 分开。历史无技能元数据的任务不自动补写。
- 部署时必须保留项目根目录的 `skills/ark` 资源；加载路径不依赖启动工作目录。丢失必要资源时明确失败，不回退通用提示词。

## 下一步接入顺序

1. 已完成：后端按白名单加载创意主图、国内详情图的规划设计内容，将来源版本与任务绑定（并非完整生图技能验收）。
2. 补齐目标尺寸、输入图片角色、专属任务字段和不同套图数量的结构化映射。
3. 复用现有逐张审批、计费、版本和文件来源机制，再接模特两阶段、场景、二创及跨境套图。
4. 使用少量人工批准的真实任务做端到端验收，再开放批量生产。
