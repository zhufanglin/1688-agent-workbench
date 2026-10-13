# 上架资料本地准备

本模块已实现商品 JSON 校验、逐项资料计划、SQLite 快照/状态/事件和 HTML 离线预览。
没有连接店铺、没有真实网页定位或填写、没有接入上架准备 UI，也不会调用模型。
`OFFLINE_READY` 只表示本地资料预览已生成，不代表表单已填写或商品可发布。

## 使用

在项目 backend 目录执行：

```powershell
.\.venv\Scripts\python.exe -m app.services.listing_offline ..\examples\listing-offline\product.json --output ..\artifacts\listing-offline
```

样例故意未放入商品图片，因此首次执行应返回 BLOCKED（退出码 2），报告 main.png 缺失。
在自己的资料目录复制样例，填写已知资料，放入 PNG/JPEG/WebP 图片，并填写 SHA256。
可用 `Get-FileHash -Algorithm SHA256 -LiteralPath '图片绝对路径'` 计算；记录小写摘要。
每次图片修改后重新审核并更新摘要。路径必须在资料目录内部。
test_data 必须明确：样例为 true，真实资料也必须人工核验，设置 false 不构成核验。

成功退出码 0。输出目录包含 tasks.sqlite3，以及按商品快照哈希分组的 validation.json、plan.json、preview.html。
预览列出图片清单和摘要，不内嵌图片；没有网页自动填写功能。
相同资料复用相同任务，但每次运行仍检查磁盘图片；发现篡改时当前检查结果为 BLOCKED，历史就绪事件不改写。
资料发生变更后产生新任务。取消和暂停通过 TaskStore.transition 显式调用，暂无 UI/CLI 按钮。
PAUSED 可以恢复到 PREPARED，CANCELLED 不可恢复；BLOCKED 需修正资料后生成新快照。
本版本仅接受 SKU 单价两位小数字符串，不支持阶梯价、平台动态类目规则及自动映射。

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_listing_offline_unit.py -v
```

测试使用临时生成的白色小图做格式夹具，不作为商品图。无外网调用。

## 方舟接入核对（2026-09-12）

用户恢复登录后，已在 Edge 火山方舟控制台（北京区域）的开通管理第一页核实：Doubao-Seed-2.0-mini、Doubao-Seed-2.0-lite、Doubao-Seed-2.1-pro 显示“已开通”。此记录不是全部模型清单。用量页还显示 Doubao-Seed-2.1-pro 260628 的历史调用记录。
控制台显示“安心体验”已开启：适用模型免费额度耗尽后会暂停。未更改此设置，未开通新模型。
上述只证明账号开通状态；尚未通过本项目验证各具体版本的工具调用、视觉输入或 Agent 执行能力，也未修改本地模型路由。
本地 `app/services/model_gateway.py` 当前只允许纯文本消息，调用 Responses API 时未注册工具。
因此不改现有网关，也不宣称已经支持浏览器 Agent；后续需要独立工具参数校验、执行循环、视觉输入支持、费用与次数限制。
本次未读取或修改密钥，未调用付费模型。

## 下一步

先核实模型能力，再实现离线 Agent 资料建议接口和人工核对流程。
真实 1688 页面适配需要允许访问该站点的环境，本模块不能绕过当前工具限制。
