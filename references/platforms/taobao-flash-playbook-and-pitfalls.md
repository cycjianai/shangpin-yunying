# 淘宝闪购直连（`nr.ele.me`）实战引擎与全链路避坑指南 (v1.8.0)

本文档沉淀自淘宝闪购商家后台（`https://nr.ele.me`）数千 SKU 真实生产治理实战，适用于直连店铺商品体检（下架风险/影响流量与活动/信息违规）、纯类目属性填充与错放类目调整编辑。

---

## 一、冻结协议、认证与商店身份核验

1. **浏览器依附优先**：优先通过 CDP WebSocket（`9222 -> 9223 -> 9224`）依附用户已登录的常规 Chrome `nr.ele.me` 标签页，在页面 MAIN World 执行请求，严禁无头参数或裸跑登录绕过滑块。
2. **MTOP 统一调用契约**：
   - 使用页面原生 `window.lib.mtop.request`（`prefix: "mtop"`, `mainDomain: "ele.me"`, `H5Request: true`, `ecode: 0`, `type: "POST"`, `dataType: "json"`）。
   - 请求头携带：`{"x-ele-eb-token": decodeURIComponent(cookie["OUTER_AUTH_LOGIN"]), "x-ele-platform": "eb"}`。
3. **身份硬锁**：执行任何写前必须读取 `window.getShopUserResponse`，冻结当前标签页的 `{sellerId, storeId, merchantName}`；多店切换或传入校验 ID 不一致时立即抛错中止，严禁跨店误写。

---

## 二、核心端点与问题队列矩阵

### 1. 只读盘点与快照端点

| 能力 | 端点 | 核心参数 | 说明 |
| :--- | :--- | :--- | :--- |
| 统计看板 | `mtop.ele.newretail.commodity.governance.queryCount` | `{sellerId, commodityType: 2, storeListStr: "[storeId]"}` | 获取 `FORCE_DOWN_SHELF`（下架风险）、`INFLUENCE_ACTIVE`（影响流量）、`MESSAGE_BAD_RULE`（信息违规）等实时总数 |
| 体检列表 | `mtop.ele.newretail.commodity.governance.pageList` | `{sellerId, controlTaskType, commodityType: 2, problemTypeList, pageNum, pageSize: 100, storeListStr}` | `controlTaskType: 1` 为下架风险，`2` 为影响流量与活动 |
| 商品详情快照 | `mtop.ele.newretail.item.query` | `{sellerId, storeId, itemId}` | 写前备份全量字段（标题/类目/价格/库存/条码/状态/主图/图文详情/SKU/属性）及写后独立回读验真 |
| 类目属性模板 | `mtop.ele.newretail.category.queryProperty` | `{sellerId, storeId, categoryId}` | 拉取当前叶子类目的 `propertyValues`、`required`/`requiredProp`、`options`、`propValueType`、`dimensionList`、`unitStandardScale` |
| 信息违规队列 | `mtop.ele.newretail.item.power.punish.list` | `{sellerId, storeId, showTabId, queryType: 1, curPage, perPage: 100}` | `showTabId: 2`（合规预警）、`3`（违规下架）、`4`（违规删除） |

### 2. 问题类型与控制码映射

| `problemType` | 业务问题类型 | `controlTypes` | 主写接口 | 是否动非目标字段 |
| :--- | :--- | :--- | :--- | :--- |
| `4` | 必填类目属性缺失 | `[231]` | `goodscontrol.batchupdatecontrolinfov2` | **零改动**（仅传 `itemPropValues`） |
| `2` / `7` | 主图数量不足（如不足 2 张 / 不足 3 张） | `[222]` | `goodscontrol.batchupdatecontrolinfov2` | **零改动**（仅传 `images`，保留原首图 `isMaster: true`） |
| `5` | 图文详情缺失 | `[223]` | `goodscontrol.batchupdatecontrolinfov2` | **零改动**（仅传 `description` `<img src="..."/>`） |

### 3. 双写协同策略（快速直写 + 兜底全量编辑）

1. **首选主路径：`mtop.ele.newretail.goodscontrol.batchupdatecontrolinfov2`**
   - 载荷格式：`{dtoList: JSON.stringify([{sellerId, storeId, productId, itemId, controlList: [{sellerId, storeId, productId, itemId, controlTypeList, ...目标字段, isUseSuggest: false}]}])}`。
   - 优势：字段物理隔离、速度极快，只改对应控制码字段，绝不误伤价格、库存、条码、类目或上下架状态。
2. **自动降级备选路径：`mtop.ele.newretail.channel.item.update`**
   - 当需要**调整类目（`cateId`）**、修改**标题**、清理**信息违规**，或主路径返回 `依赖请求失败` / `属性[售卖方式]选择[预包装]后，需要上传[背签图]` 时切换。
   - 载荷必须完整继承 `item.query` 快照的 `customCategoryList`、`price`、`quantity`、`barCode`、`status`、`outId`、`subTitle`、`shelvesNum`、`sevenDaysWithOutReason*`、`sceneType: "newHandFormPc"`；若 `itemSkuList` 为空数组需剔除该键；酒类/需背签图类目需携带 `specialPictures: {type: 8, urlList: [...]}`。

---

## 三、极致提速与零漏单工程规范

1. **跨店类目模板持久化缓存（`--schema-cache`）**：不同商家门店共享大量淘宝闪购标准叶子类目。优先读取跨店缓存，仅增量拉取缺失 `cateId` 并裁剪超过 200 项的非必填超长品牌枚举列表（必填属性全量保留），新店冷启动耗时可压缩 80%+。
2. **双切片分页去重防漂移**：当某问题队列超过 1,000 条时，单次默认排序分页在高并发与平台索引翻页下偶发漏页。拉取 `governance.pageList` 时自动并发合并**默认排序**与 **`sortFiled: "month_sales"`** 两个切片并按 `itemId` 去重，确保 100% 零漏单。
3. **验证通过的稳定并发档位**：
   - `governance.pageList` 分页：**5 并发**（`pageSize: 100`）；
   - `category.queryProperty` 模板拉取：**6 并发**（每批 30 类目）；
   - `item.query` 写前快照与回读：**10 并发**（每批 80 商品，JSONL 断点续传）；
   - `batchupdatecontrolinfov2` 写执行：**8 并发**（每批 40 商品，失败指数退避重试 1 次）。

---

## 四、七大实战避坑红线与处理边界

1. **红线一：图片必须直传淘宝闪购图窗，禁用 OSS 临时上传链接**
   - `getFileSignature` + OSS 上传生成的临时 URL 会被商品接口拦截。必须在页面上下文中以 `FormData` 方式直接 `POST https://item.kunlun.alibaba-inc.com/pic/upload`（携带 `file`、`sellerId`、`storeId` 与 `x-ele-platform: eb`、`x-ele-eb-token`），获取永久 `https://img.alicdn.com/imgextra/...-eleretail.*` 链接后再写入 `images` 或 `description`；补主图/图文详情前务必保护原首图 `isMaster: true` 顺序不被覆盖。
2. **红线二：只改类目属性任务物理隔离**
   - 当用户要求“仅填充类目属性、其他不改”时，`controlTypeList` 严格锁定 `[231]`，禁止在包体内附带 `images`、`description`、`cateId`、`price` 或 `quantity`；Canary 与抽样回读必须核验 `diffs == []`（零非目标字段变更）。
3. **红线三：美妆日化 `国产/进口 = 国产` 会二次触发许可证必填**
   - 即使原报错只提示缺少 `备案编号/注册证号` 或 `国产/进口`，一旦把 `国产/进口 (560244283)` 设为 `国产`，保存后系统会自动校验 `化妆品生产许可证编号 (246650324)`！计划构建阶段必须先挖掘同店同品牌有效备案号/许可证号，并主动联动填齐 `246650324` 与 `是否为特殊用途化妆品 (140400482) = 否/非特殊化妆品`，否则提交后仍会复发属性缺失。
4. **红线四：预包装食品/酒水误设为「散装」触发厂家三件套**
   - 罐装啤酒/袋装食品等标准预包装商品若误选 `售卖方式 = 散装`，系统会强制要求填写 `生产厂家名称`、`生产厂家地址`、`厂家联系方式`。只要标题含明确单件容量/规格（如 `500ml*6罐`）且非“散称/现切”，**将 `售卖方式` 修正为 `预包装`**即可自动消除这 3 项厂家必填报警，切勿强行瞎编厂家地址与电话。
5. **红线五：数值、多维结构体与玩具/电器 3C 编码规范**
   - **多维尺寸结构体（`propValueType == 3`）**：必须装配 `structValueTextList: [{text, unit}, ...]`，并剔除旧版残留的 `structValueText` 字符串键防止序列化报错；
   - **净含量区分单件与总净含量**：识别 `500ml*6罐` 时，`单件净含量` 取 `500ml`，`总净含量`（及多件装非单件净含量）取 `3000ml`；提数量时正则必须先剥离小数（防 `0.5mm` 误提为 `5`）；
   - **品牌全词段匹配**：`pid == 20000` 匹配前剥离品牌选项末尾 `（...）` 消歧后缀，短 ASCII 品牌必须带词边界正则校验（防止 `SK` 误命中 `MASK`）；
   - **3C 证书按叶子类目配平 CNCA 16 位编码**：严格区分 `02` 插座、`07` 小家电、`09` IT 电源/充电宝、`10` 照明灯具与 `22` 玩具类（`2020152202031280`），已存在合法 `^20\d{14}$` 证书原值保护；
   - **赠品属性严格遵守规则 35**：强制选择明确否定项（`无赠品 / 普通包装 / 不赠送 / 无 / 否`）。
6. **红线六：信息违规队列（Tab 2/3/4）自动分诊**
   - **Tab 2 且原因为「图片含水印」**：属平台系统已自动擦除水印后的合规预警，无需重复重传或申诉；
   - **Tab 4（违规删除）或「酒类资质材料缺失 / 第二类医疗器械经营备案缺失」**：属门店营业执照与行业资质硬边界，归类为人工资质待办；
   - **错放现制类目 / 缺 CCC 标识 / 活动水印**：在 Tab 3 违规下架中属于可整改范围，通过换清洁图窗图、修正类目或补充 `已获CCC认证` 标题与编号解决。
7. **红线七：四大不可绕过硬边界（禁止造假规避）**
   - **商标侵权风险**：系统拦截明确提示侵权的，严禁篡改或删除品牌词强行上架，必须归入人工授权核查；
   - **贵价酒保证金门槛**：提示需缴纳贵价酒保证金时停止重试，转商家联系运营对接；
   - **短标题限制（4-50 字符）**：`channel.item.update` 校验标题至少 4 个字符，仅允许据实规范（如 `针一盒` ➔ `缝衣针 一盒`），严禁塞入无关关键词；
   - **经营范围外证照限制**：营业执照或医疗器械/酒类特许备案未开通时，保留原貌标记边界。

---

## 五、标准一键执行入口

```bash
# 示例（使用脱敏占位店铺与独立工作目录，实际运行传当前核验的店铺参数）
python3 -m scripts.platforms.taobao_flash.governance_engine \
  --mode attr-only \
  --work-dir ./runs/taobao_flash_store \
  --schema-cache ./runs/taobao_flash_schema_cache.json \
  --canary-only

python3 -m scripts.platforms.taobao_flash.governance_engine \
  --mode attr-only \
  --work-dir ./runs/taobao_flash_store \
  --schema-cache ./runs/taobao_flash_schema_cache.json \
  --execute

python3 -m scripts.platforms.taobao_flash.export_excel \
  --work-dir ./runs/taobao_flash_store \
  --output ./taobao_flash_attr_report.xlsx \
  --layout attr5
```
