# 任务分支：渠道属性填充

目标是冻结清单中平台现存商品的全部目标渠道属性满足当前字段类型、候选和复合结构合同，并在保存后全量独立回读；
不是“页面非空”或“保存请求成功”。

## 平台叶子

- 牵牛花：完整读取 [渠道属性结构合同](../channel-attribute-contract-v2.md)。QNH 原生请求、签名和 writer 只属于 QNH。
  - **多规格京东到家（`channelId=300`）销售属性与规格关联必做**：多规格商品（`specType === 2` 或 `detail.skus.length > 1`）除补齐三渠道类目、京东品牌（`ch300.brandInfo`）与美团/饿了么类目属性外，必须检查 `ch300.saleAttrList` 与 `detail.skus` 的京东 `saleAttrValueList`；未设置时默认选定 `jdSaleAttrList[0]` 并将全部 SKU 规格名称（`sku.specName`）关联写入 `sci300.saleAttrValueList` 保存，消除 `请至少选择1项` 阻断。
  - **🔴 3C 证书商品非必填信用代码与生产厂家名称绝对禁填红线（最高警惕）**：凡商品资质图包含 3C 证书（含 3C 证书特殊图槽位或类目含 3C 认证属性），其渠道类目属性中的 **生产者（制造商）统一社会信用代码** 和 **生产厂家名称 / 生产者名称 / 生产企业** **只要不是必填（`isRequired !== 1`），一律绝对禁止填写**（不采纳推荐、不跨渠道继承、不写占位码）。此类非必填补填属于零收益的无效更新，反而会触发平台 3C 一致性审查，把原本正常未报错的商品直接打成审核驳回/宽限期下架，危害极大；最终结构校验（`validate_channel_contracts.py`）亦将此类主动留空视为合规放行（`intentionally_blank_3c_guard`），严禁为追求“0 空白”回头强填！
  - **门店自定义隔离与原值保护红线**：在主档 `tenant/update/v2` 保存时，`coverageRequest.fieldCoverageInfoList` **严格仅限包含渠道类目属性字段（`mt_channel_category_property`、`elm_channel_category_property`、`jd_channel_category_property`）**，**绝对禁止传入 `{ field: 'spu_name', coverToStore: 1 }` 或 `{ field: 'picture', coverToStore: 1 }`**（否则会触发 `主档级联更新` 静默抹平门店自定义名称与自定义主图！）。凡开启了门店自定义（`customizedNameFlag: true` 或 `customizedPicFlag: true`）的门店商品，必须单独按该门店自定义信息调 `/qnh-gw3/api/product/store/update` 维护，严禁将其强制改为“跟随总部”。严禁塞入 `6f244c5f...` / `064b297f...` 等通用占位图，严禁触碰任何价格与上下架状态。
- 翱象：完整读取 [翱象渠道属性合同](../aoxiang-channel-contract-v1.md)。`MT/ELE` 值按目标结构重新物化。
- 美团闪购直连（`runtime_guided`）：完整读取 [批量焕新与美团直连类目属性回填合同](../batch-refresh-and-direct-attributes-v1.md) 与 [美团直连模块](../platform-meituan.md)。强制等待工作页 `document.readyState === 'complete'` 与核心 webpack chunk 全部挂载、全局令牌桶限速 `<=5.5 req/s`、共享大类无关子品类属性隔离（严禁给手动无源工具填 `供电方式=插电式`）、非必填 3C/信用代码/许可证/厂家名称留空保护，以及写前写后 7 大非目标域 0 差异独立回读。
- 饿了么等能力表为 `planned` 的直连平台：固定零写入。

纯确定性填充的 OCR、媒体、Web、模型、provider 和上传预算为 0。用户明确要求语义纠错时，仅使用当前适配器注册的
证据化纠错路径，模型答案必须映射到当前候选并经本地审计。

## 统一输出映射

- `字段ID=channel_attribute.<channel>.<platform_field_id>`。
- `执行前` 保留真实旧结构；空值写 `(空值)`，结构非法不能简化为空。
- `计划值` 与 `最终回读值` 使用同一规范化序列化。
- 通过为 `verified_complete`，写前已合法且终读通过为 `verified_no_change`。
- 最终全量结构问题必须为 0；保存成功率不能冒充属性完成率。
