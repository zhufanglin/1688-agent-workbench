# 方舟视觉技能加载与规划绑定：第 1 步实现报告

## 结果

- `product_asset_plan` 只按代码白名单加载两个项目内设计 profile：`main_images` 使用 `xinghe-ecommerce-creative-image-ark`，`detail_images` 使用 `xinghe-ecommerce-detail-ark`。
- 两者仅作为规划配置，不注册为独立图片 Skill。现有 `product_image_generate`、人工审批、单次供应商请求、图片版本和费用链保持不变。
- 内容从项目 `skills/ark` 相对模块位置读取，不依赖 cwd 或 `.codex/skills`。加载器只读取固定设计参考与 Markdown 小节，不执行脚本，并排除独立执行、默认数量、尺寸及失败重生章节。
- 模型输出先通过原 `product_asset_plan.Output` 校验，服务器随后覆盖来源字段，所以模型伪造来源或比例不会持久化。
- 新详情槽保留目标 `3:4` 并在当前图片执行边界明确阻止；没有新目标字段的旧任务继续原 `1024x1536`（2:3）逻辑。

## 最终元数据 shape

```json
{
  "main_images": [{
    "slot_key": "main-1",
    "visual_skill": {
      "name": "xinghe-ecommerce-creative-image-ark",
      "version": "ark-planning-v1",
      "content_sha256": "<64 hex>"
    },
    "target_aspect_ratio": "1:1"
  }],
  "detail_images": [{
    "slot_key": "detail-1",
    "visual_skill": {
      "name": "xinghe-ecommerce-detail-ark",
      "version": "ark-planning-v1",
      "content_sha256": "<64 hex>"
    },
    "target_aspect_ratio": "3:4"
  }],
  "sku_images": ["不附加上述两个 profile"],
  "visual_skills": [
    {"name": "xinghe-ecommerce-creative-image-ark", "version": "ark-planning-v1", "content_sha256": "<64 hex>"},
    {"name": "xinghe-ecommerce-detail-ark", "version": "ark-planning-v1", "content_sha256": "<64 hex>"}
  ]
}
```

`content_sha256` 针对实际送入规划请求、按固定顺序拼接的选定设计正文计算。

## TDD 证据

- RED：首次 `python -m pytest tests/test_ark_skill_loading.py -q` → `4 failed`，覆盖加载器缺失、正文未注入、资源失败和 3:4 未阻断。
- RED：显式槽位绕过测试 → `1 failed`，旧代码没有检查直接 `{slot_key,prompt,target_aspect_ratio}`。
- RED：设计章节筛选测试 → `1 failed`，证明未筛选正文含“产品图 + 数量要求”。
- RED：畸形比例测试 → `2 failed`，list/dict 触发 `TypeError: unhashable type`。
- GREEN：focused backend → `43 passed in 46.18s`。
- GREEN：全量 backend `python -m pytest -q` → `258 passed in 337.15s`。
- 实际较丰富 fixture 的模型输入为 `28029` bytes，距离既有 32 KiB 上限保留 `4739` bytes。

## 涉及文件

- `backend/app/services/ark_skill_loader.py`
- `backend/app/services/skill_registry.py`
- `backend/app/services/agent_image_handler.py`
- `backend/tests/test_ark_skill_loading.py`

## 缺陷与边界

- 本步不实现 3:4 方舟映射，所以新详情槽只能规划，不能付费执行。
- 本步不启用其余六个 Ark 副本、技能专属张数或批量工作流。
- 规划正文与商品输入、schema 仍受 ModelGateway 32 KiB 上限约束；更长资料沿用现有全局限制明确失败。
- 未调用收费模型、未生成图片、未修改密钥或生产数据库、未提交代码。
