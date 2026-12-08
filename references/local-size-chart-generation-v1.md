# 尺码表（pictureType=14）零成本本地精准识别、生成与回传合同 v1

> [!IMPORTANT]
> **【最高优先级成本与质量铁律】**
> 凡涉及「尺码表 / 缺少尺码表 / 商品图片质量差（缺少尺码表）/ `pictureType=14` / `imgType=14`」任务：
> 1. **禁止默认调用付费上游 AI 生图 API**：尺码表属于结构化白底参数表格，**必须优先使用本仓库零成本本地参数化渲染引擎** [`scripts/local_size_chart_engine.py`](../scripts/local_size_chart_engine.py)（0 外部 API 费用、0 中文乱码、0 AI 水印、千级商品数秒生成）。
> 2. **必须执行“精准识别 ➔ 匹配生成 ➔ 确权回传 ➔ 独立回读”四段闭环**，严禁盲目跳过已有伪尺码表，也严禁在写入时误伤门店自定义名称、主图、价格或上下架状态。

---

## 一、第一步：精准图片识别与待修复判定（防漏检、防误留伪图）

在为商品决定是否生成尺码表前，必须同时检查**平台审核信号**、**槽位 14 现状（含门店自定义隐藏槽位）**与**已有图片 OCR 内容**：

1. **必须触发本地生成/替换的 4 类情况**：
   - **槽位缺失或为空**：`mtSpecialPictureList` 为 `null` 或不含 `pictureType: 14` 槽位（实战中约 94% 报 `100463 缺少尺码表` 的商品属于此情况），或槽位 `pictureUrl` 为空；
   - **门店隐藏自定义空槽/旧图**：即便门店 `customizedPicFlag === false`，`store/detail.mtSpecialPictureList[pictureType=14]` 仍可能出现 `customized: true` 且 `pictureUrl` 为空或指向旧无效图，仅改总部主档无法覆盖；
   - **已有图为无效伪尺码表（OCR/视觉识假门禁）**：运行 `python3 scripts/local_size_chart_engine.py inspect --url "<已有图URL>"`（自动调用 macOS Vision 或 Tesseract 本地 OCR）：
     - 合法尺码表必须同时包含：**尺码词**（`尺码`/`均码`/`S/M/L/XL`/数字腰围/鞋码/罩杯/身高）+ **身体/服饰维度词**（`胸围`/`衣长`/`腰围`/`臀围`/`裤长`/`裙长`/`鞋码`/`脚长`/`掌宽`/`头围`/`下胸围`等）+ **单位或区间数值**（`cm`/`斤`/`码`/`80-100`等），且分辨率 ≥ `400×400` 非空白图；
     - 命中以下任意伪图/违规特征，**强制判定无效并替换**：`AI生成`/`AIGC` 等水印、`如何挑选`/`挑选攻略`/`如何选D数`/`D数对照`/`成分配比` 等非尺码科普图、通用售后/正品占位图、他牌水印或与当前商品无关的表格；
   - **平台已明确审核驳回**：当前审核原文仍报 `缺少尺码表` / `【尺码表】缺失` / `商品图片质量差（缺少尺码表）`（包括 `10020204` 质量审核宽限期驳回与 `100463` 影响流量）。

2. **牵牛花全店精准扫描命令（跨门店通用）**：
   ```bash
   node scripts/platforms/qnh/apply_local_size_charts.mjs scan \
     --cdp-url http://127.0.0.1:9222 \
     --store-id "$STORE_ID" \
     --output "$RUN_DIR/missing-size-chart-scan.json"
   ```
   - 自动按 `pageSize: 50`（每批 5 页防 CDP WebSocket 帧超限）扫描全店，再逐条拉取 `store/query-spu-abnormal-detail`，拆分**宽限期紧急下架风险（`10020204`）**与**影响流量（`100463`）**。

---

## 二、第二步：按品类与真实 SKU 精准本地生成（0 API 费用）

运行本地参数化渲染引擎：

```bash
python3 scripts/local_size_chart_engine.py generate \
  --input "$RUN_DIR/missing-size-chart-scan.json" \
  --output-dir "$RUN_DIR/local-size-charts" \
  --manifest-out "$RUN_DIR/local-size-charts-manifest.json" \
  --naming-style qnh \
  --workers 4
```
（美团直连后台使用 `--naming-style meituan`，自动按 `<spuId>_14_尺码表_01.jpg` 命名，直接对接 [`meituan-qualification-import.md`](meituan-qualification-import.md)。）

### 本地生成五项硬标准（代码级自动强制）
1. **对标美团官方通过样例**：`1080×1080` 纯白底 RGB JPEG（`quality=93, subsampling=0`），深灰外边框、表头浅灰底色、斑马纹行、自适应居中排版与“平铺手工测量 1-3cm 误差”标准注脚。
2. **17 大服饰鞋靴配饰品类精准匹配**：自动区分男女装，覆盖上装、连衣裙/半身裙、睡衣/套装、裤装/牛仔裤（含 `25–38` 数字腰围码）、泳衣/泳裤、文胸/运动内衣（含 `32/70AB`–`42/95CD` 罩杯）、内裤/塑身衣、连裤袜/打底袜、袜子、鞋靴/拖鞋（`35–46` 码）、童装（`80–160` 身高码）、帽子/防晒面罩、手套/袖套、束腰/腰封、护膝、乳贴/胸垫、隐形肩带。
3. **真实 SKU 规格与体重精准提取**：优先解析在售 SKU 规格中的实际码段（`XXS–5XL`、`25–38`、罩杯、鞋码）、括号标注建议体重区间（如 `M(95-110斤)`）与在售颜色。
4. **强制 ≥ 2 行数据防审核判空**：即使是单规格 `均码` 商品，也会按真实版型拆为 2 档适用参考行（如 `均码(常规体型)` / `均码(高弹包容)`），避免单行表被机审判定为信息不足。
5. **奥丁（Odin）图文 OCR 敏感词硬防线**：
   - **严禁将原始商品标题直接写入副标题**（原始标题常含截断敏感词或极限词）；
   - 副标题一律使用干净中性类目标签（如 `女士内裤 · 单位：cm / 斤`、`女士泳衣 · 单位：cm / 斤`）；
   - 渲染前自动对全图文字执行敏感词扫描，拦截 `纯欲/性感/诱惑/情趣/爆款/神器/显大/顶级/第一/最强/医疗疗效/AI生成` 等词，违者直接 `raise ValueError` 熔断落盘。

---

## 三、第三步：双层安全上传、回传与 11 项独立回读验真

### 路径 A：牵牛花中台（`qnh`）推荐标准执行流

1. **先跑首单金丝雀（Canary）验证**：
   ```bash
   node scripts/platforms/qnh/apply_local_size_charts.mjs apply \
     --cdp-url http://127.0.0.1:9222 \
     --store-id "$STORE_ID" \
     --manifest "$RUN_DIR/local-size-charts-manifest.json" \
     --run-dir "$RUN_DIR" \
     --canary-only
   ```
2. **Canary 11 项不变量全绿后，拉满 4 Tabs × 3 Workers（12 并发）全量执行**：
   ```bash
   node scripts/platforms/qnh/apply_local_size_charts.mjs apply \
     --cdp-url http://127.0.0.1:9222 \
     --store-id "$STORE_ID" \
     --manifest "$RUN_DIR/local-size-charts-manifest.json" \
     --run-dir "$RUN_DIR" \
     --tabs 4 --workers-per-tab 3
   ```

#### 牵牛花写回六大防坑机制（已锁死在执行器代码层）
- **SHA-256 幂等上传**：调用 `/api/v1/image/uploadImageFullType` 后落盘 `uploads/image-upload-<sha256>.json`，断点续跑不重复上传；
- **缺失槽位 14 自动合成 + 主档双路径写入**：自动补齐缺失的 `pictureType: 14` 槽位，同步写入 `tenantSpu.mtSpecialPictureList` 与 `spuChannelInfoList[channelId=100].specialPictureList`；
- **主档级联隔离红线**：`tenant/update/v2` 的 `coverageRequest.fieldCoverageInfoList` **仅允许传 `{ field: 'mt_channel_category_property', coverToStore: 1 }`**，严禁传 `spu_name` 或 `picture`；
- **隐藏门店自定义槽位自动穿透**：写完主档立即查 `store/detail`，若发现 `storeSlot14.customized === true` 且未生效新图，自动调用全字段 `POST /qnh-gw3/api/product/store/update`（完整保留门店自定义名称、主图、价格、上下架与前台分类，**严禁传 `configSnapshot` 防 `40010001` 报错**）精准穿透修复；
- **11 项零破坏独立回读断言**：对比写前写后主档名称/主图数/详情图数/SKU 集合 + 门店名称/自定义名开关/自定义图开关/上下架状态/门店主图序列/详情图数/门店 SKU 价格与上下架状态，同时确认主档与门店生效槽位 14 均包含新图 URL；
- **分批推渠道 + 熔断清理**：每 20 条调用 `generalMultiSelectPush` 推送至美团渠道；连续 6 次 `401/403` 自动熔断；`finally` 必然关闭脚本创建的辅助标签页。

### 路径 B：美团直连后台（`meituan`）

1. 生成时加 `--naming-style meituan`，直接输出 `<spuId>_14_尺码表_01.jpg`；
2. 对接 [`scripts/platforms/meituan/qualification_images/import_batch.mjs`](../scripts/platforms/meituan/qualification_images/import_batch.mjs)（内部原生调用 `req(36515).jt` 上传并写入 `cpvGuidePicMap["14"]` + `cpvGuidePicList` JSON 序列化字符串），先 `--canary-only` 独立回读通过后再全量执行。

---

## 四、第四步：审核消退节奏与复扫预期（严禁误重传）

- **质量审核宽限期驳回（如 `10020204`）**：提交推送后通常在 **数分钟内** 即可通过初审并清零；
- **影响流量 / 商品图片质量差（如 `100463` / 美团 `effectType: 2`）**：属于平台异步批量重算队列，通常在 **30 分钟至数小时** 内分批消退；
- **严禁误重传**：只要 11 项独立回读确认主档与门店生效槽位 14 已落库且已成功 `generalMultiSelectPush`，等待异步重算期间**只读观察、严禁重复保存或重复上传**。
