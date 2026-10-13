# 完整长图与文字质检

## 当前默认：模型完整生成（2026-09-10）

目录中六款 `xinghe-detail-native` 长图现在使用 `native-campaign-v1`：模型一次生成完整画面和中文文案，不再发送固定文字框、强制无字或后期预留文案指令，不进行本地覆盖排字。保留各模板独立的提示词规则和真实星河详情 Skill 设计来源。旧任务和其他工作流仍按原逻辑执行；下方自适应排字记录属于旧流程。

后端 `native_campaign.inspect_copy` 只读检查指定文案是否被 OCR 识别，返回检查范围，不证明位置正确或包装准确。缺失返回 `needs_review`，识别不可用返回 `unavailable`，不自动付费重试。入口在 `template_catalog.compose_prompt` 与 `api/templates.py`，图片保存后的检查在 `image_service.py`。

黑乌龙真实单张测试 `8d9ad384-f1e6-5fd0-941e-68201ca87691`：1440×3120，接口70.678秒、端到端76.25秒，一次生图，实际费用未返回。主要文案可读，但有文案缩写、液位不一致和包装小字失真；整体仍未验收通过。详见 `verification/detail-pages/beverage-catalog-v2-review.md`。

## 自适应排版更新

## 视觉规划实验（2026-09-10）

新增 visual_director：生成前使用商品图形成结构约束和美术规划，生成后对照原商品给出一致性判断、保护框及文字框；审核一致且坐标校验通过才进入 planned 排字。每个阶段有独立持久化回执，网络结果不明不重放。图片接口保留商品审核状态，不能用局部OCR重审绕过失败的商品审核。

默认关闭 DETAIL_VISUAL_DIRECTOR_ENABLED；仅开启后创建的新原生长图任务增加最多2次视觉调用，确认界面明确显示。可用 DETAIL_VISUAL_MODEL 选择已配置且预算已核验的视觉模型。普通文字对话网关不受影响。新视觉回执保存在 storage/visual-director.sqlite3，成功生图同时将回执保存在 ImageCall.usage_json.visual_quality；视觉token目前未汇总到旧用量页，费用仍应核对账单。

真实雨伞 v3 试验发现 mini 视觉模型对原图按钮的误读，尚不能可靠验收，故没有为日常用户开启，也没有输出排字成品。详见 verification/detail-pages/umbrella-review-v3.md。这不是已完成的保真解决方案。

## 现行排字

新原生长图默认使用 `layout_mode=adaptive, layout_style=editorial`。生成策略要求场景首屏、不同尺度的特写和自然过渡，取消固定30%侧栏与强制分隔线。排字搜索画面内部低纹理区域，按背景选择深浅字色并强化标题层级；标题可通过 DETAIL_TITLE_FONT_PATH 配置字体。没有足够空间时保留原图并返回 needs_review。此模式只添加字形，不修复背景。editorial 尚未使用语义分割或人脸排除，不能保证商品不被遮挡；classic 模式保留原有分隔线、侧边留白和人脸范围检查。旧图局部纠错仍保留 fixed 模式。

2026-09-10 雨伞 v2 单张实测：Seedream 返回1440×3120原图，调用1次，端到端68.44秒；实际结算费用接口未返回。场景与特写增强，但首屏按键位置与原商品不一致，自动排字找不到足够安全区域，未输出排字成品。此次验收不通过，不能计为成功模板；详见 verification/detail-pages/umbrella-review-v2.md。

女装样图实测：识别出4块候选留白、3张人脸，8/8文案通过OCR，布局检查通过，文字区域之外像素与模型原图完全一致。文件为 `verification/detail-pages/fashion-adaptive-v2.png`；报告为 `fashion-adaptive-review-v2.json`。本轮0次生图调用。

限制：这是保守的图像结构与人脸启发式检查，不是完整的人物/服装语义分割；复杂背景、无分隔线或贴近边缘的商品可能导致拒绝排字，也可能需要人工检查。局部视觉验证通过不代表所有商品和版式都已验证。OpenCV固定为4.11.0.86，避免5.x缺少CascadeClassifier；人脸模型从包内XML以内存方式读取，兼容Windows中文路径。

聊天输入“做一个京东电商商品详情长图”，附商品照片，并尽量提供“商品名称：… / 卖点：… / 参数：…”。系统准备一张1440×3120长图，冻结文案，显示一次费用确认。普通请求不再默认生成四张方图。已有分屏任务保持可用；明确包含“分屏”的请求使用旧流程。

生成由现有 Seedream 接口完成。新原生长图要求模型预留文案区域，随后本地 RapidOCR 独立识别、与冻结文案精确比对；错误区域使用中文字体自动排字，重新识别一次。此版本采用已获用户同意的程序排字兜底，没有实现或声称支持 Seedream 遮罩编辑。每次任务最多一次生图，不自动重复收费。

原图保存在 ImageCall.output_file_id，校正版单独保存；usage_json.text_quality 保存原图编号、文案版本指纹、每区前后识别、修复状态与校正版地址。相同原图与文案重复提交返回已有结果。OCR缺失、识别置信度不足、修复失败都不能通过检查。局部检查失败不应使已持久化的生图结果被重放。

状态 marketing_verified 仅表示指定营销文案区域被OCR读作指定内容，不能证明所有笔画、画面布局或商品真实性。packaging_status 固定为 unverified：瓶身微小标签不进行自动涂改，必须单独核对。needs_review 图片保留预览和下载，但界面明确标注未通过。

## 启动

在 backend 目录执行 `.venv/Scripts/python.exe -m pip install -e ".[test]"`，然后从项目根目录运行 `start-agent-pilot.bat`。依赖包括 rapidocr-onnxruntime==1.4.4；使用本机中文字体，可用 DETAIL_FONT_PATH 指定部署字体。密钥仅保存在后端环境配置，不发送到前端。已在本机重启8131服务。

## 接口

- POST /api/template-jobs：template_id=native-detail-v1 自动冻结文案与区域；也支持显式 text_contract（regions: id/text/box/color/force_render），box为0到1归一化坐标，必须互不重叠。无合适区域的图片不能盲目套用样图坐标。
- POST /api/images/{image_call_id}/text-review：对本人已有图片进行本地校验与一轮排字修复，不调用收费模型。
- GET /api/images/{image_call_id}/text-review：读取结果；未检测返回 not_checked。
- 图片与模板任务接口均返回 text_quality，Agent卡片和模板结果展示核对状态、报告及校正版下载。

## 本次实测与限制

对 direct-long-v3.jpg 使用锁定的28个营销文案区域，结果见 verification/detail-pages/automatic-text-review-v1.json 和 automatic-text-v1.png。标题“黑乌龙”、“细看瓶身图案”、“工作间隙”完成自动排字并通过重新识别。25/28区域通过，参数区3项识别不确定，整体状态仍为 needs_review。瓶身标签原有错误未修复。修复未调用收费模型。

样图区域由独立整页OCR边界辅助确定，属于已知版式验证，不能当成任意图片自动定位已经完成。新生成使用事先预留的区域；模型如果违反区域约束仍需人工检查背景/商品遮挡。中文字体兜底会改变原先书法风格。新聊天单张流程完成集成测试（模拟生图、真实任务审批与状态），本轮未为新布局追加收费生成，最终视觉效果尚待实测。

依赖与许可：RapidOCR工程及其上游PaddleOCR模型采用Apache-2.0，参见 https://github.com/RapidAI/RapidOCR 。不把Windows字体文件打包进项目。
