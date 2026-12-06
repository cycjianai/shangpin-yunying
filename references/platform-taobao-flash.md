# 淘宝闪购直连模块（`nr.ele.me`）

- `platform_adapter=taobao_flash`
- 属性信息（`channel_attributes_only`）：`implemented`
- 商品体检一键治理（`unavailable_one_pass`）：`implemented`
- 商品编辑与类目调整（`product_editing`）：`implemented`
- 资质图专项（`qualification_images_only`）：`planned`
- 批量调价（`price_push`）：`planned`

这里的“淘宝闪购”指直接登录淘宝闪购商家平台（`nr.ele.me`），不是牵牛花或翱象中的渠道字段。独立入口、MTOP 端点契约、写前快照与多形态 Canary 回读、以及避坑指南统一维护在 [`references/platforms/taobao-flash.md`](platforms/taobao-flash.md) 与 [`references/platforms/taobao-flash-playbook-and-pitfalls.md`](platforms/taobao-flash-playbook-and-pitfalls.md)，可执行代码位于 `scripts/platforms/taobao_flash/`。
