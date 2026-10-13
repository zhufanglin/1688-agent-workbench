---
name: xinghe-wanneng-shengtu-3-0-ark
description: Use when the 1688 workbench needs 商品主图、白底图、换背景、换颜色或通用电商产品图 edits from product photos and no more specific visual skill applies.
---

# 星河万能生图4.0 · 火山方舟适配版

## 项目生图入口（必读）

先完整阅读 [references/ark-project-entry.md](references/ark-project-entry.md)。本副本保留原版视觉设计方法；所有生成、重做、批量、尺寸及文件交付动作受该项目入口约束。
“直接生图”均指准备完成后进入项目人工审批，并非跳过审批。模型跟随项目 IMAGE_MODEL，未接入的尺寸/工作流只交付方案，不得改用其他供应商。

## Core Mandate

When the user asks for images, prepare a complete production prompt and enter the project approval flow. Do not repeat “是否需要方案”; never equate the generation request with approval. Prompt-only requests do not enter paid generation.

Treat uploaded product photos as the only visual truth. Product fidelity outranks beauty, drama, marketing, and creative styling.

## Default Behavior

When the user gives product photo(s) without detailed requirements:

1. Generate **one** `1:1` Taobao/Tmall ecommerce main image.
2. Use a clean premium commercial scene.
3. Keep the product centered, dominant, and visually consistent with the reference.
4. Add no extra promotional text, price, watermark, UI, fake certification, or fake badge.
5. After generation, briefly report task type, aspect ratio, fidelity focus, style, and caveat.

## Minimal Workflow

1. Identify the user task and product category from the images/request.
2. If task is unclear, choose default `scene_main`.
3. Build the image prompt with:
   - Product Consistency Lock.
   - Task-specific edit scope.
   - Platform/category default.
   - Quality Lock.
   - Negative constraints.
4. Submit one image per approved project step; do not auto-execute the whole set.
5. If output may be too creative or fidelity is weak, offer a conservative retry direction; do not blame the user.

## Progressive Loading

Read only the reference file needed for the current task:

- Multi-image inputs or competitor/reference ambiguity: `references/input-roles.md`.
- Platform-specific defaults: `references/platform-defaults.md`.
- Task recipes for scene, white background, model, try-on, background, color: `references/task-recipes.md`.
- Food, health, beauty, mother/baby, claims, certifications: `references/compliance.md`.
- Output inspection, failure diagnosis, and retry strategy: `references/qa-retry.md`.

## Product Consistency Lock

Include this in every generation prompt:

```text
Use all uploaded product reference images as strict visual source of truth. Keep the product visually consistent with the reference as much as the model allows: same silhouette, structure, dimensions, color, material, texture, finish, packaging, logo, printed text, pattern, accessories, edge shape, and scale relationship. Do not invent new logos, labels, certifications, claims, accessories, buttons, decorations, stitches, straps, caps, handles, seams, textures, or package copy. If a detail is unclear, preserve the visible design instead of hallucinating a new one. Prioritize product fidelity over beauty, drama, or creative styling.
```

## Quality Lock

Use quality language without promising physical output resolution:

```text
Premium commercial product photography, 8K high-definition look, crisp focus, fine texture detail, realistic shadows, accurate perspective, clean edges, no blur, no watermark, no compression artifacts, no distorted product geometry.
```

## Direct Generation Rule

- If the user asks “做图 / 生成 / 换 / 改 / 出主图 / 白底图 / 场景图 / 模特图”, prepare the image request for project approval.
- If the user provides only a product image, propose one default main image and await project approval.
- Ask a question only when a missing value blocks the task, e.g. change_color without target color, or platform/legal constraint that cannot be safely inferred.
- For prompts-only requests, do not call image generation; provide structured prompts.

## Final Response

After generation, keep the response short:

- Task type.
- Aspect ratio.
- Fidelity focus.
- Style.
- Any compliance/fidelity caveat.
