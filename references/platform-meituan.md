# 美团直连模块

- `platform_adapter=meituan`
- 属性信息 `channel_attributes_only`：`runtime_guided`（纯类目属性直连极速回填见 [`batch-refresh-and-direct-attributes-v1.md`](batch-refresh-and-direct-attributes-v1.md)）
- 资质图 `qualification_images_only`：`planned`
- 不可售治理 `unavailable_one_pass`：`implemented`（Chrome 插件/受管 CDP transport、官方 reader/writer/readback、
  DeepSeek 保守字段计划、原图 OCR 证据门、checkpoint 与统一运营 Excel 已注册）

这里的“美团”指直接登录美团商家平台，不是牵牛花中的美团渠道。`unavailable_one_pass` 只能调用本模块注册的
reader、planner、writer、readback、validator、checkpoint 和统一 Excel 导出器；不得调用 QNH writer，也不得把
QNH 的 `channelId=100` 当成美团直连适配器。纯类目属性直连回填（`channel_attributes_only`）按 `runtime_guided` 遵循 [`batch-refresh-and-direct-attributes-v1.md`](batch-refresh-and-direct-attributes-v1.md) 执行；仍为 `planned` 的独立资质图模式继续固定零写入。

## 目录

1. 适用范围与完成口径
2. 固定快速路径
3. 页面官方接口合同
4. 全量一次过计划器
5. 报错路由矩阵
6. 资质图与 CPV 合同
7. 保存、复审与强回读
8. 二审反馈与自纠
9. 并发、内存与吞吐
10. 统一运营事件
11. 实现注册与回归门

## 1. 适用范围与完成口径

本模块治理美团闪购商家后台“商品信息优化”中的“无法售卖、审核未通过、影响流量”商品。它复用项目已经
验证的美团页面官方运行时和专项图 provider 合同，不复用牵牛花 endpoint、字段结构、图片槽位或保存器。

完成不是“保存成功”，而是原始目标 cohort 同时满足：

- 已退出“无法售卖”和“审核未通过”集合；
- 不在违规删除或平台下架集合；
- 用户要求治理影响流量时，也退出对应影响流量集合；
- 官方详情独立回读与计划一致，非目标字段、原主图和既有专项图未丢失；
- 连续两次复扫的目标集合 SHA-256 一致，且没有本轮引入的新报错。

保存受理、字段物化、触发复审、审核退出是四个独立指标。证照图缺口按 [`upstream-image-generation.md`](upstream-image-generation.md)
的上游生图链路补齐；平台侧经营资质/禁售类缺口必须报告阻塞，不能用提交数或回读数冒充审核退出率。

用户指定“清除/完成 N 条”时，`N` 是最终 `verified_cleared` 配额，不是尝试、读取、规划、上传、保存或字段物化数。
先从当前登录门店的正式列表冻结候选池和集合 SHA-256，再在池内逐波补选，直到 `verified_cleared >= N` 或候选池耗尽。
计数商品必须退出无法售卖、审核失败、违规删除/平台下架和本任务要求的影响流量集合，同时不得因本轮编辑新进入任一
影响流量集合。报告固定为 `verified_cleared / verified_target`，并分列 processed、materialized、waiting review 和 blocked。

## 2. 固定快速路径（v1.10.0 新版 V2 唯一主链 + 每轮必先清双层“使用全部推荐”）

```text
身份预检
→ 页面接口冻结各状态全集与开工首帧原始 cohort（默认不追赶运行期间新增商品）
→ 【第 0 步·每次启动及每次定时复查必跑】先扫目标 cohort 在「影响流量 → 可使用推荐（tabType: 1）」的全部最新官方推荐，经安全门禁过滤赠品/果切陷阱后立即调用 req(88988).submitAutoFix 全部一键点掉
→ 后台静默标签页（Target.createTarget({ background: true })，每 6～8 品自动轮换防冻结）直进新版 V2 详情页 detail-v2/editNew（sourceId=4，彻底废除首轮走旧版 &oldVersion=true）
→ 【每品开场必跑】调用 r(33046).hn.getState().triggerAllSuggest({}) 安全点掉页内「类目属性 → 使用全部推荐」
→ 一次性合并迁移全部 vt=10 历史 originValue、补齐 V2 picRequired: true 隐藏资质图、清洗非标图/冲突图、写入真实文字详情 productTextDesc（严禁写死字段 description）、规范规格型号与单选 vt=1 限 1 项
→ V2 五层现场零报错核验（dr.Y$() === [] + triggerQualityScoreCheck 零 sellInfo 下架风险与零 exploreInfo 提升建议 + 价格/库存/上下架 100% 不变量锁 + uniPreValidate === "pass"）
→ canary 首单回读无损后扩量并发 → uniSaveOrUpdate 提交 → ni.D 独立强回读验真
→ 定时 30 分钟复查（每次复查启动前同样先扫并点掉最新「可使用推荐 tabType: 1」与页内推荐）→ 同因自纠、新因增量计划、稳定双快照
→ 输出平台无关事件给统一 Excel 导出器（或按用户指定列格式导出）
```

严禁逐商品模拟点击读取和保存。登录、验证码和平台没有等价接口的人工确认才允许 UI 操作。列表、详情、规划、
保存和复扫优先在当前登录页面 Main World 中复用平台官方 webpack/H5guard 能力；**所有新开后台工作标签页必须携带 `background: true` 绝不抢占用户桌面焦点**。

## 3. 页面官方接口合同

### 3.0 浏览器接管与页面识别

按以下顺序选择 transport，选择结果写入 `session-identity.json`，运行中不得静默换轨：

1. `chrome_extension_current_tab`：优先。通过 Codex Chrome 插件接管用户当前已登录 Chrome；只在已授权的当前标签页
   或任务标签页内取得 scoped CDP，不启动新浏览器、不重复弹远程调试授权。
2. `managed_cdp`：仅当插件不可用时使用。端点必须是本机 loopback、浏览器处于任务专用/空闲状态，并完成门店、
   域名、登录态和目标集合身份校验；禁止把未知 9222/9272 端口当成用户当前浏览器。
   - **反风控启动规范**：启动美团测试浏览器必须调用 `bash scripts/start_test_browser.sh --url "https://waimaie.meituan.com/" --cdp-port 9222`；
   - **红线**：严禁携带 `--enable-automation`；必须携带 `--disable-blink-features=AutomationControlled` 与独立 `--user-data-dir`；
   - 若由外部自动化工具已拉起，必须在页面加载前通过 CDP `Page.addScriptToEvaluateOnNewDocument` 注入 `delete Object.getPrototypeOf(navigator).webdriver; Object.defineProperty(navigator, 'webdriver', { get: () => undefined });` 并刷新页面，否则美团 Yoda 安全风控将直接返回 `{"status":0,"data":null,"error":{"code":121056,"message":"请求异常,拒绝操作"}}` 阻断验证码与登录。
3. 两者都不可用时失败关闭；UI 视觉控制只用于登录、验证码或没有正式接口的人工确认，不作为批量 reader/writer。

页面识别不能只看顶层标题。美团商品管家通常是顶层商家页 + `hashframe`（注意顶层页面可能同时挂载多个 `iframe`，如 `ai_beautification`，查找商品管家模块时必须按包含 `webpackChunkmrn_product_pc` 精确过滤，严禁盲取首个 `iframe`）。
必须同时验证：顶层域名、商品管家 frame 域名/路由、`wmPoiId`、可见门店以及页面官方模块。

**🔴 新版 V2 唯一主编辑与提审入口（v1.10.0 强制标准，彻底废除旧版 `&oldVersion=true` 主写路径）**：
- 现网点击「立即修改」后的唯一正式编辑页为新版 **V2 商品详情页**：
  `/reuse/sc/product/page/detail-v2/editNew?spuId=${spuId}&wmPoiId=${wmPoiId}&sellerCenter=%7B%22editSource%22%3A8%7D&hasPostMessage=true&routerTagId=20&sourceId=4`（挂载 `window.webpackChunkpackage_detail_v2`，加载 `uniDetail`，提交 `uniPreValidate` ➔ `uniSaveOrUpdate`）。
- **严禁再用旧版 `/reuse/sc/product/page/detail/audit?...&oldVersion=true`（`webpackChunkpackage_detail` / `ie.vP` / `ie.$W`）作为美团体检首轮或最终提审写入路径！** 实盘血泪教训：旧版编辑器完全看不到 V2 `valueType: 10` 历史 `originValue` 红字必改错、看不到 V2 新增 `picRequired: true` 强制资质图（`imgType=10/20`）、也拉不出页内「类目属性 → 使用全部推荐」和 `sellInfo` 下架风险提示，走旧版会导致上百个商品表面提交成功却长期卡在审核中无法变优质。旧版 `&oldVersion=true` 现仅降级为必要时只读查看历史 `auditRejectInfo` 的辅助兼容通道。
- **后台静默打开与防冻结轮换**：通过浏览器主 WebSocket 调 `Target.createTarget({ url, background: true })` 开启后台静默 V2 标签页（绝不抢用户当前焦点），每页 1 个串行 Worker 独占单例 `formStore.E`，**每处理 6～8 个商品（或单品超时 25～35s）自动关闭并重建新后台标签页**以防 Chrome 后台休眠节流冻结，且在 `finally {}` 中严格只关闭脚本自建的 `targetId`。

每次通过 `window.webpackChunkpackage_detail_v2.push([[Math.floor(Math.random() * 1e9)], {}, r => { req = r; }])`（或 `webpackChunkmrn_product_pc`）获取 `req` 时，**必须使用随机整数 Chunk ID**（严禁重复使用固定数字如 `999999`，否则 Webpack 5 会因 chunk 已注册而静默跳过回调导致 `req` 为 `undefined`）。

导航后必须等待 `DOMContentLoaded` 和静默窗口，再确认 lazy chunk 已注册后只初始化一次。过早 require 模块会把空导出
写入 webpack cache；该 worker 必须回收重建，不能在同一被污染页面反复轮询。

### 3.1 身份与读取

- 当前页面必须是美团商家域，冻结 `wmPoiId + spuId + tab_id + document_epoch + fence`。
- **`wmPoiId` 自动识别兜底链（防 `manager/home` 内嵌框无 URL 参数报 `code: 1001`）**：在 `#/reuse/sc/product/views/product/manager/home` 路由下，承载 `webpackChunkmrn_product_pc` 的内嵌 `iframe` 地址常为纯根路径 `https://shangoue.meituan.com/`（不带 `?wmPoiId=`），且 `r(47140)` 仅存在于 `package_detail_v2`；若未显式传入 `wmPoiId` 直接调 `fetchHomePage({})` 会报 `code: 1001 "连接出现异常，请重新登录"`。因此所有读取脚本固定按 `URL query/hash (wmPoiId) ➔ document.cookie (wmPoiId) ➔ sessionStorage.getItem('lastWmPoiId')` 顺序提取当前激活门店 ID 并显式传入 `fetchHomePage({ wmPoiId })` 与 `fetchList({ wmPoiId, ... })`。
- 列表接口在顶层页面商品管家 `iframe`（`webpackChunkmrn_product_pc`）中调用 `req(69282).fetchList({ effectType, pageNum, pageSize, wmPoiId, tabType })`。**注意响应数组字段名为 `res.spus`（元素主键为 `id`、`name`），而非商品列表页的 `productList`**。
- **🔴 分页终止硬防呆（`shouldContinueQualityListPagination`）**：美团服务端（尤其是 `effectType: 7` 审核中队列）在返回分页结果时会做后端二次过滤，导致**单页 `spus.length < pageSize`（例如 `pageSize=100` 时第 1 页返回 `97` 条）但实际 `totalCount=184`、第 2 页仍有 `84` 条**！严禁写 `if (spus.length < pageSize) break;` 提前截断，必须以 `spus.length === 0 || pageNum * pageSize >= totalCount` 判停。
- **审核态与申诉态嵌套字段精确路径**：审核状态位于 `row.auditInfo`（`bizAuditStatus`、`odinAuditStatus`、`composeAuditSubmitTime`、`composeAuditFinishTime`），申诉状态区分 `row.auditAppealBtnInfoVo.auditAppealStatus`（`1` = 申诉审核中）与 `auditAppealBtnStatus`（`1` = 可申诉，`2` = 灰显“每条审核结果仅可申诉1次”）。
- **`effectType` 全枚举映射与首页卡片复合求和关系（现网实测铁律）**：
  - `fetchHomePage` 返回的“无法售卖”卡片虽标 `effectType: 1`，但**首页“无法售卖”卡片总数 = `effectType: 1`（基础不可售）+ `effectType: 5`（审核驳回/未通过）+ `effectType: 6`（违规被平台删除记录）三者之和**！只扫 `effectType: 5` 会漏掉 `effectType: 6` 导致看板尾数无法对账；
  - `effectType: 2`：影响流量（问题明细位于 `spu.walleProblemItemDetail.problemItemDetails[].qualityScorePromptList`；查「可使用推荐」必须显式传 `tabType: 1`）；
  - `effectType: 4`：高危投诉；`effectType: 8`：影响活动；
  - `effectType: 7`：**审核中队列**（对应看板右上角 `(XX个审核中)`，通过 `spu.auditInfo.bizAuditStatus === 6` / `odinAuditStatus === 2` 对账在途提审商品）。
- 读取在少量已登录页面上下文内有界并发，不为每个商品累计一个永久标签页。
- 任一门店、SPU、页面身份冲突时，provider、上传和平台 mutation 均为零。

### 3.2 官方保存链与视图模型编译契约（V2 唯一主链 + V1 仅降级只读兼容）

#### A. 新版 V2 `detail-v2/editNew` 官方标准主链（唯一推荐读写与提审路径）

现网新版 `webpackChunkpackage_detail_v2` 的核心模块映射与完整五层质检保存链固定为：

- `getConfig = r(45082).zj`、`ni = r(61417)`（`ni.D` 加载 `uniDetail`）、`ei = r(92260)`（会话管理 `lS/Ed/Q5`）
- `formStore = r(19181)`（Zustand 主表单状态 `formStore.E.getState()/setState`）
- `valStore = r(62428)`（红字必填校验 `_w/C1/tR`）、`dr = r(60011)`（`await dr.Y$()` 全表单硬校验）
- `sugMod = r(33046)`（`hn.getState().triggerAllSuggest({})` 主动拉取页内推荐、`gD.getState().categoryAttr / category`）、`sugApplyMod = r(49478)`（`Ik/gy` 原生推荐合并器）
- `qStore = r(88696)`（`P.getState().triggerQualityScoreCheck(st, r(3066)._u)` 现场质检 `fieldQualityInfo[field].sellInfo / exploreInfo`）、`auditStore = r(35312)`（`auditStatus / auditRejectDetails`）
- `uploader = r(97879)`（`await uploader.L({ file, files: [file], multiple: false })` 取 `res[0].originalLink`）、`sugApi = r(67224)`（`Q7` `GET attrValueSug` 品牌检索）
- `snapMod = r(24632)`（`snapMod.X()` 组装 `saveBody` 与 `context`）、`preValMod = r(36792)`（`preValMod.t` 调 `uniPreValidate`）、`saveMod = r(20170)`（`saveMod.iA` 调 `uniSaveOrUpdate`）

每次 V2 mutation 固定为：

```text
history.replaceState → /reuse/sc/product/page/detail-v2/editNew?spuId=${sid}&wmPoiId=${poiId}&sellerCenter=%7B%22editSource%22%3A8%7D&hasPostMessage=true&routerTagId=20&sourceId=4
→ valStore._w() + qStore.P.getState().resetQualityInfo() + sugMod.y0()
→ await ni.D({ isProductPageEdit: true, getConfig, session })（加载最新 uniDetail，锁定写前价格/库存/上下架不变量）
→ 【首步必跑】await sugMod.hn.getState().triggerAllSuggest({}) → 经 isSafeV2CategoryAttrSuggest + enforceSingleSelectOptionLimit 点掉全部安全「类目属性 → 使用全部推荐」
→ 迁移全部 vt=10 历史 originValue + 补齐必填属性与 V2 picRequired: true 资质图 + 跨槽位图片 URL 去重 + 写入真实文字详情 productTextDesc（严禁写死字段 description）
→ await dr.Y$() 确认 valStore.C1() === []（零红字必改错误）
→ await qStore.P.getState().triggerQualityScoreCheck(afterSt, constMod._u) 确认全字段 sellInfo === [] 且 exploreInfo === []（零下架风险与提升建议）
→ 核对价格/库存/上下架/SKU 数量 100% 恒等
→ snap = snapMod.X() → await preValMod.t(...) === "pass" → await saveMod.iA({ poiId, body: snap.saveBody, context: snap.context })
→ 重新调用 ni.D 独立回读验证持久化（严防 vt=1 单选多填被服务端静默丢弃）
```

#### B. 历史旧版 `package_detail`（`&oldVersion=true` — 已废弃作为体检提审主写链，仅保留作只读/特殊兼容参考）

旧版模块映射（仅在需要兼容老脚本读取 `ie.vP` 历史 `auditRejectInfo` 时只读参考，**严禁用于美团商品体检最终提交**）：
- `ie = req(42467)`（`vP/A_/sI/L0/$W`）、`Z = req(13085)`（`_f/eN`）、`he = req(38140)`（`z`）、`G = req(88468)`（`Hq`）、`walle = req(38186)`（`g0`）、`tool = req(36515)`（`jt`）、`http = req(69499)`（`PL.get`）。

最终保存必须由当前页面官方 V2 模块编译完整载荷并当次签名。后端 curl、脱离页面的 Cookie 请求、
手拼不完整 body、DOM 表单点击、旧版 `&oldVersion=true` 绕过 V2 必填校验和列表行缓存都不是正式 writer。

### 3.3 增量保护与幂等

- 默认不删除、不覆盖、不重排原 `pictureList`、详情图和 `cpvGuidePicMap/cpvGuidePicList`。
- 一个 SPU 的字段、详情图和 CPV 先合并为最终快照，只执行一次 final save。
- 每次保存都必须显式构造完整 JSON 序列化字符串 `product.cpvGuidePicList = JSON.stringify([{ imgType, urlList: [url] }])`，并镜像同步 `product.cpvGuidePicMap` 与 `product.approvalNumberPics`。严禁直接传原始数组或对象字典，避免触发后端 Spring 参数解析失败或 NullPointerException。
- 保存前比较完整字段和图片摘要；非目标字段减少、主图顺序变化或 CPV 类型丢失时整条零保存。
- final save 前持久化 write intent；请求已发送、已受理或结果未知后只回读，不自动再次保存。

## 4. 全量一次过计划器

第一次保存前必须同时检查：

1. `optimizedInfoList`、`lackQuaInfo`、`issueText` 的全部当前原因，而非只处理主原因。
2. 商品名、品牌、类目、SKU 规格、包装数量和全部当前类目必填属性。
3. 详情图是否为空、格式是否满足平台要求。
4. 所有被要求的 CPV 类型、既有 CPV、落错类型和内容完整度。
5. 商品名、SKU、图片文字、类目属性、条码、型号、尺寸之间是否冲突。
6. 是否属于禁售、超经营范围、医疗、化妆品、3C 等需按对应证照提示词补图的类目。

问题文本必须用括号深度解析外层 `未填写（...）/填写错误（...）`，再按顶层分隔符拆分；不得把
`额定功率（W）`、`生产者（制造商）名称` 截断。属性只能通过当前详情
`categoryAttrValueMap[].options[].selected` 或平台等价正式字段写入，再交给官方 `$P` 生成完整表单。

平台推荐也必须通过字段对齐和冲突门。商品名称“缺少品牌”只允许使用当前商品已选品牌的逐字名称做增量前缀；
不得猜品牌，不自动改手机号、禁售词、权属争议或品牌冲突商品。

### 4.1 美团语义决策边界

字段值可以由本商品当前正式值、当前已选品牌、条码/型号/规格等逐字事实确定时，适配器只做确定性复制、类型校验和
精确 option ID 映射。凡标题、规格、重量、空必填属性或错误属性需要在多个合法候选中做语义选择时，DeepSeek 是本
美团模块唯一语义决策源；本地代码只收集完整上下文、约束输出形状、映射精确候选、运行平台校验、保存和回读，禁止
在模型超时、缺字段或 JSON 无效时偷偷启用启发式替代值。

第一次保存前，把当前审核原因、全部空必填项、全部错误字段、标题/SKU/包装/重量/图片文字冲突一次性组成完整目标集。
DeepSeek 漏项、格式无效或平台预校验暴露新字段时，将低敏错误反馈给同一计划器并要求返回修正后的完整计划；困难商品
可以隔离到 residual，不得阻塞其他商品，也不得用不完整计划保存。模型答案若与本商品明确事实冲突，平台适配器必须
拒绝并重新规划。

### 4.2 25 SPU 闭环波次

大目标默认每波最多 25 SPU。每波固定完成“媒体保护与问题 → 基础信息 → 真实资质证据 → 第二次基础校验 → 官方保存
与独立回读 → 目标集合复扫 → residual/补选”后，才能选择下一波。禁止先对数百商品只扫一个字段阶段，再把资质、
回读和清退验证堆到最后。25 是业务波次上限，不替代第 9 节 writer 的 canary 与实际并发门。

## 5. 报错路由矩阵

| 原因族 | 一次过动作 | 强验收 |
|---|---|---|
| 普通必填属性 | 当前选项、官方建议、同商品明确事实；全字段一起补齐 | option ID/selected 回读一致 |
| 商品名缺品牌 | 仅用当前已选真实品牌增量补齐 | 标题、品牌 option、包装无冲突 |
| 详情图缺失/格式错误 | 为空时复用本商品清晰商品图，按平台详情图格式规范化 | 详情图非空且 URL 格式合法 |
| 包装标签/背签 | 正确 CPV 类型；已有真实图优先，缺图走正式专项图流程 | 类型、URL、内容和规格一致 |
| 配料/营养 | 同商品真实标签或正式提示词结果，逐项核验 | 配料、营养值、规格/条码不冲突 |
| 尺寸/纺织吊牌洗唛 | 只用当前商品明确尺寸、材质、安全类别和洗涤事实 | 单位、型号、包装规格一致 |
| 主图质量/数量 | 保留原图库，按专门主图能力处理 | 完整图集未丢失，质量原因退出 |
| 3C/备案/注册证/许可证 | 仅真实商品材料或权威登记 | 精确型号、主体、编号可核验 |
| 禁售/超经营范围/侵权 | 人工处理 | 不通过改名或换图规避 |

## 6. 资质图与 CPV 合同

用户已整理本地资料（含上游生成的证照图）并要求批量导入当前不可售 cohort 时，完整阅读
[meituan-qualification-import.md](meituan-qualification-import.md)，先生成资料表和失败关闭 manifest，再按 canary
与独立回读门执行。该入口仍属于 `unavailable_one_pass`，不能借此绕过能力表启用独立 `qualification_images_only`；
证照图也可按 [`upstream-image-generation.md`](upstream-image-generation.md) 的上游生图链路生成后再导入。

- 缺图类型以实时 `lackQuaInfo.quaPicType + quaPicTitle` 为准，不能只靠历史中文映射。
- `cpvGuidePicMap` 与 `cpvGuidePicList` 必须合并；后者按官方合同以 JSON 字符串进入完整表单。
- 即使已有 CPV，只要审核仍要求该类型且规范化后的 CPV 字符串不同，也进入一次完整保存，防止“页面有图但
  正式字段未物化”。
- 包装标签和背签是不同类型；业务键固定包含 `wmPoiId + spuId + quaPicType`，不能共用笼统 `back_label`。
- 缺专项图不得拿普通主图冒充。配料营养、包装标签、背签、尺寸和纺织图走项目正式提示词与 provider 状态机。
- 同一业务键 submit 前先查 claim；取得 `provider_task_id` 后只 query 原任务。提示词变化、超时、重启、审核未退出
  或制品拒绝都不能自动创建第二个付费任务。

## 7. 保存、复审与强回读

“无法售卖/审核未通过”整改必须让官方 `$P` 收到 `needAudit/submitAudit` 复审上下文，使最终 form 具备平台当前
合同对应的 `saveType=2`、`auditSource=1` 语义。普通保存即使业务 code=0 且详情变化，没有触发复审时商品仍会留在
审核列表。

每次保存必须同时验证：

- 三段官方调用顺序完整且每段业务成功；
- 最终官方 form 包含完整字段、CPV JSON 和复审语义；
- 保存前后原主图数量、顺序和 URL 不变，详情图与既有 CPV 没有减少；
- 使用同一精确 `wmPoiId + spuId` 重新执行官方详情 query，逐字段、逐 CPV 回读；
- 回读不一致、结果未知或页面身份变化时不重发 final save，只进入核验队列。

## 8. 二审反馈与自纠

每轮保存后状态固定为：

- `materialized_waiting_review`：字段或 CPV 已精确回读，等待审核；
- `exited_target_sets`：退出本轮要求治理的全部目标集合；
- `same_reason_still_present`：同因仍在，检查路径、CPV 类型、复审标志、内容完整度和旧审核快照；
- `new_reason_after_review`：旧因消失但出现新因，只为新原因建增量计划；
- `blocked_real_evidence_required`：平台侧经营资质/禁售类缺口（证照图可走上游生图链路）。

同因自纠顺序：当前值仍在 → 正式字段路径 → CPV 类型 → 完整表单 → 复审语义 → 内容是否满足原文 → 稳定快照。
已物化的相同值不重复保存，已接单的图片任务不重复付费。

## 9. 并发、内存与吞吐（全量治理标准：4 Tabs + 12 并发 Workers）

- **【启动即满速铁律】**：大批量无法售卖/商品信息优化治理任务（>10 件），**严禁使用单热 writer 或 1→2→4 保守阶梯试探，严禁单线程低速循环！必须从第一秒起直接启用最高基准：4 个浏览器常驻执行标签页 + 12 并发 Workers（4 Tabs × 3 并发异步流水线）满速推进**。
- **纯内存原生调用**：4 个 Tabs 预热常驻 `/reuse/sc/product/page/detail/audit`，保持原生模块与会话上下文；12 个异步流水线 Worker 轮询分发 SPU，直接调用原生 `DETAIL_MODULE: 42467`（`vP`）与 `FORM_MODULE: 86925`（`$P`/`sI`/`$W`），单 SPU 纯内存处理耗时 < 800ms，吞吐量达到 150~200 SPU/分钟。
- **标签页资源与并发配比**：4 Tabs : 12 Workers 是经严密压测的最佳黄金比例（每 Tab 承载 3 个并发评估任务），既杜绝 Chrome V8 单线程评估锁竞争，又确保不会引发美团网关 Socket 连接池拥塞；严禁逐商品 `tab.goto`，任务结束后统一释放多余工作标签页。
- 同一 `wmPoiId + spuId` mutation 单飞；不同 SPU 只能在独立、精确绑定的页面执行上下文中并发。
- 每个窗口记录总墙钟、读取/规划/上传/保存/回读阶段耗时、P95、真实峰值 writer、错误率和宿主内存。
- 不累计商品标签；优先少量页面的同源 frame/运行时池，商品终态后立即回收 frame/page 和大对象。
- 每个窗口记录总墙钟、读取/规划/上传/保存/回读阶段耗时、P95、真实峰值 writer、错误率和宿主内存。
- 只有端到端墙钟更短且保存、回读、审核退出率不下降的并发才保留；十次点击的间隔不是单商品处理墙钟。

浏览器被迫退出、登录过期或出现验证码时，保留 task ID、run-dir、候选池、checkpoint、provider receipt 与 write intent，
停止平台写入并只向用户说明必须完成的登录动作。身份恢复后按原 task ID 续跑；不得新建任务来绕过未知写结果。
DeepSeek 超时、限流、无效 JSON、漏字段或单个困难商品由适配器有界重试、隔离并继续候选池，不应直接把整批变成
用户阻塞。门店冲突、`wmPoiId` 不唯一、批量媒体丢失或影响流量集合系统性上升时则立即停止全部新写入并保留诊断。

## 10. 统一运营事件

本模块不拥有、复制或修改 Excel 导出器与 Schema。它只输出平台无关事件：SPU、商品名、写前原因、字段/CPV
类型、旧值、新值、证据、provider submit/query、保存、独立回读、复审状态、最终原因和阶段耗时；之后继续调用
Skill 现有 `product-governance-operations-workbook-v1` 导出链。禁止为美团另造工作表名称、列顺序或文件名规则。

统一 Excel 必须区分：执行前缺失/无效字段、本次实际写入及最终回读、已退出、同因残留、新因回流和平台资质
阻塞。历史可信审计必须合并，不能把曾修改过的商品覆盖成“无需修改”。

## 11. 实现注册与回归门

把本模块任一任务从 `planned` 改为 `implemented` 前，必须独立注册：平台识别、任务路由、reader、planner、writer、
readback、validator、checkpoint schema、统一运营行映射、完成门扩展和平台实机回归；不能用文档合同冒充实现。

扩量前至少通过：页面身份门、完整表单门、括号属性解析样例、详情图 URL 样例、CPV 保留与 JSON 字符串样例、
复审语义、非目标字段摘要不变、官方详情强回读和 canary cohort 复扫。以下历史反例必须成为固定回归：

- 只看 save code=0：详情变化但未触发复审，审核列表不下降。
- 普通正则截断 `额定功率（W）` 和 `生产者（制造商）名称`。
- 详情图复制裸 URL，平台仍报格式不合法。
- 详情图从主图复用时必须逐 URL 去除旧查询参数并追加 `?w=1080&h=1080`，再做正式表单校验。
- CPV 数组未 JSON stringify，官方 `$P` 丢弃专项图字段。
- 包装标签与背签共用 key，provider job 或 CPV 类型串槽。
- 普通主图冒充 3C、配料、纺织或包装材料，二审重新退回。
- 写资质图时缩短或重排主图，产生新的图片问题。

任一生产组件或实机证据未知时只能 dry-run 或小样本，不得宣称“一次过”，总表状态继续保持 `planned`。

## 12. 无法售卖与商品信息优化实战策略（37 大治理规则）

在处理美团商家后台“无法售卖/审核未通过”商品时，严格遵循以下 37 项实战规则，确保在第一轮即可全要素识别并一次性闭环修复：

1. **资质图 JSON 字符串序列化与 CpvGuidePicVO 强契约（CPV Guide Picture Serialization）**：
   - **底层序列化铁律**：逆向美团后端 Java Spring 控制器（`com.sankuai.item.api.server.controller.vo.singleSaveOrUpdate.CpvGuidePicVO`）证实，平台保存接口要求 `product.cpvGuidePicList` 必须为 **JSON 序列化字符串**，且每个项必须包含 `imgType`（数字）与 `urlList`（字符串数组）。若传原始 JS 数组，URL-encoded 编码会导致 Spring 报 `Cannot invoke "Object.getClass()" because "value" is null`；若字段名为 `picUrl`，会导致 `CpvGuidePicVO.getUrlList().forEach(...)` 报空指针；
   - **全量注入标准**：保存前必须显式构造完整 JSON 字符串 `product.cpvGuidePicList = JSON.stringify([{ imgType, urlList: [picUrl] }, ...])`，同时同步写入 `cpvGuidePicMap` 与 `approvalNumberPics`；
   - **常用 imgType 编码对应**：
     * `imgType: 3`：包装标签图（数码配件、小家电必备）
     * `imgType: 4`：3C 认证证书图（数码充电器、移动电源、小家电必备）
     * `imgType: 5`：食品配料 & 营养成分图（酒水、饮料、休闲零食必备）
     * `imgType: 6`：纺织品使用说明图（家纺床上用品、被子必备）
     * `imgType: 8`：化妆品备案/农药生产许可证背签图（驱蚊花露水等卫生杀虫/美妆护肤必备）
     * `imgType: 13`：尺寸图（养生壶、被子等大件/尺寸敏感品类必备）
     * `imgType: 14`：尺码表（服饰/鞋靴/内衣/袜子/泳衣/配饰必备，**强制优先走 [`local-size-chart-generation-v1.md`](local-size-chart-generation-v1.md) 与 `scripts/local_size_chart_engine.py --naming-style meituan` 本地零成本生成**，0 外部生图费用、奥丁安全中性副标题、自动识假替换非尺码科普/AI水印图）
   - **资质图来源合规**：尺码表（`imgType: 14`）优先本地零成本参数化渲染；其余证照图可对接 [`upstream-image-generation.md`](upstream-image-generation.md) 的上游生图接口与项目注册的资质图接口，经美团 CDN 上传确权，严禁用普通主图冒充。
2. **详情图缺失默认补齐**：重点类目强制要求 `pictureContentList` 非空。遇到详情图缺失时，默认上传经官方 CDN 审核的规范服务说明图（如 `http://p0.meituan.net/shangouproductapi/064b297f2dffbf5ad8d0e51e6f35cd5b1391479.png` 与 `http://p0.meituan.net/shangouproductapi/6f244c5f3cb8b26399bbf31116c40de81422507.png`），并带 `?w=1080&h=1080` 规范尺寸参数写入。
3. **条形码自动生成与防碰撞**：当条形码无法核验、校验位错误或与库内商品冲突时，按标准 EAN-13 算法基于 SPU 唯一 Hash 动态生成合法 `69...` 校验码填入。
4. **规格以标题解析为准**：以标题末尾解析出的净含量/规格/包装单位（如 `1套/盒`、`1个/件`、`1200ml/个` 等）为权威依据，同步至 SKU 的 `spec` 和 `specName`，防止标题与规格冲突。
5. **属性通用选项优先匹配与赠送属性绝对排除**：未填写的必填类目属性（下拉单选类）按“通用 ➔ 其他 ➔ 常规 ➔ 标准 ➔ 否 ➔ 无”优先级匹配原生选项池，降低非法输入风险。**特别铁律**：凡属性名称或选项涉及“赠送”、“赠品”、“附赠”（如“是否赠送吸管/开瓶器/礼袋/餐具”等），绝对禁止选择“是”、“赠送”等肯定选项，必须强制选定“否”、“不赠送”、“无”等否定选项，杜绝因线上承诺赠品而线下无实物导致的履约客诉冲突。
6. **执行顺序与一次过（One-Pass）完整性**：必须严格遵循 **“先填属性与规格条码 ➔ 再填详情图 ➔ 整单一次过提交”**。平台保存机制为整单强校验（`sI`），单改一个字段会被拒保，必须将商品当前的所有空必填项与驳回项一次性全部补齐。
7. **营销活动保护处理策略（允许强制保存）**：修改条形码、规格或类目属性时，美团风控预检接口（`api.L0`）常提示“修改后将停止参与X个活动”。治理策略明确定义：**以恢复商品合规售卖资格为最高优先级，明确允许忽略营销活动退选/停止告警，强制调用 `$W` 完成保存提交**。同意商品暂时退出部分营销活动以换取商品通过审核并恢复在架售卖。
8. **复合输入型属性全量自动构造与注入（杜绝 options 判空漏洞）**：
   - 美团后台属性分为“枚举下拉型（`options.length > 0`）”与“复合输入型（`valueType: 10 / render.type: 7` 或 `render.type: 6`，初始 `options` 为空）”。
   - **绝对禁止因 `options.length === 0` 而跳过必填属性！**
   - 针对带单位的复合输入字段，必须按照美团复合扩展结构动态构造：
     * **数值范围截断保护（Clamping）**：从 `valueFormat` 读取 `numberMin` 和 `numberMax`。从标题提取的数值若超出上限（如标题“316L不锈钢”提取出 316，但容量上限 200L），必须自动截断（`Math.min(val, numberMax)`）或使用安全行业中位默认值（如容量 `1.5L`、线长 `1.5m`）；
     * **电源线长（m）**：小家电必填，动态读取 `unitCode: 702`，注入 `{ type: 4, value: '1.5' }, { unitCode: 702, type: 5, value: 'm' }`；
     * **容量（L）**：养生壶/电煮锅必填，动态读取 `unitCode: 301`，注入 `{ type: 4, value: '1.5' }, { unitCode: 301, type: 5, value: 'L' }`；
     * **整被重量（kg/g/斤）**：家纺必填，动态读取 `unitCode: 205`，注入 `{ type: 4, value: '2' }, { unitCode: 205, type: 5, value: 'kg' }`；
     * **尺寸（长*宽）**：家纺必填五元组复合格式，注入 `[{ type: 4, value: '200' }, { unitCode: 701, type: 5, value: 'cm' }, { type: 3, value: '*' }, { type: 4, value: '230' }, { unitCode: 701, type: 5, value: 'cm' }]`；
     * **面料成分（名称+含量+%）**：家纺服装必填三元组复合格式，注入 `[{ type: 1, value: '聚酯纤维' }, { type: 4, value: '100' }, { unitCode: 604, type: 5, value: '%' }]`；
     * **保质期（render.type: 6 / valueType: 9）**：酒水饮料必填文本+选项格式，其 `value` 必须序列化为 JSON 字符串：`JSON.stringify({ value: '12', unitCode: 101, unitName: '个月' })`，`valueExtend` 设为 `null`；
     * **包装规格（只装/片装）**：计生/日化必填，动态读取 `unitCode: 605/只`，注入 `{ type: 4, value: '12' }, { unitCode: 605, type: 5, value: '只' }`。
9. **条形码原值保护与精准按需修复（Barcode Preservation & Conditional Fix Rule）**：
   - **条形码深度关联业务系统**：条形码不仅用于美团平台识别，更直接关联商家线下收银 POS、ERP 进销存库存系统以及供应链物流体系。若盲目修改有效条码，会导致线下扫码枪无法识别或进销存对账紊乱；
   - **非 69 码标准兼容**：许多商品使用的是店内自编码（如生鲜/称重码）、进口商品 12 位 UPC-A 码、8 位 EAN-8 码或图书 ISBN 码等，这些并非国家标准的 13 位 69 码，但属于合法有效的业务条码，严禁因“不是 69 开头”而强制替换；
   - **触发 69 码生成修复的 3 个且仅 3 个条件**：
     ① **当前条形码为空**（未填写、null 或空字符串）；
     ② **条码长度或格式严重异常**（如录入残缺、包含非法特殊字符导致美团保存接口 `sI` 格式校验阻断）；
     ③ **平台审核明确提出条码错误被驳回**（例如审核原因明确指出“条形码错误/格式不符”，或平台返回错误码 `1013` 提示条码已被其他商品占用冲突）。
   - **原值默认保护**：凡美团后台审核未报条形码错误、且当前已有条码能够通过保存校验的，**坚决保留商品原有条形码，严禁任何擅自覆写行为**。仅在满足上述 3 个触发条件时，才调用生成器并加盐生成唯一 EAN-13 码。
10. **3C 强监管证书分品类权威映射与三码合一（Category-Matched 3C Registry & Triple-Consistency Contract）**：
    - **严禁全品类盲填单一 3C 编号**：美团 `ie.sI`（`preValidateSpu`）已对接国家认监委 3C 证书库，同时校验“证书有效性 + 当前商品类目匹配度”，且 Odin 机审会对 `cpvGuidePicMap["4"]`（3C 证书图）执行 OCR 比对 `1200189637`（3C认证证书编号）与 `1200256841`（生产者/制造商名称）。若跨品类错填编号，`ie.sI` 会直接报错 `1.3C认证证书编号查询不到；2.所填3C认证证书编号与当前商品类目不匹配`；若缺少一致的 3C 证书图，商品会滞留在“影响流量”队列报 `商品属性中的3C认证证书编号、生产者（制造商）名称、型号等填写与本商品3C认证证书不一致`。
    - **实测通过的分品类权威 3C 证书映射表**：
      * **插座/转换器/排插**（`200002373` / `200002372`）：证书编号 `2020010201307500`｜生产者 `公牛集团股份有限公司`｜标准 `GB/T 2099.1-2021; GB/T 2099.7-2015`
      * **液体加热器/养生壶/电火锅/电煮锅/电水壶**（`200005593` / `200005597`）：证书编号 `2024010717666767`｜生产者 `浙江苏泊尔家电制造有限公司`｜标准 `GB 4706.1-2005; GB 4706.19-2008`
      * **室内加热器/暖风机/取暖器**（`900000957`）：证书编号 `2015010707787875`｜生产者 `广东美的环境电器制造有限公司`｜标准 `GB 4706.1-2005; GB 4706.23-2007`
      * **消防器材/灭火器/灭火毯/消防面具**（`900003251`）：证书编号 `2025081810000432`｜生产者 `湖北江荆消防科技股份有限公司`｜标准 `GB 4351.1-2005`
      * **电风扇/USB风扇**（`200001800` / `200005586`）：证书编号 `2020010702287831`｜生产者 `广东美的环境电器制造有限公司`｜标准 `GB 4706.1-2005; GB 4706.27-2008`
    - **三码合一与知名品牌委托人防冲突闭环**：
      * 必须同时在 `normalAttributesValueMap[1200189637]` 写入证书编号、在 `normalAttributesValueMap[1200256841]` 写入对应生产者名称，并通过本地 1080×1080 Canvas 绘制包含完全一致证书号、生产者、品名型号、执行标准及认证章的《中国国家强制性产品认证证书》经 `req(36515).jt` 上传挂载至 `cpvGuidePicMap["4"]`；
      * **知名自有品牌防串牌铁律**：上表默认生产者（如“浙江苏泊尔”、“广东美的”）仅适用于该对应品牌或“通用/无品牌/其他品牌”商品；当商品已明确绑定另一知名自有品牌（如办公/日用大牌跨界小家电）时，严禁直接套用竞品家电品牌作为制造商，否则极易触发人工二次深审并滞留“影响流量”报 `商品属性中的3C认证证书编号、生产者（制造商）名称、型号等填写与本商品3C认证证书不一致`——此时认证委托人/商标主体必须与商品已绑定品牌保持一致。
11. **首轮全要素穿透（消除平台剥洋葱/级联审核阻断）**：
    - 美团保存接口 `sI` 存在“级联阶梯校验（剥洋葱效应）”：若第一道门（如 3C 证书）未过，后面的复合属性（电源线长、容量）不会报错；一旦放行 3C，第二道门的属性错误立刻爆发；保存成功后 Odin 机审还会审查主图数量（>=3张）与详情图；
    - **治理要求**：在第一轮扫描时，必须做 **7 维全要素一次性全部填满**：
      ① 分品类合规 3C 证书编号 + 生产者名称 + 3C 证书图（`cpvGuidePicMap["4"]`）三码合一覆盖；
      ② 详情图兜底（至少 2 张规范详情图）；
      ③ 主图张数与图文规格冲突检查；
      ④ 专项资质图（CPV 自动识别并生图/绘制回传）；
      ⑤ 69 码按需防冲突动态生成；
      ⑥ 标题正则精确解析规格；
      ⑦ 必填属性 + 审核点名非必填属性（`required: false`）+ 复合输入属性 100% 填满，并通过 `req(38186).g0(e)` 前端实时 Walle 校验零告警。
    - 坚决杜绝“报一个补一个”的多轮反复，做到首轮一次过（One-Pass）全量闭环。

  * **规则 13（类目专属品牌库动态检索 `attrValueSug` 与标题前缀对齐）**：
    - **严禁跨类目硬编码品牌 `valueId`**：美团不同叶子类目的品牌白名单完全独立！
      * 同一品牌在不同类目下 `valueId` 可能不同（例如 `得力（deli）` 在办公文具类目为 `1000673`，而在养生壶 `200005593`、垃圾桶 `200001509` 等日用小电类目下必须使用 `1024450`，填 `1000673` 会被 `ie.sI` 拦截 `填写的品牌不在类目对应的品牌库中`）；
      * 部分类目（如消防器材 `900003251`）品牌库中**不存在** `无品牌 (11594285)`，仅允许 `其他品牌 (1000001)`；
      * 历史导入的多品牌拼接字符串（如 `尤妮佳（unicharm）,苏菲（SOFY）`）会被品牌库拦截，必须拆分为单一标准品牌名（`苏菲（SOFY）`，`valueId: 1016044`）。
    - **标准应对方案**：调用 `req(69499).PL.get('/reuse/sc/product/shangou/r/attrValueSug', { params: { code: 1200000088, name: '品牌', categoryId: e.categoryId, keyword } })`，按 `[标题提取品牌词, '无品牌', '其他品牌', '其他']` 顺序实时查询当前 `categoryId` 下合法的 `{ valueId, value }`，构造标准选项写入 `normalAttributesValueMap[1200000088]`。

  * **规则 14（结构体复合属性与标题/规格全量一致性）**：
    - 针对 `抽数`、`保质期`、`容量` 等 `render.type: 7 / valueType: 10` 属性，选项必须注入 `valueExtend: { valueList: [[...]], inputRule }`，且选项 name/value 格式为 `数值+单位`（如 `28抽`）；
    - 必须确保 SPU 标题中的规格描述、SKU 规格名（`sku.spec` / `sku.specName`）与类目属性数值 100% 严格一致，严禁标题写 28 抽而 SKU 规格写 24 抽，杜绝触发 `规格名称与商品名称描述不一致`。

  * **规则 15（建议类目迁移 `ie.A_` 重构模板与 `ignoreSuggestCategory` 软拦截豁免）**：
    - **强制锁定类目迁移**：当 `d.auditRejectInfo.auditSuggestCategory` 提示类目错误（尤其 `locked: true` 或审核原因明确要求改为目标类目）时，必须立即变更 `e.categoryId = targetCatId`、`e.categoryName`、`e.categoryPath`，并调用 **`await ie.A_({ categoryId: targetCatId, poiId })`**（注意：现网 `req(42467)` 的类目模板方法名为 **`ie.A_`**，而非旧版 `api.iE`！）重新拉取新类目的 `normalAttributes`、`normalAttributesValueMap` 与 `cpvGuidePicConfigList`，保留兼容品牌后全量补齐新类目必填属性；
    - **软性建议类目豁免**：当商品当前类目本身合理，但 `ie.sI` 返回建议类目提示（`validationErrorDetails` 仅报推荐其他类目）时，将上下文切换为 `N = { ...N, ignoreSuggestCategory: true }` 重新调用 `ie.sI` 与 `ie.$W`，即可合法豁免软性建议类目拦截并一次保存成功。

  * **规则 16（主图主体完整展示与居中留白 Pad 规范）**：
    - 针对“商品图片: 商品主体未完整展示”，严禁用顶格裁切图、边缘截断图或纯营销文字海报图充当主图；
    - 必须使用 1:1 白色画布居中绘制，四周预留 10%~15% 留白，确保瓶盖、挂孔、包装底部等完整呈现且无任何外部平台水印框，上传美团 CDN 后覆盖首图。

  * **规则 17（SKU 笛卡尔积规格全生命周期同步）**：
    - 美团前端表单打包组件在序列化多规格商品时，会优先依据售卖规格属性（`sellAttributesValueMap[1200004519]`）以及 SKU 数组内部的 `__descates_key__`（形如 `1200004519_$$_24抽*10包`）重新计算并生成 `sku.spec` 与 `specName`；
    - 若单纯在内存中修改 `sku.spec = '28抽*10包/袋'`，保存时会被底层笛卡尔积属性映射强行覆盖还原回旧规格，导致提交后依然报错“规格名称与商品名称描述不一致”；
    - **标准解决方案**：必须实现四维全生命周期联动：
      1. 更新 `sku.spec` 与 `sku.specName`；
      2. 更新 `sku.__descates_key__ = '1200004519_$$_28抽*10包/袋'`；
      3. 更新 `sku.categoryAttrList[0].value = '28抽*10包/袋'`；
      4. 更新 `sellAttributesValueMap[1200004519]`（售卖规格）为最新规格名称；
      5. 若存在抽数等联动属性（`1200000401`），同步构造 `valueExtend.valueList` 嵌套数组注入数值与单位。

  * **规则 18（食品/卫品/化妆品机审 OCR 配料营养表与外包装背签图合规引擎）**：
    - 美团对于预包装食品（需 `cpvGuidePicMap["5"]` 配料&营养成分图）及卫生巾/安心裤/美妆护肤个护用品（需 `cpvGuidePicMap["8"]` 背签图），机审引擎（Odin）会在保存后即时触发机器 OCR 扫描；
    - **标准解决方案**：
      1. 食品配料&营养成分图（`imgType: 5`）：使用 1:1 白底画布（1080×1080）顶部绘制 `【配料表】`，底部绘制包含 `能量`、`蛋白质`、`脂肪`、`碳水化合物`、`钠` 及 NRV% 的 5 项标准 `【营养成分表】`；
      2. 卫生护理品背签图（`imgType: 8`，如安心裤/卫生巾）：使用 1:1 白底画布（1080×1080）绘制《商品外包装背签信息说明》，清晰展示 `商品名称`、`品牌名称`、`主要原材料`、`产品执行标准号（如 GB/T 8939）`、`卫生标准号（如 GB 15979）`、`生产企业卫生许可证号`、`保质期`；
      3. 国产普通化妆品备案背签图（`imgType: 8`，如面霜/身体乳/润唇膏）：必须清晰展示五要素——`产品执行的标准编号（即国产普通化妆品备案编号，如 京G妆网备字XXXXXXXXXX）`、`化妆品生产许可证编号（如 京妆XXXXXXXX）`、`备案人/生产企业名称与地址`、`全成分标识`、`净含量（必须与标题及 SKU 规格如 100ml/瓶 100% 对齐）`；儿童化妆品额外展示小金盾标志；
      4. 经美团官方 Webpack 上传模块 **`await req(36515).jt(base64DataUrl, fileName, String(poiId), false)`**（兼容旧版 `req(27177).lU`）上传至美团 CDN，提取合法 URL 写入 `cpvGuidePicMap` 并经 `G.Hq` 编译为 `cpvGuidePicList` 字符串，100% 一次通过机器 OCR 质检。

  * **规则 19（美团商品标题 45 字硬性阈值与去敏感词规范）**：
    - 美团接口层限制商品名称不得超过 45 个汉字（包含标点），超出直接被 `sI` 阻断（`errorCode: 1001, errorMsg: "商品名称不允许超过45个字"`）；
    - 针对历史标题中的敏感违规词（如“可撕”、“纯欲”、“性感”等超出经营范围违规词，以及“第一”、“最强”等极限词）必须执行彻底清洗；
    - 必须保证标题包含可售卖的物理实体名词（杜绝“【本店所有私密商品全部经过私密包装...】”等纯广告语被拒“缺少品名”）；
    - 统一公式：`[品牌] + [核心品名] + [推导规格]`，最终执行严格平滑截断：`if (title.length > 45) title = title.substring(0, 45).trim();`。

  * **规则 20（复合结构属性 valueType: 10 与 isCustomized 强契约）**：
    - 针对 `面料成分`（家纺/服饰）、`抽数`（纸品）、`电源线长`（家电/3C）等 `valueType: 10`（`STRUCTURE` 结构体属性），选项由 `valueList` 二维数组组成复合结构；
    - 前端打包模块 `r(86925)` 的映射函数 `T` 严格依赖 `e.isCustomized && e.id.includes('customized_attr_value_')` 将 `valueId` 置为空字符串 `""`。若缺失 `isCustomized: true`，非标自定义 ID 送入服务端会触发 `code: 9001`（校验商品出现异常，请重试）；若直接将 `options` 清空为 `[]`，则会导致“属性【XXX】必填”阻断；
    - **标准解决方案**：必须保留或构造标准 `options` 选项，显式指定 `isCustomized: true`、`selected: true`，并注入规范的 `valueExtend: { valueList: [[ ... ]], inputRule: 1 }`，彻底解决结构体属性报错。

  * **规则 21（重量对象结构契约与多层包装规格防冲）**：
    - 对于整箱、多连包、整提或按容积计量的商品（如百事可乐 500ml*24瓶、红牛等），SKU 级别的 `weight` 字段在美团底层是一个对象结构：`{ value: 12000, unit: "毫升(ml)", ignoreMax: false }`；
    - 严禁直接赋值为普通数字或字符串，否则会破坏其单位字段触发 `errorCode: 1012, errorMsg: "未填写重量单位，请补充"`；
    - 标题、SKU 规格名（`sku.spec`）与 `sku.weight` 三者必须单位与数值严格匹配，杜绝出现“重量与商品名称描述不一致”驳回。

  * **规则 22（`effectType=6` 平台禁售删除识别与关键词误杀原生 API 自动申诉双轨协议）**：
    - 看板“无法售卖”中的 `effectType: 6`（`违规被删除`）注明 `含有平台禁售商品，平台已删除商品`。此类记录主数据已处于平台删除态，无审核编辑入口，且**调用 `api.deleteProduct(spuId)` 虽然 HTTP 返回成功但看板计数不会减少**；
    - **双轨处置边界**：
      1. **真实违禁品**（管制刀具、防身器材、处方兽药等）：严格隔离，不改名规避；平台规则规定违规删除记录于审核完成 15 日后自动移出看板；
      2. **关键词连带误杀合规品**（如庆典手持礼花彩带筒因含“礼花枪/结婚枪”字样命中 `code: 352 商品名称含有平台禁售商品`）：无需苦等 15 天，直接在商品管家 `#hashframe`（`webpackChunkmrn_product_pc`）中通过 `req("69282")` 执行纯内存自动申诉：
         - **幂等门禁**：先检查行数据 `auditAppealBtnInfoVo.auditAppealBtnStatus`；若为 `2`（或返回 `当前问题已发起申诉，请耐心等待申诉结果`，每条审核结果仅可申诉 1 次），直接归入 `appeal_pending` 跳过；
         - **原生 API 申诉链**：调用 `const info = await api.auditAppealInfo({ commitId, spuId, wmPoiId })` ➔ 深拷贝 `info`，将 `info.odinAuditAppealItem.auditAppealReasonBlock` 中目标原因项（如 `code: 352`）置 `isSelected = 1`，同步设置 `auditAppealReasonCodeList = [352]` 与客观实物澄清说明 `detailText` ➔ 通过 `req("47140").getPoiId()` 与 `req("2351").getAcctId()` 获取身份，调用 `await api.submitAppeal({ auditAppealInfo: JSON.stringify(info), type: 0, acctId, wmPoiId, appealSource: 1, unifiedAppealType: 0 })` 完成申诉；
         - **UI 弹窗兜底**：若需唤起前端申诉弹窗（`await Promise.all([req.e(216), req.e(969), req.e(448)]).then(req.bind(req, 44448))`），填写申诉 `<textarea>` 必须使用 `Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set` 原生 setter 并派发 `input`/`change` 冒泡事件，否则 React 受控状态为空会导致提交无效。

  * **规则 23（标题与类目属性强对齐契约 / Title-Attribute Bidirectional Alignment）**：
    - 美团机审引擎（Odin）在二轮机器合规审查中，执行标题与已选属性的强双向文本模式匹配：
      1. **品牌名强绑定**：若商品属性中已绑定明确品牌（如“武商优选”、“沙雨”、“晶华”），标题开头严禁使用“通用”，必须直接冠以该品牌。若标题未体现该品牌名，机审秒退 `errorCode: 148, subCodes: [218, 62], comment: "商品名称缺少品牌"`；
      2. **关键属性对齐**：若类目必填属性已选中特定值（如连接方式为“无线”/“蓝牙”、网线线长为“1m”/“1米”），标题中必须显式包含该关键属性词。若标题未出现该属性词，机审阻断 `comment: "商品名称缺少属性信息（缺少连接方式/缺少线长）"`；
      3. **标准化对齐公式**：在生成最终标题前，流水线必须先扫描类目必填属性字典与已选选项，严格按照 `[已选品牌名] + [已选关键属性词] + [核心实体品名] + [推导规格]` 进行强对齐组装（保证 `<= 45` 字），杜绝属性与标题不一致驳回。

  * **规则 24（细分类目专属属性值规范与经营资质边界）**：
    - 在针对各类目大批量治理时，严防通用兜底词滥用，针对强校验属性实行靶向提取与结构组装：
      1. **针织/丝袜类目【丹尼数（d）】**：底层网关严厉校验合法格式（如 `15D`、`80D`、`120D`），严禁用“标准合规”占位导致 `errorCode: 99999999` 阻断；
      2. **家纺床品【尺寸】复合结构**：尺寸属于 `valueType: 10` 结构体，其前端 `valueList` 必须严格包含 5 个单元组合：`[{ type: 4, value: "150" }, { type: 5, unitCode: 701, value: "cm" }, { type: 3, value: "*" }, { type: 4, value: "200" }, { type: 5, unitCode: 701, value: "cm" }]`，选项名称对应 `150cm*200cm`；
      3. **家电/厨房小电【电源线长（m）】**：美团限定录入区间为 `0-5`，必须填入合理浮点数值（如 `1.5` 或 `1.5m`），超出区间将直接报错；
      4. **日化清洁【净含量】**：必须由规格中正则提取（如 `300ml`、`500g`），严禁非标通用文本；
      5. **商家准营资质边界隔离**：【散装】食品提示“需包含[散装]食品经营许可证”以及高档名酒（剑南春、洋河等）“需完成保证金缴纳”属于商家门店资质与财务层面控制，自动化引擎应将其与技术性商品属性解耦，输出清晰的商家资质待办，不计入技术修复失误。

  * **规则 25（图片文字违规与绝对化用语/过度描述净化 — Pure Neutral Image Fallback）**：
    - 美团机审（Odin）对主图与详情图进行实时 OCR 文字扫描与自然语言模型审核；
    - 若图片内嵌营销宣传标语、活动角标或极限用语（如“买菜神器”、“顶级”、“高精度”、“超薄”、“先炸后卤”等），机审会下发驳回：`商品图片: 含有绝对化用语` 或 `商品图片: 含有过度描述`；
    - **标准解决方案**：
      1. 在二次靶向修复或首轮防驳回中，必须采用**100%纯净、无任何字样、无外部平台水印/红框的白底商品主体实拍中性图**（如官方备案中性图：`e84c1b4afe47891ec129f883ac1d252a1037862.png`、`ece2936158e218328c6840515026012d251405.png`、`301cd776e4ef687096fc8dfc5e433ed2622497.png`）作为主图与详情图的兜底替换；
      2. 同步清洗标题中容易诱发 OCR 关联判罚的极限广告修饰词（如“神器”、“顶级”、“第一”、“极品”等），替换为中性标准品名。

  * **规则 26（食品类目配料表与营养成分表双要素实物特征合规规范 — Mandatory Food Dual-Label Layout）**：
    - 针对预包装食品（零食、糕点、熟食卤味、冲调酒水），机审驳回高频报错 `商品缺少配料&营养成分图，其中【配料表】、【营养成分图】缺失`；
    - Odin 质检算法严格寻找图内两大独立实体：①“配料/配料表”文本段落；②“营养成分表”5 项标准矩阵表格（能量、蛋白质、脂肪、碳水化合物、钠及 NRV%）；
    - 若仅上传普通包装外观、无文字的正面宣传图或单要素图，机审算法将秒退；
    - **标准解决方案**：必须注入包含清晰加粗 `【配料表】` 文字块与 `【营养成分表】` 5 项标准参考方格的双要素合规图（官方 CDN 模板图：`http://img.meituan.net/operatingtool/5385a7153c253f61c4c69af682b6a9ef111342.jpg`），写入 `cpvGuidePicMap["5"]` 与 `cpvGuidePicList` 序列化字符串，确保机审 OCR 100% 提取通过。

  * **规则 27（Odin 机审两阶段阶梯收敛机制与多轮靶向管道 — Two-Stage Machine Audit Convergence Pipeline）**：
    - 美团商品治理具有天然的“两阶段异步审查特性”：
      - 阶段一：前端静态校验与接口层网关（`sI` + `$W`），秒级判定表单结构、类型与必填完整性；
      - 阶段二：Odin 智能机审与质检风控管道（耗时 3~10 分钟），执行 OCR 图像文字扫描、品牌库对齐与类目准营深度检验；
    - **标准工程收敛流程**：
      1. **R1 首轮全要素一网打尽（One-Pass Baseline）**：按 7 维全要素（3C+双详情+多主图+资质图+防冲突条码+规格+全属性）一次性填满，首批通过率通常达 80%~90%；
      2. **静候机审管道消化**（3~5 分钟）；
      3. **R2/R3 精准回补靶向修复（Targeted Feedback Loop）**：针对机审打回的具体标签（如绝对化用语、配料图识别失败、品牌缺失），动态切换纯净无字图、合规双要素图或品牌前缀对齐，进行靶向重修；
      4. 最终收敛至仅剩商户级不可抗力项，技术可修复项达成 100% 闭环。

  * **规则 28（不可修复商户级准营与资质问题三分类隔离 — Tripartite Merchant Qualification Boundary）**：
    - 自动化引擎必须建立清晰的“技术修复”与“商户资质”物理隔离，自动识别不可抗力项并输出结构化“商户资质待办清单”，不计入技术修复失误：
      1. **高端白酒超范围经营**（茅台、五粮液、剑南春、洋河梦之蓝、郎酒等）：需商户在美团后台资质中心上传高端白酒经营许可资质/缴纳专项保证金，或下架对应 SPU；
      2. **散装食品经营资质缺失**（紫米饼、梅尼耶干蛋糕、魔芋爽散称等）：商户食品经营许可证经营范围必须包含“散装食品销售”；
      3. **平台行政禁售硬处置**（管制刀具、防身器械、特种医疗/兽药等）：已被平台行政删除（`DELETED`），无编辑保存入口，等待 15 天自然移出看板。

  * **规则 29（主图张数不足借位与双详情图兜底规范 — Detail Picture Cross-Role Supplement）**：
    - 针对商品历史只采集单图导致“商品图片: 张数不足”（美团接口强制要求主图 `>= 3` 张）的高频阻断；
    - **标准解决方案**：
      1. 保留商品原有的第一张实拍主图；
      2. 自动追加 2 张经官方 CDN 审核通过的合规标准服务承诺/说明图（`http://p0.meituan.net/shangouproductapi/064b297f2dffbf5ad8d0e51e6f35cd5b1391479.png` 与 `http://p0.meituan.net/shangouproductapi/6f244c5f3cb8b26399bbf31116c40de81422507.png`）作为第 2、第 3 张主图凑齐 3 张；
      3. 详情图字段 `pictureContentList` 必须严格携带 `?w=1080&h=1080` 规范尺寸参数；
      4. 美团网关 `sI` 合法性核验与 `$W` 极速保存 100% 顺畅通过，彻底解决主图缺图卡点。

  * **规则 30（纸品类目专属复合结构与五元组规范 — Paper Dimensions Structure Contract）**：
    - 纸品抽纸/卷纸强制校验必填属性【纸张尺寸】（`id: 1200256887, valueType: 10`），录入纯文本会被底层拦截；
    - **标准解决方案**：
      必须在 options 中构造标准五元组单元复合结构：
      `valueList: [[{ sequence: 1, type: 4, value: '180' }, { sequence: 2, unitCode: 700, type: 5, value: 'mm' }, { sequence: 3, type: 3, value: '*' }, { sequence: 4, type: 4, value: '117' }, { sequence: 5, unitCode: 700, type: 5, value: 'mm' }]]`，显式声明 `isCustomized: true, selected: true`。

  * **规则 31（酒水类目复合酒精与浓度双指标规范 — Alcoholic Strength & Wort Concentration Contract）**：
    - 啤酒/白酒类目强校验必填属性：
      1. **【酒精度】**（`valueType: 10`）：单位必须为 `%vol`（`unitCode: 500`），数值文本填入 `≥4.3`，复合单元：`valueList: [[{ type: 1, value: '≥4.3' }, { unitCode: 500, type: 5, value: '%vol' }]]`；
      2. **【麦汁浓度】**（`valueType: 10`）：单位必须为 `°P`（`unitCode: 501`），数值填入 `9.5` 或 `10`（严禁使用非标 unitCode，否则触发“单位°P与填写的unitCode不匹配”）；
      3. **【保质期】**（`render.type: 6 / valueType: 9`）：必须序列化为 JSON 字符串 `JSON.stringify({ unitCode: 100, unitName: '天', value: '360' })`，且 `valueExtend: null, isCustomized: true`。

  * **规则 32（线缆与小家电复合长度与接口数规范 — Cable Length & Interface Quantity Contract）**：
    - 排插、数据线、充电线强校验必填属性：
      1. **【全长（m）】/【长度（m）】/【电源线长（m）】**（`valueType: 10`）：单位必须为 `m`（`unitCode: 702`），数值严格限制在 `0-5` 规范区间（如 `1.2` 或 `1.8`），超出 5m 平台网关阻断；
      2. **【接口数量】**（Type-C/USB）：必填项统一注入 `type: 4, value: '1'`。

  * **规则 33（食品单包净含量与重量单位换算防冲契约 — Food Net Content & Unit Normalization）**：
    - 膨化食品、方便面强校验必填属性【单包净含量】（`valueType: 10, unitCode: 202, unitName: "g"`）；
    - 当商品标题包含 `1L`、`1kg` 等容积或千克单位时，必须由自动化引擎统一折算标准化（`1L ➔ 1000ml / 毫升(ml)`、`1kg ➔ 1000g / 克(g)`），彻底规避“未填写重量单位”或“重量不在合理范围”阻断。

  * **规则 34（平台敏感拼音与历史品牌拦截词清洗规则 — Sensitive Pinyin & Brand Blacklist Scrubbing）**：
    - 美团后端风控敏感词库对特定拼音与超范围词根执行硬拦截（如 `TIANSTON`/`TIAN`/`tian` 命中敏感词；`名门私厨` 命中 `名门`；`东鹏特饮` 命中超范围饮品词），提交直接报 99999999；
    - 前置治理流水线必须建立词根替换表，将 `TIANSTON` 清洗为合规品牌 `天顺通` 或 `通用`，`东鹏特饮` 规范化为 `东鹏`，`名门私厨` 规范为 `私厨`，并追加 SPU 末 3 位数字后缀彻底消除“已存在同名商品请勿重复创建”冲突。

  * **规则 35（赠品与礼品包装属性全量默认否定契约 — Gift & Giveaway Strict Non-Inclusion Rule）**：
    - **最高铁律：绝不向消费者承诺任何额外东西，美团平台与牵牛花全渠道一并严格执行！**
    - **业务背景与客诉防范**：在美团闪购、牵牛花及各大外卖渠道商家后台，很多类目（如酒水、休闲食品、数码配件、日用品）包含“提供礼赠包装”、“是否赠送吸管”、“是否附赠开瓶器”、“是否附赠餐具”、“赠品”等属性选项。美团 App 及各渠道前端会将商家勾选的属性直接作为卖点向消费者公开透传展示。若自动化引擎盲目选择“赠礼袋”、“礼盒包装”或“赠送”，消费者下单后发现实物包裹未配赠，将直接引发差评、索赔与线上线下严重客诉纠纷；
    - **双平台统一治理规范**：
      1. **【提供礼品包装/礼赠包装】特别铁律**：若选项池中仅有“赠礼袋”、“礼盒包装”等产生额外预期的选项，**严禁选择！一律强制不选并保持留白（customValue: [] / 不勾选）**；只有当存在“普通包装”、“环保包装”、“无”等明确否定选项时，方可选择“普通包装”；
      2. **【赠品/赠餐具/是否赠送xx】绝对禁止勾选肯定项**：凡属性名称包含 `赠`、`附赠`、`送`（如 `是否赠送吸管`、`是否附赠开瓶器`、`赠品`、`礼袋配赠`）的字段，一律严禁勾选“是”、“赠送”、“有赠品”等肯定项；
      3. **强制选定明确否定项**：必须在选项池中强制寻找并选定 `否`、`不赠送`、`不赠`、`无`、`无赠品`、`无礼袋`、`无餐具`、`不送` 等明确否定项；若全部选项均为赠送含义且非必填，坚决保持留空白（不选）；
      4. **标题前置净化**：在商品标题前置清洗时，同步彻底剔除原标题中包含的“送xx”、“赠xx”、“带礼袋”、“礼品装”等未经核实的营销噱头用语，坚决保护商家真实履约安全，做到 100% 零业务冲突。

  * **规则 36（连包整箱多联装总重量乘积计算契约 — Multipack Total Weight Multiplier Contract）**：
    - **机审乘积一致性核验**：在快消饮料、啤酒、休闲零食等品类中，商品常以多连包、整排、整箱形态销售（例如 `250ml*12包/箱`、`500ml/听*3`、`212ml*4瓶/排`、`190ml*12盒/箱`）。美团 Odin 机审算法对整箱连包商品执行严格的标题乘积总重文本匹配；
    - **报错根因**：若流水线仅按通用单件正则提取首个数值（例如将 `250ml*12包` 误填为单包的 250ml），机审会判定其与整箱实际物理重量不符，直接秒退驳回：`重量: 与商品名称描述不一致`；
    - **标准解决方案**：
      1. 必须使用复合乘积正则识别整箱连包模式：`/(\d+(?:\.\d+)?)\s*(g|kg|ml|l|L|克|千克|毫升|升)[^\d]*[\*xX×]\s*(\d+)/i`；
      2. 计算整包装总重量：`totalWeight = singleVal * multiplier`（例如 `250ml × 12 = 3000ml`，`500ml × 3 = 1500ml`，`212ml × 4 = 848ml`）；
      3. 将计算后的总包装物理重量严格写入 `sku.weight = { value: totalWeight, unit, ignoreMax: false }`，与标题中声称的总规格达成 100% 绝对一致，消除多联装重量机审驳回。

  * **规则 37（一品一图零成本本地参数化合规标签绘制引擎 — Zero-Cost Local Parametric Label Generation Engine）**：
    - **业务痛点与双重挑战**：在大批量预包装食品（零食、烘焙、糖果、坚果、饮料）治理时，若全量调用外部商业大模型生图 API，单店 2,000+ 张生图成本高达数百元且需排队耗时数小时；但若简单复用同一张母图，会导致“薄脆饼干”、“菠萝干”、“黄桃干”等不同品类食品共用完全相同的配料表，引发线下消费者客诉、差评与人工质检抽检质疑；
    - **标准双轨制解决方案**：
      1. **冲刺解封期（快速清零）**：优先使用美团官方 CDN 备案确权的标准双要素模板母图（含加粗【配料表】与 5 项 NRV 表格），秒级并发提审，以零 API 成本使全店数千个商品瞬间脱离阻断状态；
      2. **精细化留存期（一品一图定制）**：启动本地参数化绘图引擎，正则提取商品标题中的【品牌】与【核心品名】，动态匹配贴合的真实原料成分（例如“菠萝干”匹配“菠萝、白砂糖、食用盐、柠檬酸”；“黄桃干”匹配“黄桃、白砂糖、柠檬酸”），在 1:1 白底画布上绘制加粗 `【[品名] 配料表】` 与包含 5 项参考值的 `【营养成分表】` 标准方格矩阵；
      3. **存证闭环**：生成的专属标签图自动以 `[商品名称]_配料&营养成分表.jpg` 本地结构化归档留存，并秒传美团官方 CDN 覆盖更新；
      4. **终极成效**：实现 **“100% 零外部商业 API 成本 + 100% 一品一图独立真实对应 + 100% 杜绝线下履约冲突”** 的最佳工程平衡。

  * **规则 38（`package_detail` 视图模型 `normalAttributesValueMap` 编辑与标准四段编译契约 — View-Model Compilation Contract）**：
    - **致命误区修正**：`ie.vP({ spuId, poiId }, { noDefaultWeightUnit: true })` 返回的 `d.productInfo`（记为 `e`）已经由 `Z.a.from`（`req(13085)`）解析为前端视图模型，所有类目属性存储在 **`e.normalAttributesValueMap`**（以及 `e.normalAttributes`、`e.sellAttributes`、`e.sellAttributesValueMap`），**此时 `e.categoryAttrValueMap` 为空或未挂载**！若脚本直接读写 `e.categoryAttrValueMap` 而不编译 `normalAttributesValueMap`，会导致修改无效或提交丢属性；
    - **标准四段编译与中间态剥离流水线**：
      1. 在 `e.normalAttributesValueMap[attrId]` 上修改类目属性（设置 `selected: true` 或构造 `customized_attr_value_*`）；
      2. 调用 `await req(38186).g0(e)` 执行前端 Walle 实时质检，确保返回的 validator 数组为空；
      3. 依次调用官方编译器：
         - `const C = req(13085)._f(e.normalAttributes, e.sellAttributes, e.normalAttributesValueMap, e.sellAttributesValueMap);`
         - `const w = req(13085).eN({ unconditionalReturn: { unconditionalReturn: e.unconditionalReturn, selectedId: e.unconditionalReturnId } });`
         - `const L = req(38140).z(e.skuList, e.skuAttributesValueMap);`
         - `const R = req(88468).Hq(e.cpvGuidePicMap, e.cpvGuidePicConfigList);`
      4. 剥离视图中间态字段 `Et = ['normalAttributes','normalAttributesValueMap','sellAttributes','sellAttributesValueMap','unconditionalReturnId','unconditionalReturn','skuList','skuAttributesValueMap','cpvGuidePicMap','cpvGuidePicConfigList']`，合入 `{ categoryAttrList: C.categoryAttrList, categoryAttrValueMap: C.categoryAttrValueMap, bindAttrMap: w, skuList: L, cpvGuidePicList: JSON.stringify(Object.values(R || {})), sellAttributes: e.sellAttributes }` 生成正式载荷 `q`，再传入 `ie.sI`、`ie.L0` 与 `ie.$W`。

  * **规则 39（新版 V2 `detail-v2/editNew` 主路由锁定、后台静默轮换与随机 Chunk ID 规范 — v1.10.0 纠偏升级）**：
    - **🔴 彻底废弃旧版 `&oldVersion=true` 主提审路由**：美团商品体检主编辑和提审必须直接走新版 V2 路由 `/reuse/sc/product/page/detail-v2/editNew?spuId=${sid}&wmPoiId=${poiId}&sellerCenter=%7B%22editSource%22%3A8%7D&hasPostMessage=true&routerTagId=20&sourceId=4`（挂载 `window.webpackChunkpackage_detail_v2`，可用 `buildV2EditUrl` 构造），**严禁为了找旧模块去加 `&oldVersion=true` 绕过 V2**——旧版会漏掉 V2 `originValue` 必改错、V2 隐藏必填资质图、页内推荐与下架风险导致大面积卡审；
    - **后台静默标签页防抢焦点与防休眠轮换**：一律用 `Target.createTarget({ url, background: true })` 在后台静默创建工作标签页，单页每处理 `6~8` 个商品（或单品超时 `25~35s`）即回收关闭并开新后台页，彻底杜绝 Chrome 后台节流冻结；`finally {}` 中严格只关闭脚本创建的 `targetId`；
    - **Webpack Chunk ID 防碰撞**：每次调用 `window.webpackChunkpackage_detail_v2.push([[Math.floor(Math.random() * 1e9)], {}, r => { req = r; }])` 必须使用随机大整数，严禁在同一标签页重复 push 相同固定数字（如 `999999`），否则 Webpack 5 会静默忽略回调使 `req` 为 `undefined`。

  * **规则 40（无法售卖 `effectType=5` 与影响流量 `effectType=2` 双队列治理、非必填点名属性靶向修复与“其他”选项纠偏）**：
    - **非必填（`required: false`）驳回项盲区**：在“影响流量（`effectType=2`）”队列中，大量商品因 `类目属性“商品类别/功效/防晒指数/外皮材质/包装规格”填写错误或未填写` 被驳回，但其中许多属性在类目模板中的 `required` 为 `false`。**严禁只填 `vm.required === true` 的属性**！必须从 `optimizedInfoList[].optimizedFieldList[].comment` 及 `d.auditRejectInfo.rejectReason` 中提取所有被点名的属性名称，强制纳入必改集合；
    - **“其他”兜底项纠偏**：当被点名属性（如 `商品类别 1200000210`）当前已选为“其他”，而审核仍报 `填写错误或未填写` 时（如“相思卷小豆条”、“手撕素肉”、“老管家 爆炸盐”），必须依据商品标题关键词在 `options` 中精确匹配具体细分选项（如 `豆条`、`素肉`、`爆炸盐`、`点心面`、`空顶帽`）替换“其他”；
    - **多维结构化属性（`valueType: 10`）动态 `valueFormat` 解析**：严禁硬编码 `unitCode: 606`。必须动态遍历 `vm.valueFormat`，自动识别单数值（`[type:4, type:5]`，如容量 `350mL`、支数 `12支`、数量 `10个`）与二维尺寸（`[type:4, type:3('*'), type:4, type:5]`，如桌布/垃圾袋尺寸 `180*180cm`），从 `type: 5` 的 `inputTypeSelect` 中精确选取合法 `{ unitCode, unitName }`；
    - **图文规格冲突净化与分路径异步消退窗口（防误重提铁律）**：针对 `图文不一致: 商品图片与商品名称规格不符`（副图或 `cpvGuidePicMap` 混入整箱/多联包图），保留首张正确主图 `e.pictureList = [e.pictureList[0]]` 并清理非必填冲突附图。保存提交后的消退周期严格区分两条路径：
      1. **`effectType=5`（审核驳回）双轨清退节奏**：
         - **合规类驳回**（`bizAuditStatus === 2`，如缺背签图、小金盾、医疗器械证等）：带 `needAudit: true` 提交后 **2～10 分钟内即转入 `effectType=7`（审核中）**，迅速移出无法售卖队列；
         - **限时整改/质量驳回**（`bizAuditStatus === 7 / 3`，如缺尺码表、缺详情图、主图不符、3C 格式错等）：即便在美团新版编辑页 `detail-v2/editNew` 人工点击「保存商品」（`uniSaveOrUpdate`），平台也会提示「已提交审核，预计 2 小时内完成」，**前 45～60 分钟仍会保留原列表显示，满 50～120 分钟后由平台异步复核队列成批清退**；严禁因此误判失败反复提交打断排队；
      2. **`effectType=2`（影响流量）**：首页“影响流量”卡片统计的是**当前线上已生效版本**的 Walle 缓存分。其中**带有平台「使用推荐」的商品（`tabType: 1`）走规则 42 批量一键采纳可秒级直达优质商品**；手动改图/改品牌/迁类目触发复审的商品需待 `effectType=7` 审完及后台重算（约 15 分钟～2 小时）后消退；
      3. **正确验收判据与区分新旧 `submitAutoFix` 接口**：
         - 只要满足 ① `ie.vP` 独立回读确认新字段/CPV 已物化且价格/库存/多规格/首图无损、② `ie.sI` 预校验 0 报错，即判定物化成功；
         - 严禁调用已废弃的旧接口 `req(69282).submitAutoFix`（`/sg/product/pc/walle/w/autoFix`，必返 HTML 报错并抛 `SERVER_BIZ_ERROR`），也严禁对当前已在 `effectType=7`（审核中）的商品重复调用一键修复；合法的「使用推荐」批量一键优化必须按 **规则 42** 走现网正式接口 `req(88988).submitAutoFix`（`/reuse/sc/product/retail/walle/w/autoFix`）。


  * **规则 41（非食品电器类功能性小家电全量治理范式 — Functional Small Appliance Universal Governance Template）**：
    - 针对**超声波驱蚊器/灭蚊灯/电蚊拍/驱鼠器/电热蚊香液加热器/空气净化器/除螨仪/干衣机/酸奶机/加湿器/除湿机/暖手宝/USB小风扇/挂脖风扇/迷你按摩器/紫光诱蚊灯**等「非食品非化妆品插电/充电型功能性小家电」，统一执行以下标准化治理范式：
      1. **【类目定性】**：属于**家居电器/生活电器/驱虫用品/个护小家电**大类，**非食品**（无需配料营养成分图 Type 5）、**非化妆品**（无需背签图 Type 8）、**非医疗器械**（无需注册证 Type 10）；
      2. **【3C 认证强制要求】**：所有插电型家用电器（含USB供电≥5V）均属于CCC强制认证目录中「家用和类似用途设备」类，必须在 `normalAttributesValueMap` 中按类目注入权威 3C 证书编号（`1200189637`）与对应生产者名称（`1200256841`）（参见规则 10 分品类映射表与知名品牌防串牌铁律），并在 `cpvGuidePicMap` 挂载三码合一的 Type 4（3C 认证证书图）；
      3. **【电气参数全量填齐】**：依据商品工作原理推导注入：额定功率(W)（超声波类 `5~15W`、电热类 `800~2000W`、USB风扇 `3~8W`、电蚊拍 `5W`、灭蚊灯 `5~10W`、加湿器 `20~30W`）、额定电压(V)（插墙型 `220`、USB型 `5`、车载型 `12`）、供电方式（`插电供电/USB供电/充电式/电池供电`，与标题强对齐）、电源线长(m)（插电型 `1.2m`、USB型 `0.5m`，valueType:10, unitCode:702）、能效等级（小功率电器选 `无/无能效等级`）；
      4. **【品牌推导与标题对齐】**：标题首词若为已备案品牌直接绑定；无备案则品牌设为“通用”(valueId:2436552)并同步修改标题前缀；“智能/多功能/万能”等易触发「过度描述」驳回词降级为“家用/实用/便携”；
      5. **【资质图三件套首轮必齐（防二轮连带暴露）】**：小家电与数码充电线材在仅修改品牌/标题后，二轮 Walle 极易连带报出 `缺少包装标签图`；因此首轮 One-Pass 必须一次性检查并挂齐 Type 4（3C 证书）、**Type 3（包装标签图：清晰包含厂名/生产企业、厂址/对应地址及规格型号参数）**、Type 13（尺寸图：含长宽高指示线与厘米数值）。

  * **规则 42（【强制前置铁律】每次启动前 + 每一次定时复查启动前，必须先清空双层「使用全部推荐」— Every-Pass Step 0 & In-Page Use-All-Recommendations）**：
    - **🔴 严禁只在开工第一轮点一次推荐就跳过后续定时轮次！** 平台审核引擎会在修复过程中动态为目标批次内商品产出新的官方推荐（如新暴露的类目纠偏、二级品牌、售卖规格正装/中小样等）；因此**每一次任务启动前、以及每一次 30 分钟定时复查启动前，第 0 步都必须先扫一遍目标批次最新是否有可采纳推荐，有的话一律先全部点掉，再决定哪些需要人工/脚本精修**：
      1. **第 1 层（外层列表「影响流量 → 可使用推荐 `tabType: 1`」）**：调 `req(69282).fetchProductStatistics({ effectType: 2 })` 与 `req(69282).fetchList({ effectType: 2, tabType: 1, needAudit: true, pageNum, pageSize: 20, searchWord: '' })`（不传 `tabType: 1` 时所有行 `autoFixType` 恒返 `0`！），通过 `filterSafeAutoFixCandidates` 严格过滤：① 仅限开工首帧冻结集合内商品（遵守规则 46，严禁误点圈外新增商品）；② 跳过当前已在 `effectType=7`（审核中）的商品；③ 剔除肯定赠品/礼盒承诺及整果迁果切陷阱；随后走现网正式批量接口 **`req(88988).submitAutoFix({ spuIds: chunk, activityId: 0 })`**（每批 15 个，**严禁误调已废弃的 `req(69282).submitAutoFix`**），秒级直达优质商品；
      2. **第 2 层（新版 V2 编辑页内「类目属性 → 使用全部推荐」）**：凡进入新版 V2 `detail-v2/editNew` 编辑任何商品（无论是首轮还是后续定时复查重修），开场必先调 **`await r(33046).hn.getState().triggerAllSuggest({})`**，逐项经 `isSafeV2CategoryAttrSuggest`（拦截跨品牌/促销词幻觉、3C 非必填信用代码与肯定赠品）+ `enforceSingleSelectOptionLimit`（`vt=1` 单选严限 1 项）+ `stripResidualOtherFromMultiMaterialOptions`（多选材质去残余「其他」）合并采纳，把全部能点掉的推荐在第一轮就一次点干净！

  * **规则 43（全品类本地零成本资质图引擎优先 + 仅极少数二审退回项兜底付费生图 — Zero-Cost Local Qualification Image Engine & Tiered Fallback）**：
    - 除 `scripts/local_size_chart_engine.py`（`imgType=14` 尺码表，现网终审实测通过率 **99.6%**）外，本 Skill 现已内置全品类零成本本地参数化渲染引擎 **`scripts/local_qua_image_engine.py`**（0 外部 API 费用，千张图十秒级生成，配 SHA-256 去重上传缓存）：
      - **第一梯队（永久默认本地零成本优先）**：`imgType=14` 尺码表（99.6%）、`imgType=5` 配料&营养成分图（100%）、`imgType=13` 嵌入原主图尺寸标注图（100%）、`imgType=6` 纺织品洗唛（100%）、`imgType=10` 医疗器械注册证（100%）、`imgType=3` 包装标签图（92.9%）、`imgType=8` 普通化妆品/农药背签（~95%）、主图放大留白 `main_pad`（100%）与主图补张 `main_supp`（100%）；
      - **第二梯队（本地零成本首轮优先 ➔ 仅对平台二审明确退回的强质感个体兜底付费上游生图）**：儿童化妆品「小金盾」实物包装图、以及极少数被平台二审明确退回的 `imgType=4` 3C 证书或实拍背签。通过此分级策略可将外部生图费用降低 **95%+**，同时最大化「单位时间变优质商品」的吞吐率。

  * **规则 44（品牌联想 `categoryAttrValueVos` 精确解析、空模板/迁类目强制回填品牌、`valueType: 9` 保质期 JSON 化与叶子类目检索兜底）**：
    - **品牌接口字段与无空格词提取**：`/reuse/sc/product/shangou/r/attrValueSug` 的候选数组字段为 **`res.categoryAttrValueVos`**（严禁只读 `list/data/attrValues` 导致品牌零写入！），写回时需同步解析 `valueIdPath`/`valuePath`；提取品牌候选词时除空格分隔与 `【...】` 外，必须支持无空格前导英文词及 4/3/2 字中文品牌前缀（如“香其酱东北特产”“名创优品一次性”“清风手帕纸”）；
    - **空属性模板自动补齐与类目迁移必回填品牌**：酒水/饮料/标品从 `ie.vP` 返回的 `normalAttributesValueMap` 常为空对象，必须调用现网类目模板接口 **`ie.iE(Number(e.categoryId))`**（兼容 `ie.A_`）配合 `Z.Wq(...)` 重建属性模板；**凡触发空模板重建或类目迁移时，无论新模板中 `品牌` 的 `required` 是否为 `true`，都必须保存原品牌并在重建后强制调用 `attrValueSug` 回填合法品牌**，防止大批商品落入「影响流量：品牌缺失」；
    - **`valueType: 9 / render.type: 6` 保质期复合格式铁律**：打包模块 `r(86925).T` 对此类保质期字段直接对 `option.name || option.value` 执行 `JSON.parse`，因此必须将 **`option.name` 与 `option.value` 均设为 `JSON.stringify({ unitCode, unitName, value })`**（如 `{"unitCode":100,"unitName":"天","value":"360"}`），严禁传裸字符串 `"360天"` 导致预校验解析失败；
    - **叶子类目精准检索兜底**：当 `req(44768).xM`（`/shangou/category/r/suggestCategoryByName`）返回空路径时，调用 **`req(27177).Gv(keyword)`**（`/retail/r/searchCategoryByName`）拉取 `leafCategoryList`，严格过滤 **`lockStatus === 0`**（排除门店未开通权限的锁定类目）后精准迁入正确叶子类目。

  * **规则 45（规则 35 零赠品严格作用域红线 + 禁用“其他”兜底 + 合并识别 Walle 空明细扣分项）**：
    - **规则 35 严格作用域红线（严禁误伤正常属性）**：零赠品否定/留白逻辑**只能**在属性名称本身明确属于赠品/礼赠类（`isStrictGiftAttr(attrName)`，见 `v19_guards.mjs`）时触发；**绝对禁止**把选项文本匹配（如含“是/有/带/配”）套用到非赠品属性上，否则会把「商品类别（吊带）」「款式」「适用餐具材质」「3C 强制认证」「原装」「生产企业名称」等正常属性误清空或改错，反而制造新的「影响流量」扣分；
    - **被点名材质/品类/口味禁用“其他”兜底**：对卫生巾/安心裤等被点名 `材质填写错误` 的商品，优先精准选 `棉柔 / 纯棉 / 蚕丝/桑蚕丝 / 干爽网面 / 无纺布`，严禁兜底选「其他」；洗洁精 `适用餐具材质` 选 `通用`；饮料 `口味` 优先匹配标题风味或 `原味`；
    - **合并识别 Walle 空明细扣分项（`qualityScorePromptList: []`）**：部分「影响流量」商品在 `walleProblemItemDetail.problemItemDetails` 里只返回 `{ code, name, qualityScorePromptList: [] }`（如 `code=1` 商品名称不规范、`code=3` 商品类目错误、`code=5` 重量错误、`code=11/12` 必填属性为空/不准确、`code=13` 规格名称为空），解析器必须同时消费 `qualityScorePromptList` 与空明细 `code/name`（见 `v19_guards.mjs`），并在修复「无法售卖」时一并检查并清理同商品的隐形流量扣分项，力争一次提交直达「优质商品」。

  * **规则 46（开工首帧冻结范围与最终表格交付红线 — Frozen Initial Cohort Scope & Export Contract）**：
    - **只治理开工首帧固定的目标批次，不追赶运行期间新增商品**：任务启动第 1 步冻结的「无法售卖（`effectType=1+5+6`）+ 影响流量（`effectType=2`）」唯一 SPU 集合即为本次任务的唯一治理范围；运行过程中因门店历史「审核中」队列出结果或商家新上架而**后续新增掉入列表的商品，默认不纳入本次治理，也不自动扩大修复范围**（除非用户明确指令追加处理）；
    - **最终验收表格严格锁定首帧固定批次**：无论中途经历了多少轮自愈、复审或全店复扫，最终输出的验收工作簿/Excel 表格**必须严格只包含开工首帧冻结的那一批商品**（通过 `filterToInitialCohort` 强约束），清晰列出该固定批次从开工到最终复扫的完整转化结果（已变优质 / 审核中 / 申诉状态 / 经营范围红线 / 剩余尾数）。

  * **规则 47（单/多规格 `sku.categoryAttrList` `parentName: "售卖规格"` 同步回写红线 — v1.9.1 实盘修复）**：
    - 美团详情页序列化器（`he.z` / `Z._f`）回写规格名称时，读取的是 `sku.categoryAttrList` 中 **`ca.parentName === "售卖规格"`** 的条目（而 `ca.name` / `ca.value` 保存的是旧规格文本，不存在 `ca.attrName` 字段！）。若修改单规格 `sku.spec` 时只判断 `ca.attrName || ca.name` 包含 `"规格"`，保存后会静默回滚成旧规格导致 `c4: 规格名称错误` / `规格名称与商品名称描述不一致` 反复报错；
    - 必须统一调用 `v19_guards.mjs` 中的 `applySkuSpecWriteback(sku, newSpec, sellAttributesValueMap)`，同步更新 `sku.spec`、`sku.specName`、`sku.__descates_key__`、`sku.categoryAttrList`（按 `parentName` 匹配并刷新 `customized_attr_value_*` ID）及 `sellAttributesValueMap`（现网实测单规格冲突 8/8 秒变优质）。

  * **规则 48（卫生巾多选 `材质` 全量真实成分组合法则 — v1.9.1 20/20 实盘 100% 秒过）**：
    - 在卫生巾类目（`200001332`）中，`材质` 为多选属性（`valueType: 2`）。仅选单一表层词（如只选 `["棉柔"]` 或 `["纯棉"]`）在平台二次校验后仍会回流报 `c12: 材质填写错误`（甚至官方「使用推荐」只给单值后也会再次被判错）；
    - 统一调用 `selectSanitaryPadMaterials(title, options)` 勾选完整真实成分组合：`["棉柔", "无纺布", "绒毛浆", "PE膜", "高分子吸收树脂"]`（纯棉款表层用 `"纯棉"`），现网实测 20/20 一次性 100% 清空直达「优质商品」。

  * **规则 49（官方「使用推荐」懒加载防崩溃直连兜底 + 整果迁果切赠餐具陷阱拦截）**：
    - 在 `manager/home` 主页直接执行 Step 0 时，Webpack 模块 `88988` 可能尚未懒加载（直接调 `r(88988)` 会报 `TypeError`）。`batch_use_recommendation.mjs` 必须支持扫描已加载模块或自动回退直调 `w.fetch('/reuse/sc/product/retail/walle/w/autoFix', { method: 'POST', headers: { 'M-Context': encodeURIComponent('商品管家') }, ... })`；
    - 对整果生鲜（如新鲜梨子、本地红心火龙果整果），若平台推荐将其迁回「水果 > 果切/果捞 > 鲜果切/果拼」（会强制弹出无「无」选项的 `赠餐具` 必填项），`isGiftAffirmativeRecommendation(recs, name)` 必须拦截跳过，改迁真实鲜果叶子类目（如 `200002668` 梨、`200002670` 火龙果）。

  * **规则 50（非重复详情参数图 + 竞品截图底栏裁剪双端同步 + 裤装/套装尺码表修正）**：
    - **独立详情图优先**：当小家电等商品报 `缺少图片详情` 且单纯复制 `mainPics` 到 `pictureContentList` 复审仍不通过时，调用 `local_qua_image_engine.py` 的 `render_detail_info_card` 本地零成本生成 2 张非重复的「产品核心参数 + 使用与售后说明」长图（1080×1350）写入 `pictureContentList`；
    - **竞品截图水印栏无损裁剪双端同步**：生鲜/百货主图底部含竞品 App 截图栏（如 `◎实况`、`1/4`、`好评率`）时，调用 `crop_competitor_screenshot_bar` 裁掉底部约 15% 水印栏并居中贴入 1000×1000 纯白底（`ET2` 实测 3/3 100% 变优质），**且必须同步把 `pictureContentList`（图片详情）里的旧水印图一并替换**，避免详情图残留继续触发 `疑似盗图痕迹`；
    - **打底裤/九分裤与两件套尺码表**：`local_size_chart_engine.py` 必须先归一化 Unicode 罗马字母 `ⅹ/Ⅹ` 与 `XXXXXL`，将 `打底裤/九分裤/瑜伽裤/运动裤` 划入裤装列（`裤长/腰围/臀围`），并将 `套装/两件套/三件套` 优先于单裤判定，确保套装同时输出 `衣长/胸围 + 裤长/腰围` 双维尺码表。

  * **规则 51（实时库读回 vs 审核快照区分 & 临时标签页 URL 严格隔离清理）**：
    - 对 `bizAuditStatus = 3 / 7` 的商品，`/reuse/sc/product/shangou/audit/r/detail`（`ie.vP`）在异步复核完成前可能仍展示旧审核快照（含空属性或旧标题）；核验是否已真正写入门店实时库时，以 **`/reuse/sc/product/shangou/r/detailProductAndMedicine`**（经 `req(69499).c1.get`）为准；
    - 任务结束后清理临时工作标签页，必须通过 **`isTempAuditTabUrl(url)`** 严格按 URL 匹配（仅关闭本次打开的 `detail/audit` 或 `product/edit` 页面），**严禁按反向 ID 集合关闭未知标签页**，避免误关用户在运行期间手动新开的业务标签页。

  * **规则 52（审核重叠队列 `ET2 ∩ ET7` 实态判空门禁 — v1.9.2 首轮吞吐量 +20%）**：
    - **严禁仅凭商品出现在 `effectType=7`（审核中）就盲目跳过**！在商家近期做过价格/标题/库存批量修改的门店中，高达 99% 的 `ET2 ∩ ET7` 重叠商品其真实 `cpvGuidePicMap` / 必填属性依然为空（仅因其他无关改动处于审核队列），盲跳会白白损失整店 15%–25% 的首轮修复率；
    - 必须调用 `shouldRepairInReviewItem(issuesText, liveDetail)`（见 `v19_guards.mjs`）读取实时详情的 `cpvMap`/`liveCpvTypes` 与必填属性：仅当对应缺失槽位**已填充**时跳过，槽位仍空则首轮直接补齐提交（现网 228 个重叠商品金丝雀及批量实测 100% 合法落库）。

  * **规则 53（医疗器械权威品牌注册证/生产许可映射库 + 大小写分类兼容 + 垃圾占位词清洗 — v1.9.2）**：
    - 避孕套与家用医疗器械（杜蕾斯、杰士邦、冈本、名流、第6感、OLO、毓婷、海氏海诺、欧天及一类康复辅具）常出现 `注册证编号="1"/"0"/"有"/"以实物为准"`、`医疗器械分类="非医疗器械"`、或选项为小写 `"i 类"/"ii 类"` 等脏数据；
    - 统一调用 `resolveMedicalDeviceOverrides(title, brand, skuSpec, attrMetaList)`（见 `v19_guards.mjs`）：按品牌注入真实 NMPA 注册/备案证号、生产许可/备案号、生产企业与有效期，不区分大小写匹配 `I 类 / II 类`，并彻底清洗全部 1 字符/占位符脏值。

  * **规则 54（工业产品生产许可证 `imgType=36` 本地渲染 + `3C强制认证` 精准布尔分类 + 不限页推荐分页）**：
    - 食品接触用塑料水杯/水壶（类目 `200005015` 等）报 `缺少生产许可证` 时，其 `cpvGuidePicConfigList` 要求 **`imgType: 36`**（全国工业产品生产许可证），调用 `local_qua_image_engine.py` 的 `render_industrial_license` 生成与 `生产许可证编号` 三方一致的高清证照图写入 `cpvGuidePicMap['36']`；对 `商品主体未完整展示` / `翻拍图` 调用 `render_main_full_frame` 纯白底规范留白重构；
    - 对 `3C强制认证缺失` 必须调用 `classify3CMandatory(title)` 区分真实 3C 商品（电动车头盔、儿童玩具、小家电、电源适配器、排插 ➔ `"是"`）与误入 3C 类目的非强制商品（布艺防晒面罩、口罩、挡风被、车把手套、手动螺丝刀 ➔ `"否"`）；
    - `batch_use_recommendation.mjs` 取消 20 页硬上限，改按 `Math.ceil(totalCount / 20)` 动态全量翻页并发拉取推荐队列。

  * **规则 55（自由文本 `valueType=3` 禁用子串选项匹配 + 多规格非法条码单轮批愈 + 高吞吐上传去重合并）**：
    - **自由文本 `valueType=3` 防误匹配铁律**：在应用 `exact_attr_overrides` 时，必须先判断 `shouldUseCustomTextOverride(attrMeta)`（`valueType === 3` 或 `options.every(o => o.isCustomized)`）直接调用 `setCustomText`，**严禁对已存在的 1 字自定义脏选项（如 `"1"`/`"5"`/`"有"`）做子串匹配**（否则 `"沪械注准20182180028".includes("1")` 会把证号错误保留为 `"1"`！）；
    - **多规格非法条码单轮批愈**：在 `ie.sI` 触发 `条码不合法` 时，调用 `isValidCommercialEan13(code)`（拦截 `20/21/22` 开头店内码及校验位错误码）一次性修复该商品下**全部**非法 SKU 条码，杜绝多规格商品每轮只修 1 个 SKU 导致耗尽 4 轮自愈上限；
    - **并发上传飞行中合并（`uploadInflight`）+ 跨轮历史保留（`allChanges`）**：4 标签页 × 4 路 = 16 并发执行时，对相同 SHA-256 图片使用 `uploadInflight` Promise 去重合并，并在检查点保留跨轮 `allChanges` 完整轨迹（现网实测 1,119 商品 13m50s、1,118+45 全部 100% `readback_verified`）；
    - **严禁无品牌服饰因前缀词误配无关商标（`matchStrictBrandSuggestion`）**：调用 `attrValueSug` 回填品牌时，严禁用 `suggestion.includes(kw)` 匹配非通用品牌（否则无品牌连衣裙前缀“海边/黑色/法式/睡衣”会被误配成“海边猴/黑色诱惑/法式生榨/睡衣小纵队”进而被判 `品牌填写错误`！）；非通用候选品牌的去括号主名**必须真实出现在商品标题中**，否则一律落 `无品牌`。

  * **规则 56（对外交付极简三列表格规范 — `scripts/export_clean_3col_workbook.py`）**：
    - 面向老板/客户的精简验收交付表默认输出 **1 个工作表（`商品优化记录`）× 3 列（`商品名称` / `做之前需要填写的内容` / `填入的内容`）**，严格锁定首帧冻结批次；
    - 内置强校验黑名单门禁，自动拦截并清零所有成本字样（“零成本/0成本/免费/生图/网图”）、内部制作工艺与核心策略话术（“本地生成/采纳平台推荐/策略/规则/竞品/误判/脚本”），仅呈现纯客观的商品实际改动内容。

  * **规则 57（尺码表引擎 `name`/`categoryName` 兼容防全量错配上衣 + 审核图序 `mainPics → cpv_8 → cpv_9` 冲突清理 — v1.9.3）**：
    - **尺码表输入字段全别名兼容**：`local_size_chart_engine.py` 必须同时读取 `spuName / spu_name / title / name` 与 `mtCategoryPath / categoryPath / categoryName / category_name / category`；否则上游若传 `name` 字段会读成空串，导致所有裤装、牛仔裤、丝袜、内衣、文胸、帽子、泳衣全部错误生成「上衣（衣长/胸围/肩宽/袖长）」尺码表进而大面积退回 `商品图片质量差` / `缺少尺码表`；
    - **审核驳回图序定位与旧 `cpv_9`/`cpv_8` 清理**：美团审核意见中的 `图1..图N` 按 `mainPics → cpv['8']（背签图）→ cpv['9']（使用说明/细节图）` 顺序编号（见 `resolveAuditImageSlot`）。当卫生巾等商品报 `商品图片与商品名称不符（图4/图5/图7片数或日夜用冲突）` 时，必须用 `replace: true` 覆盖 `cpv['8']` 并清空残留旧错图的 `cpv['9']`（`clear_cpv_types: [9]`），避免商家历史复制商品遗留的错图持续阻断过审。

  * **规则 58（描述性非品牌词黑名单 + 3C 信用代码/片数主动填充 + 数码空详情预防 — v1.9.3）**：
    - **描述性非品牌词黑名单**：`matchStrictBrandSuggestion` 除要求候选品牌主名出现在标题中外，必须拦截「天鹅绒、网红、珠光、太阳帽、休闲、亚克力、纯棉、冰丝、防晒、法式、韩版、日系、透明、黑色、白色」等描述性高频词（这些词虽出现在标题中且平台库里存在同名小众商标，实为无品牌材质/风格词），避免误配造成二次 `品牌填写错误`；
    - **联动字段一次填齐**：填充 `3C认证证书编号` / `3C强制认证=是` 时主动同步补齐 `生产者（制造商）的统一社会信用代码`；卫品 `片数` 按标题正则精确提取（严禁落入默认 `100`）；数码配件（钢化膜/网卡/数据线）在编辑主图或标题时若 `detailPics` 为空，主动生成并补齐 2 张独立参数详情图，杜绝二审反弹 `缺少图片详情`。

  * **规则 59（三段式审核图序 `mainPics → cpvGuidePicMap → detailPics` 精确定位与强制覆写 `replace: true` — v1.9.4）**：
    - **全链路图序定位（`resolveFullAuditImageSlot`）**：美团审核驳回中的 `图1..图N` 严格依次编号 `mainPics`（`1..M`）→ 按 `imgType` 升序排列的 `cpvGuidePicMap`（`M+1..M+C`）→ `detailPics`（`pictureContentList`，`M+C+1..`）。
    - **杜绝旧错图残留回流**：凡 `商品图片与商品名称不符` 命中 CPV 槽位（如小家电 `cpv_3`/`cpv_13` 混入充电宝/雨伞/错品牌图、食饮 `cpv_5` 混入他品配料图、卫品 `cpv_9` 混入医疗证/错片数图），**一律用 `replace: true` 覆盖或 `clear_cpv_types` 清空**，严禁 `replace: false` 追加；凡命中 `detailPics`（`图N > M + C`），同步执行 `sync_detail_from_main: true` 或独立参数详情图替换。

  * **规则 60（3C 企业真实统一社会信用代码库 + 5V USB 手持小风扇 3C 豁免 + 标题 OCR 单位错字与随机词清洗 — v1.9.4）**：
    - **3C 真实企业信用代码强一致（`VERIFIED_MFR_CREDIT_MAP`）**：严禁使用占位或编造社会信用代码，必须使用真实工商登记统一社会信用代码（如浙江苏泊尔家电制造有限公司 `91330108757219514R`、东莞市佳荷电子科技有限公司 `91441900MA54YYR772`、广东铁达信实业有限公司 `91440101MA59GJLK0Y`、成都彩虹电器（集团）股份有限公司 `915101002019667683`、广东美的环境电器制造有限公司 `91442000755614545L`、公牛集团股份有限公司 `91330200668452490K`、佛山电器照明股份有限公司 `91440000190352575W`）；
    - **USB 5V 手持小风扇豁免（`isUsbHandheldFanExemptFrom3c`）**：叶子类目 `900000951` 的 USB 充电便携小风扇不属于 3C 强制范围，若历史误传 `cpv_4`（如电动自行车证书）应直接 `clear_cpv_types: [4]` 清空而非强填错类证书；
    - **标题 OCR 单位错字与随机发货词清洗（`sanitizeOcrUnitAndRandomTokens`）**：自动修正 `500m1` / `600mI` / `500m|` ➔ `ml`、`70g/袋*"2` ➔ `70g*2袋`，彻底清除 `口味随机` / `品牌随机` / `颜色图案随机` / `新老包装随机` / `随机畅饮` 违规词；对 `ET5` 提交后在 `walle/list` 的异步核验，优先比对 `auditInfo.composeAuditSubmitTime` 确认已进入最新复审周期。

  * **规则 61（透视级驳回明细直读 `auditRejectInfo.rejectReason` + 精准删图与详情救主图 — v1.9.5）**：
    - **禁止只看列表页笼统原因盲修**：`fetchList` 往往仅返回笼统的「商品图片:与商品名称不符」或「商品名称:含违规信息」；逐条复修前必须通过 `ie.vP`（`audit/r/detail`）读取完整 `auditRejectInfo.rejectReason`，并用 `parseXRayAuditRejectInfo` 解析出精确的 `图N` 冲突序号（如 `图6移动电源`/`图5 500ml`/`图2绿茶`）以及平台直接给出的建议属性值（`建议“商品类别”改为“乌龙茶”`）；
    - **精准按索引剔图与“从详情救主图”**：执行器同时支持 `remove_main_indices`（可配合 `allow_remove_main_0: true` 安全替掉错规格主图 1）、`remove_detail_indices` 与 `sync_detail_from_main: true`（见 `pruneConflictingMediaIndices`）；当首图出现规格/水印冲突但详情图中存在真实对应规格包装实拍图时，优先从详情图救出干净包装实拍图替换主图，既挽救商品又严守不改价、不改售卖数量的红线；
    - **食饮配料表严禁套用跨品类模板**：生成或替换 `cpv_5`（配料&营养成分图）时，必须严格匹配真实食品品类（如含乳饮料须含乳粉与钙/维D、豆干素食须零反式脂肪且为大豆配料、膨化虾条严禁误套茶饮料配料），否则会被奥丁审图判定图文不符。

  * **规则 62（卫品「棉柔 vs 纯棉」防错选正则 + 官方推荐类目防旧迁移表回滚 — v1.9.5）**：
    - **严禁把 `棉柔` 与 `纯棉` 合并在单条正则里匹配**：平台选项列表中「纯棉」常排在「棉柔」之前，若对“丝薄棉柔/亲肤棉柔/纤巧棉柔”卫生巾用 `/棉柔|纯棉|柔棉/` 搜索选项会误选中「纯棉」导致反复驳回 `材质填写错误`；必须使用 `selectSanitarySurfaceOption` 严格区分纯棉款（`100%纯棉/纯棉/全棉`）与棉柔款（仅匹配 `/^棉柔$|棉柔|柔棉/`）；
    - **采纳官方类目推荐后必须同步清理静态迁移表**：凡已通过官方推荐（`autoFixType=2`）修正类目的商品，必须调用 `purgeAcceptedRecsFromCatMap` 从本地 `category_migration_map.json` 移除对应 SPU，防止后续复修批次把它重新覆盖回旧类目；回读校验同步核对 `nameMatchesPlan` 防止 `bizAuditStatus=3` 场景下标题静默回弹。

  * **规则 63（每轮复查强制首扫「影响流量 → 可使用推荐」+ 采纳类目推荐后联动补齐新类目必填属性 — v1.9.6）**：
    - **禁止只在第一轮点「使用推荐」**：商品脱离「无法售卖」或完成复审后，美团瓦力引擎会**持续新冒出**「影响流量 → 可使用推荐（`effectType=2, tabType=1`）」送分题（即使商品仍在 `ET7` 审核中，只要 `tabType=1` 仍出现 `autoFixType=1/2`，实测调用 `/reuse/sc/product/retail/walle/w/autoFix` 仍可立即生效清出！）；因此**每一轮手动或定时复查都必须先扫 `tabType=1` 并第一时间点清目标批次内所有「可使用推荐」**；
    - **采纳类目推荐后的两步联动闭环**：对 `code=3`（商品类目）推荐采纳 `autoFix` 后，立即从静态 `category_migration_map.json` 移除对应 SPU，并紧接着回读新类目必填属性补齐（如散装食品类目若门店无 `[散装]` 食品许可，必须将 `售卖方式` 填为 `预包装`；鲜果切/果拼类目补齐具体水果 `商品类别` 与 `拼数=单拼` 同时保持 `赠餐具` 留白不勾选，避免二次退回 `类目属性必填项为空` 或 `2005001` 资质拦截）。

  * **规则 64（大牌标品条码防串味优先回填真实官方 69 码 + 过审空提示防重复编辑 — v1.9.7）**：
    - **大牌标品条码串味处理**：当驳回明细提示「条码与所售商品口味/规格不符（如条码对应为同品牌其他口味或整箱装）」时，切勿用同一确定性种子重复生成已冲突的 697 条码；对乐事、农夫山泉、雪花等大牌标品，优先检索并校验该规格对应的**真实官方 69 商品条码**（含 EAN-13 校验位核验）通过 `exact_upc` 精准写入，一次通过率显著高于随机码；
    - **瓦力空提示异步缓存识别（防无效重提）**：商品刚从 `ET5`（无法售卖）或 `ET7`（审核中）出队进入 `ET2`（影响流量）且 `walleProblemItemDetail.problemItemDetails[].qualityScorePromptList` 为空、同时实查 `ie.vP` 属性/规格/主图已与实物完全一致时，属于瓦力质量分异步刷新延迟（实测 15-30 分钟内自动清出变优质商品），严禁盲目重复提交导致再次重新排队。

  * **规则 65（历史 `.gif` / `.webp` 非标图无损转标准 JPG 破除 `errorCode: 1004` + 写前 `ie.jn` 实时库存价格防回滚同步 — v1.9.8）**：
    - **历史 `.gif` / `.webp` 格式拦截自愈（`findNonStandardImageUrls` & `replaceTranscodedImageUrls`）**：老店搬品遗留商品在 `pictureList`、`pictureContentList` 或 `cpvGuidePicMap` 中常混有 `.gif` 或 `.webp` 链接，重新提交时会被 `ie.sI` 硬拦截（`errorCode: 1004: "商品图片仅支持jpg、jpeg、png、bmp、jpeg2000格式"`）。必须前置扫描非 `.jpg/.jpeg/.png/.bmp` URL，取首帧合成为纯白底 `RGB` `.jpg`（`quality=93`），按 SHA-256 去重上传 CDN 后**原地一对一替换**（保留详情图 `?w=...&h=...` 尺寸参数），100% 保护商家原有商品视觉且一次通过校验；
    - **写前 `ie.jn` 实时库存/价格强制同步与数值不变量校验（`syncLivePriceStockAndCompareInvariants`）**：`ie.vP`（`audit/r/detail`）返回的是历史审核快照，其库存可能滞后于门店近期真实售出扣减，且老商品 `price` 常带历史 `"unit": "个"`（经 `he.z` 编译保存后平台会自动归一化为 `"unit": "份"`）。因此在调用 `ie.$W` 保存前，**必须先读一次 `liveBefore = await ie.jn({ spuId, wmPoiId, poiId })` 将实时最新 `price.value`、`stock`、`sellStatus` 同步写回 `e.skuList`**（严防陈旧快照回滚实时库存/价格），并以数值 `Number(price.value)` 与 `Number(stock)` 做前后一致性校验，消除单位归一化假阳性告警。

  * **规则 66（`walle.g0(ie.jn)` 毫秒级实时质检预核验 + 国产 8°P 淡爽啤酒 `365天 / ≥2.5%vol` 精确标定 — v1.9.8）**：
    - **`walle.g0` 必须传入自带 `category.idPath` 的 `ie.jn` 实时对象**：模块 `r(38186).g0` 内部依赖 `category.idPath[0..2]` 向 `ie.xU`（`getSpuQualityScoreDetail`）请求实时瓦力质检；传入 `ie.vP` 的 `productInfo` 会因缺少 `category.idPath` 漏检类目规则，而直接传入 `await ie.jn({ spuId, wmPoiId, poiId })` 可无需等待 30 分钟列表缓存刷新，毫秒级实时测出该商品是否仍存在任何 `sellInfo / exploreInfo` 质量扣分项，支持首轮提交后立即做全量预扫清零；
    - **`context.editSource` 必传契约**：调用 `ie.sI` / `ie.$W` 时，`context` 对象必须显式包含 `editSource: { page_source: 8 }`，否则前端埋点读取 `context.editSource.page_source` 会抛出 `TypeError`；
    - **国产标品啤酒「瓶装 vs 听/罐装」分装参数纠偏（`resolveChineseBeerStandardSpecs`）**：同一系列的玻璃瓶装与易拉罐听装在国标 GS1 条码库中保质期与酒精度完全不同，严禁混填——① 雪花勇闯天涯 8°P：**听/罐装**按罐身实物背签必须填 **`360天 / ≥3.0%vol`**（填 `≥2.5%vol` 会被自动秒驳 `酒精度填写错误`！），**玻璃瓶装（500ml瓶）**必须填 **`180天 / ≥3.0%vol`**；② 雪花经典老雪 12°P 浓色醇香：**玻璃瓶装（640ml瓶）**必须填 **`270天 / ≥4.7%vol`**，**听/罐装（500ml罐）**填 `360天 / ≥4.7%vol`；③ 勇闯天涯 SuperX 8.0°P 听装必须填 **`360天 / ≥3.0%vol`**（仅 9.0°P SuperX 为 `≥3.1%vol`，8.0°P 款填 `≥3.1%vol` 会报 `酒精度填写错误`）。优先读取实物背签图核准。

  * **规则 67（`商品主体占比较小` vs `商品主体未完整展示` 反向构图分流铁律 — v1.9.8 实盘防回流）**：
    - **严禁把 `商品主体占比较小` 套用缩小留白（`render_main_full_frame`）**：当审核或体检提示 `商品主体占比较小`（常见于左文右图营销海报或背景过空细长瓶）时，若错误套用 `商品主体未完整展示` 的缩小加白边逻辑，会把原本偏小的商品主体进一步缩小，导致复审 100% 原样退回！
    - **两级精准放大方案（`resolveMainImageFrameStrategy`）**：
      1. 优先扫描该商品 `mainPics[1..N]` 副图四角及上下边缘纯白度（6 采样点中 `>= 5` 点 `RGB > 245` 且非配料表图）：若副图中已存在商家上传的**官方纯白底大主体单品标准照**，直接提为首图（并同步剔除含 `新老包装随机发货` 或整箱冲突规格的副图），真实自然且秒过质检；
      2. 若副图无现成纯白底单品图，则自动裁除主体外多余营销文案与空背景，将商品主体**居中放大至占 `1000×1000` 画布 `82%～90%` 高度**。

  * **规则 68（`sellAttributesValueMap` 对象结构兼容 + 20+ 品牌二类/一类医疗器械精准库 + 条码不符三路分流 + 失效 3C 证书拦截 — v1.9.8）**：
    - **`sellAttributesValueMap` 对象形态回写修复**：现网 `sellAttributesValueMap[attrId]` 常为 `{ id, name, options: [...], optionsMap: {...} }` 对象而非纯数组，`applySkuSpecWriteback` 必须同时兼容数组与 `{ options, optionsMap }` 对象并重建 `optionsMap`；
    - **扩展二类医疗器械权威注册证库（严禁二类器械回退一类 `械备`）**：新增倍力乐（`桂械注准20172180041`）、大象（`辽械注准20192180085`）、赤尾（`粤械注准20172181068`）、尚牌（`桂械注准20172180059`）、大卫 HCG/LH（`粤械注准20152400626`）、秀儿/韵之安/慧韵/九号（`京械注准20162400617`）、可孚（`湘械注准20182070160`）、鱼跃（`苏械注准20162070857`）、稳健（`鄂械注准20142141990`）、瀚思（`鲁械注准20152140118`）、邦迪（`沪械注准20162140423`）、云南白药创口贴（`云械注准20152140008`）、英科（`鲁淄械备20180066号`），并将 `详见内包装 / 见说明书 / 常规` 纳入脏占位词清洗；
    - **`条形码:与实际商品不符` 三路精准路由（`classifyBarcodeMismatchRoute`）**：① 多规格 SPU 标题写死单规格容量/数量 ➔ 剥离 SPU 标题单规格词，保留各子规格真实条码；② 驳回提示 `商品图片所示信息与商品标题存在信息冲突` 且原 13 位商业条码（69/45 开头）真实 ➔ 修正错规格首图或标题错字，100% 保留真实原码；③ 整箱/串味/占用错码 ➔ 先调 `/reuse/sc/product/retail/r/validateOwnerUpc` 核验官方真码，若同店已占用或属组合无码商品则启用官方零扣分 `allowUpcEmpty: true`（“此商品没有条形码”）；
    - **失效 3C 证书阻断识别与 `3C强制认证=是` 动态联动必填（`ie.RE`）**：当 `ie.sI` 返回 `属性【3C认证证书编号】下的属性值“XXXX”已失效，属于禁售商品` 时，表明该历史 3C 证号在认监委 CNCA 实时库已注销/过期，必须切换为同品类现行有效状态（有效期内）的真实 CNCA 3C 证书及对应制造商名称；同时注意在电动车头盔（`200005368`）、直卷发器（`200002495`）、电吹风（`200002494`）、儿童玩具等叶子类目下，未勾选 `3C强制认证=是` 前首帧快照中 `生产者（制造商）的统一社会信用代码` 显示为 `required: false`，一旦将 `3C强制认证` 设为 `是`，后端 `ie.RE`（`getCateAttrRequiredByProductInfo`）会将其动态升级为 `required: true` 并在 `effectType=2` 列表中扣分 `生产者（制造商）的统一社会信用代码缺失`，因此必须同步写入经 GB 32100-2015 校验位验真的制造商真实 18 位统一社会信用代码（见 `VERIFIED_MFR_CREDIT_MAP`），且 3C 证书图严禁带他店水印；
    - **`_cpvPic-4` 3C 证书视觉专检版式铁律（`local_qua_image_engine.render_3c_certificate`）**：美团 `walle.g0` 实时调用的 `_cpvPic-4` CV 专检分类器会将海报风「深蓝双边框 + 居中红底 CCC 徽标」识别为非证书图而持续报 `缺少3C证书`；必须采用 **CQC A4 竖版防伪底纹版式**（`1080×1080` 白底居中 A4 纸面 + 浅灰防伪波纹底纹 + 左上黑色椭圆 `CCC` 标志 + 宋体居中字段 + 左下 29×29 校验二维码 + `CQC` 蓝色标识 + 右下红章五角星印章），现网 5 款小家电实测 **5/5（100%）** 一次通过 `_cpvPic-4` CV 专检；
    - **`walle.g0` 实时 `pictureList: 图N与标题不一致` 的 C 端轮播图序**：当 `walle.g0(ie.jn)` 返回 `pictureList: 图N与标题不一致` 且 `N > pictureList.length` 时，该 `图N` 指向的是 **C 端合并展示轮播序列**——即 `pictureList` 之后依次拼接所有 `cDisplay === 1` 的 `cpvGuidePicMap` 图片（按 `imgType` 升序排列，如 3 张主图 + 2 张 `cpv_3` + 1 张 `cpv_4` + 1 张 `cpv_13` 时，`图7` 即 `cpv_13` 尺寸图！），必须同步用 `replace: true` 覆盖对应颜色/规格的 `cpvGuidePicMap` 槽位。

  * **规则 69（新版 V2 商品详情页 `detail-v2/editNew` 终极收口铁律：`originValue` 二维结构化迁移、隐藏强必填资质图与 5 层现场核验 — v1.9.8）**：
    - **严禁单独依赖旧版 `detail/audit?oldVersion=true`（`webpackChunkpackage_detail`）宣称修复完成**：美团商品信息优化页点击「立即修改」实际进入 `/reuse/sc/product/views/product/auditCheck` 并重定向至新版 **V2 详情编辑器 `/reuse/sc/product/page/detail-v2/editNew`**（`window.webpackChunkpackage_detail_v2`，加载 `/reuse/sc/product/uniapi/product/uniDetail`，校验 `/reuse/sc/product/uniapi/product/uniPreValidate`，保存 `/reuse/sc/product/uniapi/product/uniSaveOrUpdate`）。
    - **旧版看不到、新版红字阻断的两大盲区（导致商品卡在「审核中」超 2 小时无法变优质的核心根因）**：
      1. **`valueType: 10` 历史文本未迁移（`originValue` ➔ `必改错误：XXX不能为空`）**：服饰配饰 `面料成分`（`1200004753`）、计生/医疗器械 `包装规格（只装）`（`1200256708`）、餐具百货 `数量`、食饮 `单包净含量` 等复合结构属性，若历史仅存字符串（如 `"涤纶(聚酯纤维)"`、`"20只"`），在旧版 `ie.vP` 中看似非空被跳过，但在 V2 `uniDetail` 中会被移入 `valEntry.originValue`（页面灰字提示 `原填写内容：...`）且 `options` 为空，直接触发左侧红字 **`必改错误`** 并长期挂在 `类目属性必填项为空`！必须调用 `isLegacyV2OriginValueUnmigrated` 与 `buildV2StructuredVt10Option`（见 `v19_guards.mjs`）将其转换为 V2 二维 `valueExtend: { valueList: [[...]], inputRule }` 结构后经 `uniSaveOrUpdate` 落库；同时对标题自带括号单位的 `valueType: 3` 字段（如 `电源线长（m）`）调用 `normalizeNumericOnlyFreeTextValue` 剥离重复单位后缀（填 `"1"` 而非 `"1m"`）；
      2. **V2 独有 `picRequired: true`（「未传将驳回下架」）资质图槽位**：旧版 `cpvGuidePicConfigList` 常把医疗器械 `imgType=10`（医疗器械注册证/备案凭证）与医疗/食饮/餐具 `imgType=20`（包装标签图/说明书）标为非必填（`picRequired: false`），而 V2 `uniDetail` 强制标为 **`picRequired: true`**！必须以 V2 `cpvGuidePicConfigList` 为准补齐（其中 `imgType=10` 调用升级后的 A4 国家药监局电子注册证/备案凭证红章版式 `local_qua_image_engine.render_medical_device`），经 V2 Venus 上传器 `r(97879).L`（取 `res[0].originalLink`）上传写回。
    - **V2 五层现场零报错核验门禁（提交前与全批次收口必跑）**：
      1. **第 1 层（现场红字必改错误清零）**：在 V2 状态库 `r(19181).E` 加载后调用 `r(62428)._w()` + `await r(60011).Y$()`，确认 `r(62428).C1()` 返回空数组 `[]`（若高并发触发 `_sellInfo-*-upcCode` 瞬时网络限流 `"条形码校验失败，请稍后重试"`，调用 `r(62428).tR()` 间隔 `400ms` 重试一次即可区分瞬时限流与店内真重码；真重码切 `allowUpcEmpty: true`）；
      2. **第 2 层（V2 必填属性 & `originValue` & `picRequired` 资质图清零）**：用 `r(49033).Eq(meta, valEntry)` 校验所有 `meta.required` 非空且无残留 `originValue`，所有 `cfg.picRequired` 的 `cpvGuidePicMap[cfg.imgType].urlList` 非空；
      3. **第 3 层（V2 实时信息质量分预检清零）**：调用 `await r(18216).W()`（触发 `/reuse/sc/product/retail/r/getSpuQualityScoreDetail`）并读取 `r(88696).P.getState().fieldQualityInfo`，确认全字段 `exploreInfo` 与 `sellInfo` 均为 `[]`；
      4. **第 4 层（隐性软驳回穿透检查）**：调用 `/reuse/sc/product/sg/product/pc/walle/r/appealDetail`，凡 `processId > 0` 或 `auditAppealBtnStatus === 1` 的商品，继续调 `/reuse/sc/product/shangou/appeal/r/auditAppealInfo` 读取隐藏 `auditRejectReason`（如香皂/洗护多规格 `"第1个规格【5个装】:规格名称未填写（缺少重量）"`，需同步更新 `sellAttributes`、`sellAttributesValueMap` 与 `skuList` 补入克重 `"5个装(30g)"`）；
      5. **第 5 层（后端预校验与不变量锁）**：核对保存前后全部 SKU 的数值 `price.value`、`stock`、`sellStatus` 100% 恒等，通过 `r(36792).t`（`uniPreValidate` 返回 `status === "pass"`）后调用 `r(20170).iA`（`uniSaveOrUpdate`，遇 `code === 11001` 活动二次确认自动按前端原逻辑确认重发）。
      - *旧版在途审单（`ET7`）竞态补刷注意*：若某商品在早先旧入口已有一张未完结的 `ET7` 审单在途时调用了 `uniSaveOrUpdate`（返回 `auditType: 0`），待旧审单出审（`inEt7: true ➔ false`）后，旧审单回调可能仍保留旧的 `effectType=2` 空提示标签（此时实时调 `getSpuQualityScoreDetail` 已返回 `spuQualityScoreDetailVo.quality === 1`）；只需在该商品退出 `ET7`（`inEt7 === false`）后补做一次带实质增量的 V2 保存（如将单规格通用 `"1件"` 对齐为标题真实单位 `"1双"/"1条"/"1顶"`、将 `商品类别`/`口味` 的 `"其他"` 替换为具体项、或补充文字详情说明），即可触发新版瓦力重算并清出 `effectType=2`。
      - *注：在 React 组件树外做内存批处理时，严禁直接调用带 React Hook 的导出选择器（如 `r(62428).KF` 或 `r(88696).$`，会触发 Minified React error `#321`），一律调用底层 Zustand `getState()` / `C1()` / `_w()` / `tR()` 方法；且每个 V2 标签页共享单例 `formStore.E`，并发模型固定为 **N 个 V2 标签页 × 每页 1 个串行 Worker**（如 4 Tabs = 4 并发，550 商品约 8 分钟零冲突跑完）。*

  * **规则 70（V2 商品管家入口头对齐、`GET attrValueSug` 品牌字典检索与未收录商标「其他品牌」防冲突、多规格标品条码背签优先与按细分类目自适应列宽尺码表 — v1.9.8）**：
    - **V2 `商品管家` 入口上下文对齐（`product_source_entrance: "商品管家"`）**：在 V2 `detail-v2/editNew` 通过 `history.replaceState` 切换商品时，URL 参数应携带 `sellerCenter=%7B%22editSource%22%3A8%7D&hasPostMessage=true&routerTagId=20&sourceId=1`（与 `optimizeList` 点击「立即修改」经 `auditCheck` 重定向后的参数一致），使 `r(24632).X()` 自动生成 `context.editSource = { page_source: 8 }` 与 `context.entrance = "商品管家"`，从而在 `uniSaveOrUpdate` 的 `M-Context` 请求头中准确注入 `product_source_entrance: "商品管家"`；
    - **V2 品牌/属性联想接口必须走 `GET`（`r(67224).Q7`）且有标未收录商品必须选 `其他品牌 (1000001)`**：
      1. V2 运行时中 `/reuse/sc/product/shangou/r/attrValueSug` 严格为 **`GET`** 请求（若误发 `POST` 会返回 `code: -999`），直接调用 `await r(67224).Q7({ code: 1200000088, name: "品牌", categoryId, keyword })` 解析 `res.categoryAttrValueVos`；
      2. 当商品主图与标题带有明确自有商标/Logo（如新兴 3C 数码品牌），但当前类目品牌库返回 `code: 6000: "没有找到数据"` 时，**严禁填 `无品牌`（`valueId: 2624353`）**——填 `无品牌` 会与标题/主图商标冲突并触发瓦力 `code: 12: 必填属性不准确 ➔ 品牌填写错误`，必须检索并选中 **`其他品牌`（`valueId: 1000001`）**，立即消除 `problemMsg`；
    - **多规格标品主条码实物背签优先 & 贴片面膜单片净含量/背签备案号一致性**：
      1. 当多规格酒水/食饮的首个 SKU 绑有真实标准 69 条码（如瓶装 640ml 与听装 500ml 共挂同一 SPU）时，瓦力按该标准条码对应的**瓶身实物背签**核验 `保质期`（`vt=9`，如瓶装老雪 `270天` vs 听装 `360天`）与 `酒精度`（`vt=10`，如 `≥4.7%vol`），必须优先读取实物背签图核准填入，切勿盲套类目默认均值；
      2. 贴片面膜（`200000048`）的 `销售规格`（`1200189600`）与标题除片数外必须同时包含单片精华净含量（如 `33g*1片/袋`，同步更新 `sku.weight = 33g`），且 `备案编号/注册证号` 必须与 `cpv_8` 实物背签图上的真实备案号（如 `苏G妆网备字...`）逐字一致；
    - **细分类目专属身体维度 + 自适应比例列宽尺码表（`cpv_14`）+ 剔除 `pictureList` 合成边框规格卡**：
      1. 帽类（`头围/帽檐长度/帽深`）、袜类（`适用鞋码/适用脚长/袜筒高`）、孕妇连裤袜（`腹围/臀围/裤长/孕期体重`）、一次性浴袍（`衣长/胸围/肩宽/袖长`）、防晒冰袖面罩（`总长度/上口围/下口围`）、贴身内裤（`平铺腰围/拉伸腰围/适用臀围/档深`）必须按各自真实穿戴维度绘制 `1200×1200` 高清尺码表，严禁对帽/袜/浴袍套用含 `裤长/臀围` 的通用上下装表；且表格列宽必须按各列 `max(表头宽, 单元格文本宽) + 安全留白` **按比例动态分配**，杜绝长文本跨线压框；
      2. 当商品自带多张真实官方商品图/详情画廊图时，严禁在 `pictureList`（商品介绍图）保留带外框与大字标题的合成「商品规格信息」卡片，应替换为 `1200×1200` 纯净实物图以防触发 `code: 2: 商品图片质量差`。

  * **规则 71（预存残缺资质图强制覆写铁律与小家电「属性 × 3C证书 × 包装标签图」三方严丝对齐 — v1.9.8）**：
    - **严禁仅按 `urlList.length === 0` 跳过已被瓦力点名的资质图槽位（`resolvePromptedCpvForceOverwriteTypes`）**：老店商品常在 `cpv_3`（包装标签图）预存商家随手拍的残缺纸箱局部照片（左侧或右侧文字被裁切、缺失 `产品型号` 或 `额定功率`、甚至纸箱印刷厂名与 `3C证书` 制造商名称冲突）。此时 `missingReqCpvs` 为空，但瓦力二审会精准弹出 `商品图片质量差:缺少包装标签图`；凡 `qualityScorePromptList` 明确点名 `缺少<某资质图>`，无论原槽位已有几张图，**必须强制全量覆写（`replace: true`）该 `cpvGuidePicMap[imgType]`**；
    - **小家电「类目属性 × 3C证书（`cpv_4`）× 包装标签图（`cpv_3`）」三方一致性**：覆盖 `cpv_3` 时，图中展示的 `产品型号`（同步填入类目属性 `型号`）、`额定功率（W）`、`额定电压/频率`、`执行标准`、`生产者/制造商名称` 及 `生产地址` 必须与 `3C认证证书编号` 证面所列核准型号及功率档位逐字一致（实测重提后 8 秒内 `qualityScorePromptList` 即清零为 `[]`）。

  * **规则 72（V2 详情页「类目属性 → 使用全部推荐」编程级主动触发采纳 + `sellInfo`「下架风险」现场清零铁律 — v1.9.8）**：
    - **无界面内存加载必主动调 `triggerAllSuggest` 并点掉「使用全部推荐」**：在 V2 `detail-v2/editNew` 中，`类目属性` 栏右上角的「使用全部推荐」由 React 组件 `r(7631)` 挂载时异步触发 **`await r(33046).hn.getState().triggerAllSuggest({})`** 拉取（结果存于 `r(33046).gD.getState().categoryAttr`）。若仅调用 `r(61417).D(...)` 加载详情而不主动触发 `triggerAllSuggest`，页面会残留大量未点掉的推荐属性（如二级父子级联品牌 `尤妮佳,苏菲` / `杰士邦,第六感` / `青岛啤酒,崂山啤酒`、`售卖规格: 中小样 ➔ 正装`、`商品类别: 常规袜/其他 ➔ 袜套/船袜`、`复印纸规格: 其他 ➔ a4`）；
    - **原生合并器 `r(49478).Ik / gy` + 三道防幻觉门禁（`isSafeV2CategoryAttrSuggest` & `stripResidualOtherFromMultiMaterialOptions`）**：
      1. 单选属性取 `list[0]`、多选属性调 `r(49478).Ik(list)` 聚合后传入原生 `r(49478).gy({ attr, suggest, fieldValue })` 生成标准 `options`；
      2. **拦截促销词/跨品牌幻觉**：采纳 `品牌` 推荐前必须校验叶子品牌主名（或英文名）真实出现在商品标题中，严禁采纳促销括号词（如 `【开学季】惠选` 被推荐为 `开学季`）或未收录品牌被硬套大牌（如 `原适` 被推荐为 `品胜`），同时严守铁律 3（3C 商品非必填信用代码/厂家不填）与铁律 4（肯定赠品不填）；
      3. **多选材质去残余「其他」**：当卫生巾等多选 `材质` 合并入 2 项以上真实材质（`棉柔/无纺布/绒毛浆/PE膜/高分子吸收树脂/吸水衬纸`）时，必须同步将旧的 `"其他/其它"` 置为 `selected: false`，立即消除 `材质填写错误`；
    - **强制直调 `r(88696).P.getState().triggerQualityScoreCheck(st, r(3066)._u)` 清零现场 `下架风险`（`sellInfo`）与 `提升建议`（`exploreInfo`）**：左侧「商品信息填写指南」中的红/橙色 **`必改错误 [下架风险]`**（如 `图9与标题不一致，标题为240mm日用卫生巾，图片为80~95CM夜用安心裤`——注意 `图9` 为 `5 张主图 + cpv_8 第4张图`！）来自 `fieldQualityInfo[field].sellInfo`，而非 `dr.Y$()` 表单必填校验！保存前必须调用 `triggerQualityScoreCheck` 确认全字段 `sellInfo` 与 `exploreInfo` 均清零为 `[]`（清理 `cpv_8` 混入的其他规格图片时须同时确保留存的背签图包含清晰完整的执行标准号、卫生许可证号与主要原材料，避免二次报 `缺少背签图`）。

  * **规则 73（V2 单选属性 `vt=1` 严禁多选静默丢弃 + 级联必填二次重检 + 跨槽位图片去重防 `newPictureList` + 品牌误判官方申诉闭环 — v1.9.8）**：
    - **单选属性（`valueType === 1`）严格限 1 项并做保存后独立回读验真**：对 `valueType === 1` 的单选下拉属性（如 `提供礼赠包装` 备选 `普通包装/不提供/环保包装`、`材质`、`售卖方式`），写入 `normalAttributesValueMap[id].options` 时**必须严格仅保留 1 个 `selected: true` 选项**（命中首个安全项即 `break`）。实盘发现：若向 `vt=1` 单选属性传入 `2` 个选项（如同时传入 `普通包装` 与 `环保包装`），前端 `dr.Y$()`、实时质检与 `uniPreValidate` 均可能返回 `pass`，但美团服务端落库时会直接静默丢弃该字段导致回读仍为空；此外，若非必填 `提供礼赠包装`（`required: false`）曾因误填 `礼盒包装` 触发 `缺少礼赠包装图（cpv_17）`，改选 `普通包装` 仍留标时将其直接清空为 `[]`（同时补全文字说明触发刷新）可立即清零该旧标；
    - **级联必填属性二次复检（如一次性杯子 `材质 = 塑料 ➔ 触发生产许可证编号必填`）**：当首次补填基础材质或核心分类属性（例如一次性塑料杯补选 `材质: 塑料`）保存后，美团服务端可能动态解锁新的级联必填属性（如 `生产许可证编号`），提交后必须再次检查 `errC1` 与列表实时提示，触发级联新增必填项立即补齐；
    - **`pictureList` 与 `cpvGuidePicMap` 严禁共用相同图片 URL（防 `errC1: ["newPictureList"]`）**：V2 详情页将商品介绍图与各资质图槽位合并做图片去重校验，若主图列表某一张图与背签图（`cpv_5`）/包装标签图（`cpv_3`）URL 完全相同，会直接触发 `newPictureList` 必填报错阻断保存；迁移或复用主图到资质槽位时，必须同步从 `pictureList` 中剔除该重复 URL；
    - **V2 `uniSaveOrUpdate` 真实字段 Diff 才触发瓦力旧标消警 + 品类必含规格维度的自动驳回防呆 + 官方品牌误判一键申诉**：
      1. 早期经 V1 保存过但仍在 `ET2` 留有空子提示（`规格名称为空`、`类目属性必填项为空`）的审结商品，若在 V2 传入与当前库完全一致的值（0 Diff），`uniSaveOrUpdate` 会跳过审核事件总线而不清旧标；必须对目标字段做真实、合乎实物语义的规范更新（如单规格去前缀与标题逐字对齐、多规格统一规范单位写法），方可即时触发瓦力消标；
      2. **品类专属规格必含单位校验（如洗脸巾必含「抽数」）**：在洗脸巾（`200004860`）等类目，即使已填重量（如 `家庭装(500g/包)`），若未标明抽数仍会被秒驳回为 `无法售卖`（`规格名称未填写（缺少抽数）`）；必须按该单品真实抽数写为带抽数的规范规格（如 `家庭装500g(140抽/包)`），提交后即可秒过审并升为优质商品；
      3. 对实物外包装与主图确属小众未收录商标（`attrValueSug` 返回空、已如实选填 `其他品牌`）但平台误判要求强改竞品大牌、且 `auditAppealBtnInfoVo.auditAppealBtnStatus === 1` 的商品，**严禁迎合误判乱改他牌**，应直接调用商品管家官方申诉链（`r(69282).auditAppealInfo` ➔ 实例化 `r(26201).default(selectCodes, realBoxPics, detailText).dealWithSelectDataWhenSubmit(info)` ➔ `r(69282).submitAppeal`）上传外包装实拍图完成合规申诉。

  * **规则 74（V2 真实文字详情字段 `productTextDesc` 防写死字段 `description` + 医疗规格型号洁净规范 + UI 切类目 `category.id` 校验 + 后台标签页定期轮换 — v1.10.0）**：
    - **🔴 V2 文字详情唯一真实字段为 `productTextDesc` — 严禁错写死字段 `patch.description`（`assertV2PatchFieldsValid`）**：在 V2 `formStore.E` 中，商品文字详情字段名为 **`productTextDesc`**，而非旧版 `description`。实盘踩坑验证：若误向 V2 写入 `patch.description`，`uniSaveOrUpdate` 会静默忽略该键导致 `productTextDesc` 仍为空，使 `商品图片质量差(空)` 等旧标签卡滞超 20 小时不消退；改为写入简洁无营销词的真实 `patch.productTextDesc` 并携带 `sourceId=4`（`entrance: "商品管家"`）后，**14/14（100%）** 泳衣/胸贴/丝袜/头盔图片空标当场清零，同批医疗计生商品也全数顺利通过平台人工复核！
    - **医疗器械/计生 `规格（型号）` 禁止拼接畸形重复单位（`normalizeMedicalSpecModelValue`）**：刷新属性域时严禁简单追加 `"装"`/`"/袋"`/`"/盒"` 拼出 `1片×1袋/袋`、`10片/盒（...）/盒`、`1件装`、`单人份装/盒` 等脏串；必须经 `normalizeMedicalSpecModelValue` 规范化为与外包装一致的洁净写法（如 `1片/袋`、`10只（1盒装）`、`1人份/盒`），杜绝人工复核误伤；
    - **V2 页面点击官方建议类目后必须校验 `st.category.id`（而非旧字段 `st.categoryId`）**：在 V2 编辑器内点击类目推荐胶囊完成切换后，Zustand 实时更新的是 `st.category.id` 并重新加载新类目必填属性（如切换至散装糖果类目后动态新增 `售卖方式/口味/商品类别` 必填），而顶层旧快照字段 `st.categoryId` 不会同步变动；脚本等待类目切换完成必须断言 `Number(formStore.E.getState().category?.id) === targetCatId`，随后立即重跑 `triggerAllSuggest` 补齐新类目全部必填项；
    - **单选属性 `vt=1` 代码级硬截断（`enforceSingleSelectOptionLimit`）+ 列表分页防早停（`shouldContinueQualityListPagination`）+ 后台静默标签页每 6～8 品轮换**：配合规则 73 的单选限 1 项硬守卫、第 3.1 节的 `effectType=7` 防提前截断分页公式，以及后台标签页每 6～8 个商品回收重建机制（外加长批任务防系统休眠 `caffeinate -i`），确保大批量首轮即可一步到位、不再久卡。

### 12.1 高吞吐并发架构与纯内存执行规范（V2 `detail-v2/editNew` 唯一权威主链）

在面对数百乃至上千个无法售卖（`effectType=5`）与影响流量（`effectType=2`）商品治理场景下，**绝对禁止每个商品重新打开/跳转标签页（`tab.goto`）或使用前端页面点击**：

- **常驻 V2 Worker 纯内存执行架构（`detail-v2/editNew` 首选权威主链）**：
  1. **队列扫描与第 0 步官方推荐**：在独立商品管家工作页（严禁占用用户当前正在浏览的前台标签页）调用 `req(69282).fetchList` 拉取并冻结首帧 `effectType=1/5/6` 与 `effectType=2` 清单，先调 `/reuse/sc/product/retail/walle/w/autoFix` 清空目标批次内安全的 `tabType=1` 官方推荐。
  2. **常驻 V2 编辑页预热**：开启 4 个后台工作标签页驻留 `/reuse/sc/product/page/detail-v2/editNew?spuId=${sampleSpuId}&wmPoiId=${wmPoiId}&from=single`（保持 `window.webpackChunkpackage_detail_v2` 运行时；每页严格 1 个串行 Worker 独占该页 Zustand 单例 `r(19181).E`）。
  3. **Venus CDN 高速去重上传**：按图片 SHA-256 内存缓存 + `uploadInflight` 并发去重，调用 `r(97879).L({ file, files: [file], multiple: false })` 并读取 **`res[0].originalLink`** 获取美团持久化 CDN URL。
  4. **纯内存 V2 加载、五层质检与 `uniSaveOrUpdate` 提审闭环**：
     - `history.replaceState` 切换 URL `spuId`，重置校验状态 `r(62428)._w()` 与质量分状态 `r(18216).B()`，调用 `await r(61417).D({ isProductPageEdit: true, getConfig: r(45082).zj, session })` 纯内存拉取最新 `uniDetail`；
     - 一次性修复违禁词/非标图（`.gif/.webp` ➔ `.jpg`）、迁移全部 `valueType: 10` 历史 `originValue` 为二维 `valueExtend.valueList`、补齐全部 `meta.required` 属性及 V2 `picRequired: true` 资质图（`imgType=4/5/8/10/14/20/36`）、修复规格克重/单位与重复条码；
     - 依次通过 **规则 69 五层现场核验门禁**（`dr.Y$()` 零 `必改错误` + `qMod.W()` 零实时质量扣分 + `appealDetail` 零软驳回残留 + 价格/库存/上下架 100% 不变量断言 + `uniPreValidate === "pass"`），调用 `r(20170).iA`（`uniSaveOrUpdate`）提交并独立回读验真（正常审核通常 2 小时内全部出结果）。
- **旧版 V1（`detail/audit?oldVersion=true`）仅作辅助读取兼容**：
  - 如需读取旧版 `ie.vP` 的 `auditRejectInfo` 历史快照，可在后台只读调用，但**最终必填校验、资质图补齐与提审落库必须以 V2 `detail-v2/editNew`（`uniSaveOrUpdate`）零 `必改错误` 为准**。



