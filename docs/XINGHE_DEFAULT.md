# 星河默认设计策略

2026-09-14：按用户确认采用星河方向，保留生图服务商和模型配置。

ecommerce_generation/design_strategy.py按image_type选择：main使用xinghe-ecommerce-creative-image-ark，detail使用xinghe-ecommerce-detail-ark，sku继续使用严格的真实规格规则。

provider.plan两个规划/审校调用和engine.image_prompt均加入同一份设计规则。任务审批保存策略元数据，配置指纹包含规则哈希，规则变化使旧审批失效。Engine在执行前再次核对策略，记录design_strategy及design-strategy.json全文。迭代沿用已冻结的星河规划，质量门槛不变。其他6个星河Skill不宣称已接入本引擎。

当前聊天入口已交接独立creative-studio，因此创作台也同步接入默认设计规则并完成8142服务重启。详细部署边界和验证记录见兄弟项目creative-studio/docs/XINGHE_DEFAULT.md。旧聊天直出入口未恢复；本主项目服务当时没有监听8131，代码在下次正常启动时载入。

本次相关47项测试通过；创作台30项通过。独立B组效果测试已完成；生产接线使用非收费接口验证，未新发起收费生图。
