# 淘宝闪购直连平台适配器入口

这里只指直接登录**淘宝闪购商家平台（`https://nr.ele.me`）**，不是翱象中的 `ELE` 渠道，也不是牵牛花里的渠道字段。

## 能力清单与实战入口

1. **核心实战指南与协议防坑**：[`references/platforms/taobao-flash-playbook-and-pitfalls.md`](taobao-flash-playbook-and-pitfalls.md)
2. **渠道类目属性仅填充（`channel_attributes_only`）**：`implemented` — 统一入口 `scripts/platforms/taobao_flash/governance_engine.py --mode attr-only`。通过 `controlTypeList: [231]` 走 `goodscontrol.batchupdatecontrolinfov2` 物理隔离直写，100% 不碰主图、图文详情、类目、价格、库存、条码或上下架状态；支持跨店类目模板缓存、双切片防漏分页、美妆 `246650324` 联动补全、误设散装自动纠偏为预包装、分品类 3C 证书匹配与 `attr5` 操作清单一键导出。
3. **下架风险 / 影响流量 / 信息违规一键治理（`unavailable_one_pass`）**：`implemented` — 覆盖 `problemType=4`（属性缺失）、`problemType=2/7`（主图不足，必须通过 `https://item.kunlun.alibaba-inc.com/pic/upload` 上传永久图窗链接）、`problemType=5`（图文详情缺失）、以及 `item.power.punish.list` Tab 2/3/4 违规分诊整改。
4. **商品信息编辑与错放类目调整（`product_editing`）**：`implemented` — 使用 `mtop.ele.newretail.channel.item.update`（`sceneType: "newHandFormPc"`），完整保留原有门店自定义分类、价格、库存、条码、SKU 列表，并自动补充目标新类目的新增必填属性与 `specialPictures`（如酒类 `type: 8` 背签图）。
5. **批量调价（`price_push`）与独立资质图专项（`qualification_images_only`）**：`planned`，保持零写入。

## 六大不可违背红线（快速自检）

1. **优先依附常规 Chrome（9222 -> 9223 -> 9224）**：注入页内 `window.lib.mtop.request` 与 `OUTER_AUTH_LOGIN`，并在写前强制校验 `window.getShopUserResponse` 的 `{sellerId, storeId}` 与目标店铺一致。
2. **双写物理隔离**：能用 `goodscontrol.batchupdatecontrolinfov2`（按 `231`/`222`/`223` 精确隔离）绝不轻易动用全量覆盖；只有错放类目、标题修改或 `依赖请求失败` / `背签图` 场景才自动切 `channel.item.update`。
3. **传图必走昆仑图窗**：严禁用 OSS 临时 signature 链接回填商品，必须通过页内 `FormData` 上传至 `https://item.kunlun.alibaba-inc.com/pic/upload`，且补图必须保留原首图 `isMaster: true`。
4. **先 Canary 后满速**：按商品形态分组抽取多样化 Canary 跑通并独立回读 `item.query` 零非目标字段改动后，方可开启 `8` 并发写与 `10` 并发快照读写。
5. **跨店类目模板复用**：传 `--schema-cache` 复用已拉取的淘宝闪购标准类目模板，避免每次新店全量重复调用 `category.queryProperty`。
6. **硬边界绝不绕过**：商标侵权风险、贵价酒保证金、营业执照经营范围限制与医疗器械/酒类特许备案缺失一律停写转人工，严禁改名/篡改类目规避平台规则。

平台接口骨架、字段约定与标准输出映射仍遵循统一 7 表与用户自定义工作簿合同（`scripts/platforms/taobao_flash/export_excel.py`）。
