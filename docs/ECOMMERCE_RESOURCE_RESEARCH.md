# 电商设计资源调研与模板扩展候选

检索日期：2026-09-10。状态：资料调研；未安装新技能、未执行第三方脚本、未调用收费生图、未向正式目录写入未验证模板。以下能力描述来自项目文档，不代表本项目实测结果，也不代表模型经过训练。

## 第一批来源

| 来源 | 值得学习的内容 | 接入判断 |
|---|---|---|
| [motiful/product-shots](https://github.com/motiful/product-shots) | 统一入口将平台、行业、品牌资料传给主图、A+、多角度、广告等专用技能 | 优先研究路由与行业设计规则；MIT；不能直接沿用其默认模型或多张调用 |
| [dLazy ecommerce-skills](https://github.com/dlazy-ai/ecommerce-skills) | 文档列出26项任务能力，含试穿、配饰、详情及生产辅助流程 | MIT；延续原范围，优先评估批量预算、失败恢复、质检；视频不接入，其他模块仅为候选 |
| [Open Design ecommerce workflow](https://github.com/nexu-io/open-design/tree/main/skills/ecommerce-image-workflow) | 从真实商品图出发，区分主图、特征强调、生活场景 | 继续复用已有固定版本设计资源；最新文本不是自动升级授权 |
| [ecommerce-detail-page-generator](https://github.com/Gayaya999/ecommerce-detail-page-generator) | 商品事实分层、品类策略、平台配置、详情文档结构 | MIT；其分模块生成与程序合成不等同于用户要求的一张整页直接生成，只评估适用的策划部分 |
| [tytsxai/ecommerce-product-image-workflow](https://github.com/tytsxai/ecommerce-product-image-workflow) | 模板、提示词、QA文档与本地工作台 | 搜索结果显示MIT、alpha阶段；本次仓库直读失败，尚未逐文件审查，不列为可直接安装 |
| [美图设计室详情功能](https://www.designkit.cn/help/149) / [版式模板](https://www.designkit.cn/topic/detail-page) | 按品类选择模块，服装强调上身与尺码，家居强调场景与细节 | 商业产品参考；本轮没有确认可嵌入本项目的API与模板再分发授权 |
| [稿定详情页模板](https://m.gaoding.com/features/product-specification-page) | 国内电商信息层级和可编辑模板体验 | 商业设计参考，不作为可复制进项目的开源模板 |
| [千图AI](https://ai.58pic.com/) | 商品广告和详情页案例、行业视觉方向 | 商业案例参考；不复制未获许可的成品或批量抓取模板 |

## 本次阅读后的设计结论

1. 模板不应只包含类别名称和一段prompt。应分别记录用途、商品品类、平台、构图、光线、文字层级、素材条件、Skill来源、版本和真实样图。
2. 路由先选任务能力，再选行业与风格；不能将安装的Skill数量当成模板数量，也不能用一个详情Skill冒充模特试穿功能。
3. 多模板应在买家关注点和画面组织上不同，例如服装版型、五金部件、饮品原料，不能仅换颜色。
4. 整页叙事可以由不同信息模块组成，但用户仍只需提交一次要求，输出一张完整长图；研究模块不表示回退到让用户逐张拼图。
5. 仓库模型名称、默认多图数量、自动重试规则不能直接套入现有Seedream接口。所有候选仍要经过适配与单张验证。
6. 先扩充候选设计池，再逐个实测进入正式可用库；首页不能用商业站点案例图冒充本系统结果。

## 24个首批候选方向（策划清单，尚未接入）

| 任务组 | 候选方向 |
|---|---|
| 商品主图 | 白底结构展示、深色材质棚拍、微距细节强调、多SKU系列陈列 |
| 国内详情长图 | 饮品原料叙事、女装杂志穿搭、美妆质地展示、家电使用说明、食品礼盒开箱、家居空间搭配 |
| 模特与穿戴 | 女装通勤上身、运动服动态展示、鞋履穿搭、包袋佩戴比例 |
| 场景 | 厨房日常、户外露营、雨天通勤、浴室洗护 |
| 营销创意 | 节日礼赠、几何色块广告、自然材质广告、品牌故事海报 |
| 跨境 | Amazon主副图、A+功能模块 |

这些是设计候选，不是24项新功能已完成。试穿需要服装实物信息；展开结构、背面、多SKU和尺寸等必须有对应素材或确认信息，不能靠模板编造。

## 建议实施优先级

- 先补齐现有星河技能的真实用途入口与参考图角色，再吸收 product-shots 的分流思路。
- 国内完整长图优先饮品、女装、家居、美妆、食品、家电；先让每类有一款真实合格样图，再扩展风格。
- dLazy 的生产辅助与跨境模块随后评估，保留单次调用预算和失败不自动重放机制。
- 每个入库模板须保存：来源及许可、输入示例、实际提示词、模型版本、真实输出、耗时、可得费用、人工审核与失败案例。

许可来源：[product-shots LICENSE](https://github.com/motiful/product-shots/blob/main/LICENSE)、[dLazy LICENSE](https://github.com/dlazy-ai/ecommerce-skills/blob/main/LICENSE)、[detail-page-generator LICENSE](https://github.com/Gayaya999/ecommerce-detail-page-generator/blob/main/LICENSE)。本次是初筛，不是完整代码或法律审计。
