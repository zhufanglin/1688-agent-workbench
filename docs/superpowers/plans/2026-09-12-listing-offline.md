# 上架本地准备模块实施计划

目标：落实已确认计划的商品资料、持久任务和离线预览步骤。只在本地运行，不启动浏览器，不调用模型，不保存或发布真实商品。

架构：新增独立 Python 包 `app.services.listing_offline`，使用标准库及项目已有 Pillow，不修改现有网关、数据库和 API。商品 JSON 转为逐项填写计划；独立 SQLite 保存原始快照、状态和事件；HTML 仅展示离线资料，不表示店铺填写成功。

范围：一个店铺、一个类目、多个 SKU 的单商品资料。测试样例明确 test_data=true。价格使用十进制字符串，库存为非负整数，图片使用资料目录内相对路径和 SHA256。店铺、类目和物流缺失时阻止准备完成。图片检查完整解码并检测内容哈希，规格组合不可重复。

文件：backend/app/services/listing_offline/{__init__,core,__main__}.py；backend/tests/test_listing_offline_unit.py；examples/listing-offline/product.json；docs/LISTING_OFFLINE.md。

执行顺序：
1. 写离线验收测试：缺资料、重复 SKU、路径逃逸、图片篡改、价格精度、状态持久化、幂等、HTML 转义。
2. 执行测试确认模块尚未实现导致失败。
3. 实现 validate_product(product, root)、build_plan(product)、render_preview(product, plan)、TaskStore。
4. CLI 从 JSON 创建任务和填写计划，导出本地预览。错误记录 BLOCKED；成功仅 OFFLINE_READY。resume 仅恢复 PAUSED 任务，取消不能继续。
5. 执行针对性测试和样例 CLI；检查示例缺少图片时正确列出阻塞项，完整测试夹具仅达到离线就绪。

后续：真实页面填写、1688 定位、保存和发布不属于本次实现；工具的站点访问限制依然适用。现有方舟网关只有文本输入，工具循环和视觉输入需单独实现、验证和计费控制。

## 本次执行结果

- 已新增资料校验、离线计划、任务持久化、离线预览和 CLI。
- 9 项 unittest 通过，包含真实子进程 CLI 成功、重复执行和图片篡改检查。
- 发行样例缺少图片，实际执行正确返回 BLOCKED。
- 任务运行中发现并修正 SQLite 事务上下文未自动关闭连接导致的 Windows 文件占用。
- 阶段 4 只完成离线计划和资料预览；模拟网页填写、真实页面适配、UI 接入未完成。
- 未调用模型或外部店铺，未改密钥，未开通服务。
