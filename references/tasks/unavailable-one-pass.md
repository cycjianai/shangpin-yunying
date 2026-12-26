# 任务分支：不可售一次过治理

先冻结开工首帧的原始目标集合（无法售卖 + 影响流量）、全部审核原文和用户要求治理的固定批次。**默认仅优化开工首帧冻结的固定批次，不追赶运行期间新增掉入列表的商品；最终验收工作簿也仅输出开工首帧固定的那一批商品（或按用户明确要求在总表新增标记列清晰区分）。每次启动之前以及每一次定时复查启动之前，美团侧第 0 步都必须先检查目标批次内最新是否有「可使用推荐（`tabType: 1`）」及新版详情页内「类目属性 → 使用全部推荐」，有安全推荐一律先全部点掉**；剩余每个 SPU 首轮即直走新版 V2 详情页将普通字段、历史 `originValue` 迁移、标题/SKU、主图、详情图、真实 `productTextDesc`、专项图、隐形下架风险和监管阻塞合并成唯一 one-pass 计划；字段物化、平台复审和退出目标集合分别统计。

## 平台叶子

- 牵牛花：读取 [541 合同](../run-contract-541.md)、[错误路由](../error-playbook.md) 和
  [字段安全](../field-safety.md)；出现历史槽位/物化反例时才加读 `thread-928-empirical-contract.md`。
  - **牵牛花不可售治理六大铁律**：① **门店自定义隔离（严禁强制改为跟随总部）**：存在门店自定义（`customizedNameFlag: true` / `customizedPicFlag: true`）的门店必须按门店粒度调 `/qnh-gw3/api/product/store/update` 独立维护其自定义名称、主图与分类，严禁传 `customizedNameFlag: false` / `customizedPicUrlListFlag: false`，严禁在主档发送 `spu_name` / `picture` 的 `coverToStore: 1` 级联覆盖自定义门店；② **图片原值保护**：永久禁用 `6f244c5f...` / `064b297f...` 等通用占位图与图库模糊搜图替换原主图；③ **禁止跨品类篡改**：严禁将缺资质商品改成“便当盒/保温杯”类目或“海尔”品牌；④ **非调价任务价格零触碰**（`storePrice` / `unifiedOnlinePrice` / `sellingPrice` 100% 原值保留）；⑤ **上下架与渠道发布状态保护**（禁止下架 `2` 改上架 `1`，禁止删除渠道 `-1`）；⑥ **写前强制落盘主档与全门店 `store/detail` 快照**。
- 美团：读取 [美团直连不可售模块](../platform-meituan.md)。它使用美团官方运行时和完整表单，不能借用 QNH writer；严格遵循 74 大实战治理规则（开工首帧冻结范围与交付锁死、**每次启动前及每次定时复查启动前第 0 步强制先清空目标批次的双层「使用全部推荐」：`tabType: 1` + `req(88988).submitAutoFix` 批量一键采纳，以及 V2 页内 `r(33046).hn.getState().triggerAllSuggest` 安全点掉全部「类目属性推荐」**、**首轮即强制直走新版 V2 编辑器 `/reuse/sc/product/page/detail-v2/editNew`（`sourceId=4`）为唯一权威写链，严禁用旧版 `&oldVersion=true` 提交**、迁移全部 `valueType: 10` 历史 `originValue` 二维结构并补齐 V2 `picRequired: true` 资质图、写入真实 V2 文字详情 `productTextDesc`（严禁错写死字段 `description`）、单选 `vt=1` 严限 1 项并独立回读、直调 `r(88696).P.getState().triggerQualityScoreCheck` 清零现场 `sellInfo` 下架风险与 `exploreInfo` 提升建议、全品类零成本本地出图引擎优先+极少数强质感二审退回项分级兜底、规则 35 严格作用域防误伤非赠品属性及 `valueType: 9` 保质期 JSON 化）。
- 翱象（“不符合渠道规则” `tabType: HAS_ERROR` / 铺品异常）：读取 [翱象渠道属性合同](../aoxiang-channel-contract-v1.md) 与 [翱象实战防坑指南](../platforms/aoxiang-playbook-and-pitfalls.md)，严格执行四道多规格防降级硬门禁与四级梯队 0 空白填充。
- 饿了么、淘宝闪购直连：能力表为 `planned` 时零写入。

用户说“完成 N 条”时，N 是最终 `verified_cleared` 配额，不是计划、提交、上传、保存或字段回读数。其中**尺码表（`14`）及配料营养（`5`）/包装标签（`3`）/纺织洗唛（`6`）/普通背签（`8`）/医疗器械证（`10`）/尺寸图（`13`）/主图放大与补张等第一梯队缺口必须优先走 `scripts/local_size_chart_engine.py` + `scripts/local_qua_image_engine.py` 零成本本地渲染（0 外部费用）**；仅儿童小金盾等极少数二审明确退回的强质感证照缺口再按 [`upstream-image-generation.md`](../upstream-image-generation.md) 兜底走上游付费生图链路；仅平台侧经营资质/禁售类缺口进入 `manual_evidence_required`。

## 统一输出映射

- 整改字段按其正常命名空间记录；审核原文用 `review.reason`，集合复扫用 `review.scope_state`。
- 字段已回读但未退出审核集合为 `waiting_platform_review`；只有物化、保护和稳定复扫都通过才是 `verified_complete`。
- `SPU清单` 同时写执行前全部原因、本次实际整改、回读和最终集合状态。
- v1.9.1 实盘补充门禁：单/多规格修改必须通过 `applySkuSpecWriteback` 同步 `sku.categoryAttrList`（按 `parentName: "售卖规格"`）；卫生巾多选 `材质` 按 `selectSanitaryPadMaterials` 全量勾选真实材质组合；`batch_use_recommendation.mjs` 支持直接 `fetch /reuse/sc/product/retail/walle/w/autoFix` 兜底并拦截整果迁果切赠餐具陷阱；清理临时标签页严守 `isTempAuditTabUrl` 白名单。
- v1.9.2 实盘提效与防错门禁：按 `shouldRepairInReviewItem` 实态判空决定是否修复 `ET2 ∩ ET7` 重叠商品（避免盲跳未补齐的审核中商品）；医疗器械统一走 `resolveMedicalDeviceOverrides` 清洗脏占位词并兼容小写 `i 类/ii 类`；塑料水杯支持 `imgType=36` 工业生产许可证本地渲染；`3C强制认证` 按 `classify3CMandatory` 区分真实 3C 与非强制品；自由文本 `valueType=3` 经 `shouldUseCustomTextOverride` 严禁子串匹配旧脏选项；多规格非法条码经 `isValidCommercialEan13` 单轮批愈；对外交付表格统一走 `scripts/export_clean_3col_workbook.py`（1 表 3 列、零成本与策略字样强门禁）。
- v1.9.3 实盘二轮根因闭环：`local_size_chart_engine.py` 全别名兼容 `name`/`categoryName` 杜绝裤装/袜品/泳衣/内衣错出上衣尺码表；`resolveAuditImageSlot` 按 `mainPics → cpv_8 → cpv_9` 精准清理冲突旧辅助图；`matchStrictBrandSuggestion` 增加描述性非品牌词黑名单（天鹅绒/网红/珠光/太阳帽/休闲/亚克力等）；3C 信用代码与数码空详情一次补齐防反弹。
