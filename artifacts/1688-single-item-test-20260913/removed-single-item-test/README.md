# 已移除：单商品自动上架测试（本地模拟）

这三个文件在 2026-09-14 被移出代码树，**原因**：

1. 面板上的状态行写着"当前阶段：本地模拟 · 真实浏览器未连接"——在浏览器执行器接通之后
   （`driver=cdp`、真机可写草稿）这句话已经不成立，留在页面上属于误导。
2. 它证明的事情是"把标题写进本地 SQLite 再读回来"，是个同义反复：
   既不经过 `validate_product` 的资料契约，也不碰平台，`SIMULATION_PASSED` 说明不了流水线可用。
3. 它当初要防的风险——"别把本地模拟当成平台测试"——现在由真执行器的回执承担：
   每次运行都区分 `browser_executed` / `platform_saved` / `published`（恒 false），
   另有审批单、类目属性红线和发布前人工清单。

**删掉之后覆盖没有变薄**：

- 资料契约 → `backend/tests/test_listing_offline_*.py`（单测 + HTTP）
- 端到端但不碰浏览器 → `backend/tests/test_frontend_http_acceptance.py`
  + `tests/support/frontend-http-acceptance.mjs`（22 条断言，真监听端口，浏览器端口配 0）
- 真机写草稿 → `scripts/demo_task_driven_draft.py` / `demo_upload_and_list.py`

**为什么放在这里而不是直接删**：这三个文件从未提交进 git（`git ls-files` 查不到），
删掉就无法从版本历史找回，所以原样保留一份。要恢复就把它们搬回原位：

| 文件 | 原位置 |
|---|---|
| `ListingSingleTest.jsx` | `src/components/` |
| `listing_simulation.py` | `backend/app/services/` |
| `test_listing_simulation.py` | `backend/tests/` |

同时要恢复的接线（都已同步删除）：
`backend/app/api/listing_offline.py` 里 `GET/POST /single-item-test` 两个路由与 import；
`src/services/listingApi.js` 里的 `ROUTES.singleItemTest` 与 `singleItemTest()` 方法；
`src/pages/ListingPreparation.jsx` 里的 import 与渲染。
