# 详情长图 Implementation Plan

> Execute inline in the existing user-authorized project. Preserve unrelated working changes.

**Goal:** 五屏详情页：编辑文案、首屏确认、逐屏付费生成、预览、保存和下载长图。
**Architecture:** Task JSON holds a versioned document; each visual uses the existing template job approval/execution boundary. Pillow renders editable text and stitches server-owned images into a saved PNG. No new provider or automatic paid retry.
**Tech Stack:** React, FastAPI, SQLite, Pillow; existing Seedream adapter.
**Spec:** User-approved five-screen reference in this conversation. Skill direct-generation-only defaults are overridden by the user's explicitly accepted text-layout/stitching implementation.

- [x] Add API tests for draft persistence, owner access, hero approval gate, single-call idempotency, version conflicts and incomplete export.
- [x] Add detail planning/rendering service and document API; reuse template-job preparation without exposing arbitrary prompts.
- [x] Add a five-screen editor and preview with explicit per-screen paid confirmation, saved history, status recovery and export.
- [x] Run focused backend tests, production build and browser checks; review execution boundaries and document actual verification limits.

Files: backend/app/api/detail_pages.py; backend/app/services/detail_pages.py; backend/app/api/templates.py; backend/app/main.py; src/pages/DetailPages.jsx; src/pages/detail-pages.css; src/services/detailApi.js; src/App.jsx; src/components/Shell.jsx; backend/tests/test_detail_pages.py.

