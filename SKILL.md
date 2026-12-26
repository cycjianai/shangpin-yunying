---
name: multiplatform-product-operations
description: 为已授权的美团闪购/买药、牵牛花、翱象、淘宝闪购、mini橙/澜橙/迷你橙和饿了么商家后台（含 9222 远程浏览器）极速路由并执行商品体检与报错治理（shangpin-yunying）；每当用户要求处理「商品体检、商品信息优化、无法售卖、影响流量、高危投诉、影响活动、审核未通过/审核驳回、申诉误判、下架风险、不符合渠道规则、铺品异常、必填项为空、使用全部推荐、渠道类目属性填充、资质图/背签图/3C证书/尺码表本地零成本生成回传、主图品牌水印扫描、主图/标题焕新、总部零售价补齐、批量调价、商品编辑与整店清空、医疗器械整店迁移、失败搬品重试、搬品冲突复核、门店旧新 SKU 替换」时立即触发。严格按“第1级定平台 ➔ 第2级定任务能力 ➔ 第3级按需加载专属合同”渐进加载，每次启动及定时复查前优先点掉全部安全推荐，确保最高一次过审率与独立回读验真。
---

# 多平台商品运营自动化 v1.10.2（三级按需加载架构）

本文件是**第 0 层顶层路由与跨平台通用铁律入口**。
为彻底杜绝跨平台规则混淆、字典串用或遗漏平台专属防坑红线，所有任务必须严格按 **“先定平台 ➔ 再定已实现能力 ➔ 按 `load_order` 按需加载专属合同”** 的三级金字塔架构执行。不要预读无关平台的 `references/`，也严禁把 A 平台的登录态、签名、请求、字典 ID、writer 或回读器用于 B 平台。

---

## 一、三级按需加载路由与 1 秒现场核心信息探针（第 1 步必跑）

收到任务后，若涉及已打开的本地/远程调试浏览器（如 `9222`），先跑 **1 秒只读跨平台探针**一次性看清当前全部商家标签页、登录有效性与待修概览，再跑轻量路由器获取本次任务唯一所需的 `load_order` 文件清单：

```bash
# 1) 1 秒只读探测 9222 已打开的六大平台商家标签页、门店身份、登录状态与待处理/可点推荐概览（零写入、不抢焦点）
node scripts/probe_live_browser.mjs --cdp-url http://127.0.0.1:9222

# 2) 按用户需求 + 探针识别出的当前页面 URL 精准路由最小加载合同清单
python3 scripts/route_skill.py \
  --request-text "$REQUEST_SUMMARY" \
  ${CURRENT_PAGE_URL:+--page-url "$CURRENT_PAGE_URL"} \
  --intent auto
```

### 三级渐进加载层级图

```mermaid
flowchart TD
    L0["第 0 层：顶层入口 SKILL.md（纯路由 + 跨平台通用铁律 + 平台红线索引）"] --> R["运行 scripts/route_skill.py（读取 capability_registry.json）"]
    R --> L1["第 1 层：平台适配器入口 references/platforms/{platform}.md（冻结当前平台身份、会话与防坑红线）"]
    L1 --> L2["第 2 层：任务能力分支 references/tasks/{task}.md（锁定当前任务输入输出与字段契约）"]
    L2 --> L3["第 3 层：平台×能力深度合同 detail_references（仅加载当前平台当前能力的实战规程）"]
```

1. **严格按序按需读取**：只读取路由器返回的 `load_order` 文件（依次为：`references/platforms/{platform}.md` ➔ `references/tasks/{task}.md` ➔ 当前能力的 `detail_references`）；无关平台的参考文档一律不加载。
2. **能力状态强约束**：
   - `implemented`：包内已有生产执行器，但**必须**通过当前身份校验、写前快照、**首单金丝雀（Canary）独立回读验真**与完成门；
   - `runtime_guided`：必须先从当前页面 Network/运行时确认真实端点与载荷，再过首单 Canary 与独立回读；
   - `planned`：无生产 writer，**固定零写入**。
3. **消歧规则**：若返回 `ambiguous_platform` 或 `ambiguous_task`，先结合当前浏览器打开页面与上下文消歧；仍不唯一时向用户确认。

---

## 二、六大平台一级入口与致命红线速览（按当前平台对号入座）

| 平台标识 | 识别域名/特征 | 第 1 层平台入口 | 已实现/引导能力与第 3 层深度合同（按需加载） | 平台最高致命红线（严禁违背） |
| :--- | :--- | :--- | :--- | :--- |
| **翱象 (`aoxiang`)** | `saas-retail.ele.me` / `tc-supply-chain-portal.ele.me` | [`platforms/aoxiang.md`](references/platforms/aoxiang.md) | • 渠道属性/不符合渠道规则 (`implemented`)：[`aoxiang-channel-contract-v1.md`](references/aoxiang-channel-contract-v1.md) + [`aoxiang-playbook-and-pitfalls.md`](references/platforms/aoxiang-playbook-and-pitfalls.md)<br>• 商品改名/编辑与纯媒体接口图床转存 (`implemented`)：[`aoxiang-playbook-and-pitfalls.md`](references/platforms/aoxiang-playbook-and-pitfalls.md) + [`batch-refresh-and-direct-attributes-v1.md`](references/batch-refresh-and-direct-attributes-v1.md)<br>• 资质图治理 (`implemented`)：[`aoxiang-playbook-and-pitfalls.md`](references/platforms/aoxiang-playbook-and-pitfalls.md) | **多规格防覆盖四道代码级硬门禁**：<br>① 改前调 `warehouse/listAll` + `pageV3` 备份**全部门店与实体仓**子规格库存与独立库位；<br>② **100% 无条件调 `relation/detail`**（严禁用 `goodsType === 1` 或 `code.startsWith('@')` 过滤，因纯数字子规格调 `master/detail` 返回 `goodsType` 恒为 `0`！接口报错必须 `throw` 熔断，严禁 `catch { return null }` 静默降级）；<br>③ 发送 `master/update` 前执行 `assertMultiSpecSafe` 断言 `payload.skus.length >= expectedSkuCount`，违者抛 `FATAL_MULTI_SPEC_DOWNGRADE_BLOCKED`；<br>④ 剥离 `stockNum / cabinetCodeList / storeGoodsCustomFields / sourceStoreCode / extendsAttributes` 并设 `skipPublishStore: true`，首单多规格 Canary 回读无损后方才拉起 12~14 路并发。 |
| **牵牛花 (`qnh`)** | `qnh.meituan.com` / `/qnh-gw3/` | [`platforms/qnh.md`](references/platforms/qnh.md) | • 渠道类目与属性 (`implemented`)：[`channel-attribute-contract-v2.md`](references/channel-attribute-contract-v2.md)<br>• 不可售一次过 (`implemented`)：[`run-contract-541.md`](references/run-contract-541.md) + [`error-playbook.md`](references/error-playbook.md)<br>• 资质图/尺码表 (`implemented`)：[`qualification-image-policy.md`](references/qualification-image-policy.md) + [`local-size-chart-generation-v1.md`](references/local-size-chart-generation-v1.md)（**尺码表 Type 14 强制优先零成本本地参数化生成与门店自定义槽位穿透**） + [`upstream-image-generation.md`](references/upstream-image-generation.md)（其余证照图上游生图 API 与提示词）<br>• 总部零售价补齐 (`runtime_guided`)：[`qnh-headquarters-price-fill.md`](references/tasks/qnh-headquarters-price-fill.md)<br>• 水印扫描/搬品重试/冲突复核/旧新SKU替换 | **🔴 门店自定义隔离与六大防覆写硬红线**：<br>① **严禁把门店自定义改为跟随总部**：同一 SPU/SKU 在不同门店可代表不同商品（`customizedNameFlag: true` / `customizedPicFlag: true`）；**严禁传 `customizedNameFlag: false` / `customizedPicUrlListFlag: false`**，**严禁在主档 `tenant/update/v2` 对含自定义门店的商品传 `field: 'spu_name'` 或 `'picture'` 的 `coverToStore: 1`（会触发 `主档级联更新` 静默抹平全店自定义！）**；有自定义的门店必须调 `/qnh-gw3/api/product/store/update` 按该门店当前自定义信息独立维护，仅无自定义门店跟随主档；<br>② **主图/详情图/特殊图原值保护**：永久禁用 `6f244c5f...` / `064b297f...` 等通用占位图及图库模糊搜图替换原主图；<br>③ **严禁跨品类改名/改类目（如便当盒）/改品牌（如海尔）规避资质拦截**；<br>④ **非调价任务价格零触碰（`storePrice`/`unifiedOnlinePrice`/`sellingPrice`）与上下架状态（禁止下架 `2` 改上架 `1`）100% 原值保护**；写前强制备份主档与全门店 `store/detail` 快照；<br>⑤ 先调 `batchRecommend` + `queryRecommendDynamicInfoAndWeight` 优先采纳官方推荐，再补齐剩余空白（0 空白）；产地字典：美团 `100000050`（`中国`），饿了么 `27772`（`中国大陆`）；<br>⑥ **🔴 3C 证书商品非必填信用代码/厂家名称绝对禁填红线（防无效更新反致平台二次拦截）**：凡商品资质图含 3C 证书（`pictureType=4`/标题含 `3C证书`）或类目含 3C 认证属性，其渠道类目属性里的 **生产者统一社会信用代码** 与 **生产厂家名称 / 生产者名称 / 生产企业** 只要不是必填（`isRequired !== 1`），**绝对禁止填写**（不采纳推荐、不跨渠道继承、严禁填占位信用代码或拼凑厂名）！此类非必填强填不仅属于彻底的无效更新，更会直接触发平台 3C 一致性审查，把原本正常未报错的商品打成审核驳回甚至宽限期下架，危害极大；所有平台非必填信用代码一律严禁塞入占位伪造码；<br>⑦ **多规格京东到家（`channelId=300`）销售属性与规格必关联铁律**：多规格商品（`specType === 2` 或 `skus.length > 1`）若未设京东到家销售属性（页面报 `请至少选择1项`），无法推送到京东到家渠道；必须调 `property/batchQuery` 拉取该京东类目的 `jdSaleAttrList`，默认选第 1 个属性写入 `ch300.saleAttrList`，并将 `detail.skus` 中所有规格的 `specName` 一一填入各 SKU `skuChannelInfoList`（`channelId: 300`）的 `saleAttrValueList` 关联保存（携带 `jd_channel_category_property` 的 `coverToStore: 1`），关联保存并独立回读通过才算真正业务成功；满速架构：**4 Tabs 分布式 `H5guard.sign` + 12 Workers**。 |
| **美团直连 (`meituan`)** | `waimaie.meituan.com` / `shangoue.meituan.com` / `yiyao.meituan.com` | [`platforms/meituan.md`](references/platforms/meituan.md) | • 闪购不可售/影响流量/误判申诉 (`implemented`)：[`platform-meituan.md`](references/platform-meituan.md)（含 74 大治理规则：**每次启动前及每次定时复查前先清双层“使用全部推荐”** + 首帧冻结固定批次 + **首轮直走新版 V2 `detail-v2/editNew`（`sourceId=4`）**主动点掉类目属性推荐、清零 `sellInfo` 下架风险/必改错误、写入真实 `productTextDesc` 并做五层实时质检收口 + 全品类本地零成本出图引擎优先） + [`local-size-chart-generation-v1.md`](references/local-size-chart-generation-v1.md)<br>• 调价推送 (`runtime_guided`)：[`meituan.md`](references/meituan.md)<br>• 商品编辑、批量主图/标题焕新、快照新增与整店清空 (`runtime_guided`)：[`meituan-product-editing.md`](references/meituan-product-editing.md) + [`batch-refresh-and-direct-attributes-v1.md`](references/batch-refresh-and-direct-attributes-v1.md)<br>• 纯类目属性直连极速回填 (`runtime_guided`)：[`batch-refresh-and-direct-attributes-v1.md`](references/batch-refresh-and-direct-attributes-v1.md)（`document.readyState === 'complete'` + 全局令牌桶 `<=5.5 req/s` 零滑块并发 + 共享类目无关子属性隔离 + 历史非法条码/驳回锁死态诚实划界）<br>• 医疗器械整店迁移 (`runtime_guided`)：[`meituan-medical-device-store-migration.md`](references/meituan-medical-device-store-migration.md) | • 区分买药（`yiyao`）与闪购商品管家运行时；首页“无法售卖”卡片实为 `effectType: 1+5+6` 之和；**开工首帧冻结固定目标批次，默认不追赶运行期间新增商品，最终工作簿仅输出首帧固定批次**；<br>• **🔴 每次启动前 + 每一次定时复查启动前，强制第 0 步先清空目标批次的双层「使用全部推荐」**：① 外层先扫「影响流量 → 可使用推荐（`tabType: 1`）」走现网正式批量推荐接口 `req(88988).submitAutoFix`（`/reuse/sc/product/retail/walle/w/autoFix`，跳过审核中与赠品推荐，严禁误调已废弃的 `req(69282).submitAutoFix`）；② 进 V2 详情页首步必调 `triggerAllSuggest` 安全点掉页内「类目属性 → 使用全部推荐」；<br>• **🔴 首轮即强制直走新版 V2 编辑器 `detail-v2/editNew`（`sourceId=4` / `webpackChunkpackage_detail_v2` / `uniDetail` ➔ `uniPreValidate` ➔ `uniSaveOrUpdate`）做零 `必改错误` 与五层质检收口（彻底废除首轮走旧版 `&oldVersion=true` 提交的老路径）**：旧版会漏掉 V2 `valueType: 10` 历史 `originValue` 红字 `必改错误`、V2 `picRequired: true` 的 `imgType=10/20` 必填资质图、页内类目属性推荐与 `sellInfo` 下架风险导致大面积卡审；V2 文字详情真实字段为 **`productTextDesc`**（严禁错写死字段 `description` 导致空标久滞），单选 `vt=1` 严限 1 项防服务端静默丢值，后台静默标签页每 6～8 品自动轮换防冻结；品牌联想解析 `categoryAttrValueVos`，规则 35 仅限明确赠品属性防误伤；<br>• **全量商品保存、快照新增与整店清空硬红线（CDP 原生 RPC 注入）**：<br>① 严禁用外挂 HTTP/curl 脚本直连美团（必遭 Yoda 滑块拦截），必须通过 WebSocket 依附已登录 Chrome 实例，在后台独立静默标签页（`background: true`）上下文调用原生请求/模块（严禁抢焦点干扰用户当前浏览标签页）；<br>② 新增必须先调 `batchSaveHqTags` 同步两级店内分类并构建映射；整店清空分类必须按“先二级子分类 ➔ 后一级主分类”自底向上逆序调用 `_R(type: 2)`；<br>③ `skus` 数组对无条码商品必须强制注入 `commonProperty: { allowUpcEmpty: "true" }`，严禁遗漏导致接口抛错“条码不能为空”；新建商品必须将 `spuId/skuId` 清零；<br>④ 必须内置“Rich 完整模式 ➔ Strip Attrs 属性降级 ➔ Strip Media 媒体降级 ➔ 并发锁指数退避”三级容错引擎，确保 8,000+ 商品 100% 稳定落库。 |
| **mini橙 (`minicheng`)** | `guodongcheng.cn` | [`platforms/minicheng.md`](references/platforms/minicheng.md) | • 渠道属性全量治理 (`implemented`)：[`minicheng-playbook-and-pitfalls.md`](references/platforms/minicheng-playbook-and-pitfalls.md) | • 修改前强制全量快照落盘（`artifacts/snapshots/minicheng_${storeCode}/`）；<br>• 遵循 Vue 双轨 Schema 绑定（`mtCatAttr` 数值化 `attrValueType` 匹配 `valueId`；`eleCatAttr` 字符串防 `null` 白屏与 `eleCatPropertyList` 同步）；<br>• 商品级销售单位 `skuList[i].unit` 与扩展属性单位双轨补齐，严禁裸数字。 |
| **饿了么直连 (`eleme`)** | `ele.me`（非翱象域名） | [`platforms/eleme.md`](references/platforms/eleme.md) | • 调价推送 (`runtime_guided`)：[`eleme.md`](references/eleme.md) | 按当前页面证据执行调价与独立回读，未实现能力保持零写入。 |
| **淘宝闪购 (`taobao_flash`)** | `nr.ele.me`（直连商家后台） | [`platforms/taobao-flash.md`](references/platforms/taobao-flash.md) | • 渠道类目属性 (`implemented`)：[`taobao-flash-playbook-and-pitfalls.md`](references/platforms/taobao-flash-playbook-and-pitfalls.md)<br>• 商品体检一键治理 (`implemented`)：[`taobao-flash-playbook-and-pitfalls.md`](references/platforms/taobao-flash-playbook-and-pitfalls.md)<br>• 商品编辑与类目调整 (`implemented`)：[`taobao-flash-playbook-and-pitfalls.md`](references/platforms/taobao-flash-playbook-and-pitfalls.md) | • 仅属性填充固定 `controlTypeList: [231]` 物理隔离写，严禁误碰主图、图文详情、类目、价格、库存或上下架；<br>• 传图必走 `item.kunlun.alibaba-inc.com/pic/upload` 获取永久图窗链接（禁 OSS 临时链接），补图保护原首图 `isMaster: true`；<br>• 美妆 `国产/进口 = 国产` 联动补齐 `246650324` 化妆品生产许可证编号，误标 `散装` 预包装商品直接纠偏为 `预包装`；<br>• 商标侵权、贵价酒保证金、营业执照/特许备案硬边界一律停写转人工；多形态 Canary 回读无损后开启 **8 并发写 / 10 并发快照 / 跨店类目缓存**。 |

---

## 三、跨平台共享核心铁律（所有平台通用，前后一致）

以下 6 条核心铁律适用于所有平台，各平台叶子合同在此基础上细化本平台字段格式：

1. **【铁律 1：首单金丝雀（Canary）独立回读门禁 ➔ 通过后立即拉满最高并发】**
   - **严禁未验真直接盲跑全量，也严禁 Canary 通过后还在单线程慢跑**：
     1. **第一步（写前快照 + 首单 Canary 必做）**：任何批量修改任务启动时，必须先完成写前快照备份，并**单独取 1 个代表性商品（若含多规格商品，必须选 1 个多规格商品）**执行更新与平台正式接口独立回读，验证目标字段生效且**多规格子 SKU 数量、价格、各门店库存、各子规格独立库位 100% 零丢失**；
     2. **第二步（Canary 通过后直接满速推进）**：首单 Canary 验证通过后，无需做 `1→2→4` 慢速阶梯试探，直接启用对应平台的最高稳定并发（牵牛花 `4 Tabs + 12 Workers`、翱象 `12~14 路 REST 并发`、美团直连 `常驻审核页内存并发`、mini橙 `8~12 Workers`、淘宝闪购直连 `读快照 10 并发 / 模板 6 并发+跨店缓存 / 写治理 8 并发`）。

2. **【铁律 2：渠道属性全量 0 空白拉满与四级物化梯队（拒绝仅填必填、严禁反向优化）】**
   - **必填 + 非必填全量拉满（含赠品否定与 3C 非必填一致性留空例外）**：无论是牵牛花、翱象还是 mini橙，**不仅要填必填项（`isRequired === 1` / `needFlag === 1`），所有非必填项（`isRequired === 2` / `needFlag === 0`）也必须按以下四级梯队全部回填，做到页面 0 空白**（两项硬例外：① 全肯定赠品承诺留空；② **凡资质图含 3C 证书的商品，非必填的生产者统一社会信用代码与生产厂家/生产者名称一律留空不填，防止触发 3C 一致性审核驳回**）：
     - **第一梯队（平台官方“使用推荐”第一优先）**：优先调用平台官方推荐接口（牵牛花 `queryRecommendDynamicInfoAndWeight` / 翱象 `matchChannelCategoryPropertyV3` / mini橙 `aiRecommendCatAttr`）。只要官方推荐值非空且**不是伪推荐“其他/无品牌”**，100% 第一优先级采纳；若推荐值为 `"other/其他"`，严禁覆盖商品原有的真实品牌！
     - **第二梯队（原有真实非“其他”值 100% 保护与跨渠道继承）**：商品原本已填的真实品牌（如“联想”、“晨光”、“得力”）及合规属性必须 100% 保护，**严禁将正确品牌改错成“其他”**；同一商品在对端渠道已确认的等价事实同步转换继承。
     - **第三梯队（标题与规格语义精准提取）**：从商品名称与规格中提取品牌（支持 `"M＆G/晨光"` 等斜杠/括号全词段匹配）、包装方式、材质、供电/连接方式、数量与净含量（提取支数/个数时正则必须排除小数点后数字，防 `0.5mm` 误提为 `5支`）。
     - **第四梯队（Skill 规则库安全默认兜底）**：
       * **长度/线长/尺寸/传输距离/续航未明确标注时**：**一律默认填写 `0`（如 `0m` / `0cm`；若有 `minValue > 0` 则按 `minValue` 钳位），绝对禁止乱填 `100m` 等离谱数值**！
       * **数量/包数未明确标注时**：默认填写 `1`（带对应单位）。
       * **形状/适用场景/适用人群未明确时**：优先选 `通用` / `常规` / `日常` / `成人`。
       * **其余普通下拉未明确时**：第一顺位选 `其他` / `其它`，第二顺位选 `通用 / 常规 / 普通 / 标准`，第三顺位选合理基础项（如喇叭选 `单喇叭/双喇叭`，严禁盲选 `十一喇叭`；特殊化妆品选 `否/非特殊化妆品`）。

3. **【铁律 3：🔴 3C 证书商品非必填信用代码与生产厂家名称绝对禁填铁律（严禁无效更新反致平台拦截报错）】**
   - **高危线上事故警钟（危害极大，严禁重犯）**：当商品资质图包含 **3C 证书**（或类目带有 3C 证书槽位 / 3C 认证证书编号属性）时，平台质量审核会对 `3C认证证书编号` 与 `生产者（制造商）统一社会信用代码`、`生产厂家名称` / `生产者名称` 执行强一致性交叉核验。如果为了“把非必填全填满”去强行填写非必填的信用代码（尤其是占位码）或生产厂家名称，**这种更新完全是无效的，非但零收益，反而会把原本正常可售、没有任何报错的商品直接打成质量审核驳回甚至宽限期下架，造成严重的不可售损失！**
   - **代码级绝对禁令（必须 100% 遵守）**：
     1. 凡商品带 3C 证书资质图（含已上传或配置了 3C 证书特殊图槽位）或类目含 3C 认证属性，渠道类目属性中的 **生产者（制造商）统一社会信用代码** 与 **生产厂家名称 / 生产者（制造商）名称 / 生产企业名称 / 生产企业**，**只要不是必填（`isRequired !== 1` / `required !== true`），一律保持留空不填**（不采纳平台推荐、不跨渠道继承、不兜底填充）；
     2. **任何平台、任何商品的非必填“统一社会信用代码”，均严禁写入占位伪造码**；
     3. 仅当上述字段被平台标为**红星必填**（`isRequired === 1`）或商品写前**原本已有真实值**时，才正常填写或原值保留，严禁清空已有真值。

4. **【铁律 4：赠品与礼赠包装全量默认否定契约（规则 35 — 严格作用域防误伤）】**
   - **绝不向消费者承诺任何额外赠品**：仅当属性名称本身明确属于赠品/礼赠类（`提供礼赠包装 / 赠品 / 是否赠送吸管/开瓶器/餐具/杯子 / 是否礼盒装 / 附赠`）时，**强制选定明确否定项（`普通包装 / 无礼袋 / 无赠品 / 不赠送 / 无 / 否`）**；若候选项全部为肯定赠送含义，一律保持留空 `[]` 不选。**严禁**把该规则误套到 `商品类别 / 款式 / 适用餐具材质 / 3C强制认证 / 原装 / 生产企业名称` 等非赠品正常属性上。

5. **【铁律 5：门店自定义隔离、主图/价格/条码/上下架与多规格库存库位原值保护】**
   - **门店自定义隔离铁律（严禁强制改为跟随总部）**：当平台支持门店级自定义信息（如牵牛花 `customizedNameFlag` / `customizedPicFlag`）时，同一主档 SPU/SKU 在不同门店可能拥有独立的商品名称、商品主图、门店分类甚至指代不同品牌/款式的实物商品。**绝对严禁将门店自定义强制改为“跟随总部”（如传 `customizedNameFlag: false` / `customizedPicUrlListFlag: false`），也绝对严禁在总部主档通过全店级联覆盖（如 `field: 'spu_name' / 'picture', coverToStore: 1`）抹平门店自定义**！凡存在门店自定义的门店，必须以门店为单位按其当前自定义信息独立维护；仅未开启自定义的门店继承总部主档。
   - **图片、价格、上下架、类目品牌与多规格原值保护**：
     * **图片原值保护**：100% 保留原有主图、详情图与特殊图；严禁塞入通用“温馨提示/售后说明”占位图（如 `6f244c5f...` / `064b297f...`）或用图库模糊匹配图替换商家实拍主图；
     * **价格零触碰**：非调价任务严禁改动任何价格字段（主档 `sellingPrice`、门店 `storePrice`、`unifiedOnlinePrice`、`channelOnlinePriceList`）；
     * **上下架与渠道状态保护**：严禁将原本已下架（`2`）的商品改为上架（`1`），严禁将已发布渠道置为 `-1` 删除；
     * **禁止跨品类改名/改类目/改品牌规避拦截**：遇到经营资质/禁售/证照拦截时，严禁将类目篡改为“便当盒/保温杯”或将品牌篡改为“海尔”，必须原样保留商品信息并转 `manual_block`；
     * **条码与多规格库位保护**：非条码纠错场景 100% 保留原条形码；修改主档时严禁覆写或清空多规格子 SKU、门店库存与各子规格独立库位。

6. **【铁律 6：全品类本地零成本资质图优先 + 分级付费兜底 + 特殊图跨渠道双向代码级强挂载】**
   - **🟢 第一梯队（本地零成本优先，0 外部费用，禁止默认调用付费外部 AI 生图 API）**：
     - **尺码表（`pictureType: 14`）**继续固定走 [`references/local-size-chart-generation-v1.md`](references/local-size-chart-generation-v1.md)（`scripts/local_size_chart_engine.py`，现网 2 小时终审通过率 **99.6%**）；
     - **配料&营养成分图（`5`）、包装标签图（`3`）、纺织洗唛（`6`）、普通化妆品/农药背签（`8`）、医疗器械注册证（`10`）、嵌入原主图尺寸图（`13`）、主图放大留白与补张**统一优先走 **`scripts/local_qua_image_engine.py`** 本地零成本参数化渲染（现网 2 小时终审通过率 **92.9%～100%**，0 外部 API 费用）；
   - **第二梯队（仅极少数二审退回项兜底付费上游生图）**：仅对儿童化妆品「小金盾」实物包装图及极少数被平台二审明确退回的强质感证照/3C 图，再按 [`references/upstream-image-generation.md`](references/upstream-image-generation.md) 兜底调用上游生图 API；同一 SPU 已有可复用真实图不再构成发起生图的前置门槛，同一 job 按业务键去重避免重复付费。
   - **特殊图（资质图）双向强制对齐锁死在代码层**：写回必须统一走 `scripts/qnh_direct.mjs` 内置 `channel_equivalence_mappings.bidirectional_forced_insertion` 引擎，按**精确 `pictureType`**（如美团 `Type 5 配料&营养成分图` ⇄ 饿了么 `Type 8 背签图`，绝不因饿了么存在旧版 `Type 2` 而跳过 `Type 8`）自动双向补插并同步 `mt_channel_category_property` / `elm_channel_category_property`（`coverToStore: 1`），最后经 `scripts/validate_channel_contracts.py` 与 `scripts/qnh_completion_gate.py` 机器门禁 0 残差放行。

---

## 四、浏览器反风控启动与 Chrome 扩展 RPA 规范

### 1. 浏览器启动四大红线（彻底解决“禁止登录 / 请求异常 121056 / 滑块拦截”）
- 🔴 **红线 1**：绝对严禁添加 `--enable-automation` 参数；
- 🟢 **红线 2**：必须显式添加 `--disable-blink-features=AutomationControlled`；
- 🟢 **红线 3**：优先直接依附（Attach）用户已打开的常规 Chrome 实例，或使用独立持久化 `--user-data-dir` 启动（检查 `9222` ➔ `9223` ➔ `9224` 空闲端口）；
- 🟢 **红线 4**：若浏览器已被受控拉起，必须在加载前注入 `delete Object.getPrototypeOf(navigator).webdriver` 并刷新。
- **快捷启动命令**：`bash scripts/start_test_browser.sh --url "<目标URL>" --cdp-port 9222`。

### 2. Chrome 扩展开发与 SaaS 逆向注入五原则
1. **MAIN World 原生请求**：敏感业务接口必须在 `world: "MAIN"` 页面上下文中发起，严禁从隔离 Content Script 直接 `fetch` 暴露 `Origin: chrome-extension://...` 触发 403；
2. **React Fiber 状态提取**：优先从表格 `<tr>` 的 `__reactFiber$...` 向上回溯读取 `pendingProps.record`，避免纯 DOM 文本截断；
3. **共享仓与门店实体仓感知**：区分普通门店与共享实体仓（如牵牛花 `shareableWarehouseId`、翱象 `merchant/warehouse/listAll` 的 `warehouseCode`）；
4. **SPA 防重挂载**：注入 UI 节点绑定 `dataset.ydInjected = "1"` 防止重复叠加；
5. **CDP 热重载**：通过 CDP 连接存活端口进行无损探测与扩展刷新。

---

## 五、表格交付与不可破坏的共同约束

### 1. 表格交付规范
- 用户仅要求执行并汇报数量时，按实测回读证据简要汇报；用户指定自定义列格式（如指定 5 列修复日志或门店库存库位对比明细表）时，严格按用户当次要求的列结构交付。
- 用户要求标准运营报告时，严格遵循 [统一输出内容合同](references/core/output-contract.md) 与 [Excel 精确 Schema](references/excel-schema-v1.md)（`scripts/operations_workbook_schema.json` 固定 7 张表：`执行汇总`、`SPU清单`、`字段级审计`、`平台不存在`、`最终结构复核`、`问题与策略回灌`、`性能与外部调用统计`）。
- 所有商品 ID、SKU、SPU、条码、店内码一律按文本格式保存，严防科学计数法丢精度；大表落盘强制先写 `.tmp.xlsx` 并经 `zipfile.testzip()` 校验 ZIP 容器零损坏后再原子替换、独立回读确认；导出文件若遇占用锁（`EBUSY`），自动切换备用文件名落盘并提示用户。

### 2. 不可破坏的共同约束
- **保存受理不等于完成**：`HTTP 200`、`success: true` 只是受理；只有平台独立回读（Detail + 列表 `pageV3`/`fetchList`）确认目标字段生效且非目标字段（多规格、价格、库存、库位）无损，才可宣告完成。
- **凭证安全**：Cookie、Token、Authorization、签名串严禁写入交付表格或公开日志。
- **故障与仓库维护按需加载**：遇到 403/429/超时才读取 [调试与阶梯放量](references/debugging-and-rollout.md)；维护或同步本 Skill 仓库时才读取 [仓库治理](references/repository-governance.md)（远端仅保留 `main` 分支，发布前运行 `quick_validate.py` 或全量单元与路由测试）。
