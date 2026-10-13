# 行业包制作 SOP —— 接入一个新客户的标准动作

> 行业包是系统级资产（关键词/类目模板全租户共享）。接入新客户时，唯一要"定制开发"的就是这一份 JSON。

## 一、行业包是什么、放哪里

- 位置：`backend/app/services/collector/industry_packs/<slug>.json`
- `slug` = 行业标识（如 `paper-box`、`gift-pack`），采集 API、档案库的行业维度都用它
- 放进去即被系统识别（`GET /api/collector/archive/packs` 动态列出），**不用改代码、不用重启**

## 二、JSON 结构（照现有包抄）

```json
{
  "slug": "paper-box",
  "name": "纸盒包装",
  "keywords": ["食品包装盒", "茶叶礼盒", "..."],
  "category_prefixes": ["包装"],
  "notes": "采集口径说明（哪些算同行、哪些过滤掉）"
}
```

*字段名以现有 `paper-box.json` 为准 —— 抄结构，改内容。*

## 三、制作流程（每一步都要真机验证）

1. **定关键词**：和客户对齐主营品类，列 5-10 个采购方会搜的词；
2. **试采集**：用采集页按新 slug 跑一轮（tier=1, rounds=2），看返回的类目分布；
3. **定类目前缀**：从试采集结果里挑出"算同行"的类目前缀写进 `category_prefixes`，
   并把过滤比例记录在 `notes` 里（静默丢数据比丢数据更坏）；
4. **类目属性模板**：如需补录属性，用真机从该类目发布页读一次模板
   （参考 `category_templates/` 的生成方式），**选项必须是平台真实可选值**；
5. **回填档案**：试采集数据入库后，抽查 5 条供应商信息是否可信。

## 四、类目属性模板（如该客户需要"补录四栏"）

- 位置：`backend/app/services/listing_browser/category_templates/<slug>.json`
- **必须从该类目的真实发布页读出**（选项是平台的，手打的词买家搜不到）
- 生成方式参考 `scripts/build_category_template.py`

## 五、上线检查单

- [ ] 行业包 JSON 放入 PACKS_DIR，`/packs` 接口能列出
- [ ] 试采集一轮，类目过滤比例已记录
- [ ] （如需）类目属性模板已从真实发布页读出
- [ ] 客户租户已建（`tenancy_admin create-tenant`）
- [ ] 客户账号已建并配好登录凭据（`tenancy_admin create-user` + `.env` LOGIN_USERS）
- [ ] 试跑一个真实商品走完六步流程
- [ ] 客户培训：人工清单口径（发货地址/发货时间/类目属性为什么系统不代填）
