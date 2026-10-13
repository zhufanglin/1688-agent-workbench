---
name: xinghe-ecommerce-creative-image-ark
description: Use when the 1688 workbench needs 电商创意图、商品主图、高点击主图或信息流广告图 from product photos, selling points and optional competitor references.
---

# 星河创意图4.0 · 火山方舟适配版

## 项目生图入口（必读）

先完整阅读 [references/ark-project-entry.md](references/ark-project-entry.md)。本副本保留原版视觉设计方法；所有生成、重做、批量、尺寸及文件交付动作受该项目入口约束。
“直接生图”均指准备完成后进入项目人工审批，并非跳过审批。模型跟随项目 IMAGE_MODEL，未接入的尺寸/工作流只交付方案，不得改用其他供应商。

把产品图、卖点文案和竞品参考图转成点击率优先的电商创意图。这里的“车图”指广告创意图，不是汽车图。

## Non-Negotiables

- 点击率优先：所有标题、构图、场景、光影、标签和对比都服务于停留与点击。
- 生图前读取 [references/ark-project-entry.md](references/ark-project-entry.md)，由项目人工批准后使用方舟生图；失败停止，不自动重试或切换服务商。
- 默认数量：用户未指定数量时生成 `1` 张；指定数量时严格按数量生成；每张图绑定独立任务槽位，逐张按项目批准范围执行。
- 默认比例：`1:1` 方图，除非用户指定平台比例或尺寸。
- 产品保真：保持产品外观、颜色、包装、logo、结构、材质、SKU 和关键细节，不为了创意改坏产品。
- 合规优先：不虚构销量、评价、认证、检测、授权、功效、医疗/保健效果或绝对化承诺。

## Required Workflow

1. 判断输入类型：
   - 产品图 only：读 `references/input-routing.md` 和 `references/title-formulas.md`。
   - 产品图 + 卖点/营销文案：读 `references/input-routing.md` 和 `references/generation-output.md`。
   - 产品图 + 竞品参考图：读 `references/competitor-analysis.md`。
   - 指定平台：读 `references/platform-strategies.md`。
   - 食品、保健、美妆功效、母婴、儿童、医疗等高风险品类：读 `references/compliance-qc.md`。
2. 先在内部完成点击率判断：卖什么、解决什么痛点、用户为什么点。
3. 生成前只给用户一句简短方向说明，不要长篇策略汇报。
4. 生图前读取 [references/ark-project-entry.md](references/ark-project-entry.md)，由项目人工批准后使用方舟生图；失败停止，不自动重试或切换服务商。
5. 出图后按 `references/compliance-qc.md` 做快速复核；如明显失败，说明问题并给出重生成方向。

## Default Creative Structure

- 主标题：1 个，6-14 个中文字优先，问题感/利益感/冲突感强。
- 辅助文案：最多 1 行，不抢主标题。
- 卖点标签：最多 3 个，每个 2-6 个字。
- 产品占比：通常 45%-70%，缩略图下仍清楚。
- 画面层级：第一眼产品 + 标题，第二眼痛点/结果，第三眼标签/细节。

## Direct Generation Rules

- 用户说“做图、生成、出图、车图、主图、创意图、广告图”时，默认是要图片，不要只输出提示词。
- 如果只有产品图，基于可见事实和品类常见购买阻力生成问题吸引点击型创意图。
- 如果用户给了文案/卖点，优先使用用户内容，再压缩成更适合点击的短标题与标签。
- 如果用户给了竞品参考，保留点击逻辑与层级，不能照搬竞品文案、商标、版式细节或图形资产。
- 如果产品图缺失，先简短提醒用户上传产品图；不要凭空生成具体产品广告。

## Output Shape

生成前简短说明：

```text
按【<输入类型>】处理：主打 <点击钩子>，默认生成 <数量> 张 <比例> 创意图。
```

- 生图前读取 [references/ark-project-entry.md](references/ark-project-entry.md)，由项目人工批准后使用方舟生图；失败停止，不自动重试或切换服务商。

## Reference Map

- `references/input-routing.md`：输入分类、产品 only、文案优先规则。
- `references/platform-strategies.md`：淘宝/拼多多/抖音/小红书/亚马逊等平台适配。
- `references/title-formulas.md`：高点击标题公式和标签写法。
- `references/competitor-analysis.md`：竞品参考图拆解与保留/避开规则。
- `references/compliance-qc.md`：合规边界、失败重生成规则、验收测试。
- `references/generation-output.md`：生图 prompt 结构与多图变化方式。

