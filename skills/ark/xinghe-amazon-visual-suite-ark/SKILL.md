---
name: xinghe-amazon-visual-suite-ark
description: Use when the 1688 workbench needs Amazon 主图、副图、桌面与移动 A+ 整套视觉方案 from product photos and listing facts, including the default 21-image suite.
---

# 星河亚马逊主副图A+4.0 · 火山方舟适配版

## 项目生图入口（必读）

先完整阅读 [references/ark-project-entry.md](references/ark-project-entry.md)。本副本保留原版视觉设计方法；所有生成、重做、批量、尺寸及文件交付动作受该项目入口约束。
“直接生图”均指准备完成后进入项目人工审批，并非跳过审批。模型跟随项目 IMAGE_MODEL，未接入的尺寸/工作流只交付方案，不得改用其他供应商。

Create a complete Amazon visual image suite in one run: product analysis, selling-point strategy, layout planning, prompts, generation, deterministic size export, QA, and delivery.

Default output count is fixed unless the user explicitly asks otherwise:

- 1 main image, square 1:1.
- 6 secondary images, square 1000x1000.
- 7 desktop A+ modules, final 1464x600.
- 7 mobile A+ modules, final 1600x1200.

Hard count rule: the default deliverable is exactly 21 final images. Do not reinterpret this skill as a 6-image Amazon A+ generator. Do not downgrade, merge, skip, or collapse the output into 6 A+ modules, a collage, or a partial A+ set unless the user explicitly requests a smaller output count in the current task.

## Required Workflow

1. Require at least one real product white-background image before producing the main image. Do not invent a main product image.
2. Read `references/workflow.md` before planning.
3. Read `references/image-specs.md` before writing prompts or resizing outputs.
4. Read `references/page-task-table.md` before creating the 21-image task table.
5. Read `references/quality-rules.md` before generation and again before delivery QA.
6. Read `references/generation-backend.md` before choosing the generation route.
7. Build a complete `Product Master Description` and reuse it in every generated visual prompt.
8. Generate every final visual as a separate image. Do not use a collage as a substitute for an individual final image.
9. 生图前读取 [references/ark-project-entry.md](references/ark-project-entry.md)，由项目人工批准后使用方舟生图；失败停止，不自动重试或切换服务商。
10. Use project-owned reference_file_ids and label each image role in the prompt; follow references/ark-project-entry.md.
11. Bind each image to a project task slot and its approval; do not start background jobs or automatic retries.
12. Use `scripts/visual_size_helper.py` only for deterministic resize, crop, padding, format conversion, and dimension checks.
13. Use `scripts/make_contact_sheet.py` only to create a review overview from finished images.
14. Treat fewer than 21 final images as incomplete execution unless the user explicitly requested fewer images. Report incomplete execution and list the missing groups; generate them only through further project-approved steps.

## Inputs

Collect these if available, but do not block except for the real white-background product image needed for the main image:

- Product name, category, platform, marketplace site, and target buyer.
- White-background product images and optional side/detail/packaging/lifestyle images.
- Listing title, bullet points, description, A+ copy, product facts, parameters, certificates, and forbidden claims.
- Brand assets, colors, reference visuals, competitor pages, and style preferences.

If platform or marketplace is missing, default to Amazon US and English image copy.

## Planning Contract

Before generation, output a concise plan containing:

- Product Image Analysis.
- Information Confidence: `confirmed`, `reasonable inference`, or `needs confirmation`.
- Buyer Demand Map.
- Demand-to-Selling-Point Match.
- Product Master Description.
- Campaign Style Lock and Product Consistency Lock.
- Complete 21-image task table with image id, asset type, final size, buyer question, selling point, visual proof, headline, subcopy, layout, required source material, and risk note.

Use conservative copy for unproven points. Do not put `needs confirmation` claims on images.

## Generation Contract

Generate in this order:

1. Main image.
2. Six secondary images.
3. Seven desktop A+ modules.
4. Seven mobile A+ modules.

Completion requires all four groups. If any group is missing, report it and await the corresponding approved project steps. A run that only creates A+ images, only creates 6 modules, or only creates a contact sheet is not complete.

Desktop and mobile A+ modules may share the same selling logic, but must be independently composed for their final aspect ratios. Do not stretch, squeeze, or crop desktop modules into mobile modules as the final design.

## Delivery Contract

Deliver:

- Generation method: project Ark image service; report the actual model and stored file records.
- Save directory.
- Numbered file list grouped by main, secondary, desktop A+, and mobile A+.
- Contact sheet path when created.
- QA notes covering product consistency, physical logic, text legibility, language, unsupported claims, dimensions, and repeated template risk.
- Missing evidence list for claims, parameters, certifications, compatibility, performance, or compliance language.

Include an explicit final count line in delivery: `Final kept image count: 21/21`. If the count is lower, state `Incomplete` and list the missing IDs.
