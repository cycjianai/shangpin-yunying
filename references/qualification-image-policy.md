# 资质图统一策略

资质图限制的唯一机器事实源是
[`scripts/qualification_image_policy.json`](../scripts/qualification_image_policy.json)。禁止在生成器、任务构建器、
写回器或任务合同里另建一份类型、关键词、预算、批量、并发或槽位限制。说明文档只解释字段，不复制具体取值。

## 在哪里增删

- `scope`：平台与任务模式能力状态。
- `external_call_default_budgets`：合同创建时的外部调用默认预算；预算为 0 时必须由本次合同显式授权。
- `generation`：批量、并发、job 必填项、允许生图类型、明确欺诈内容扫描词/正则和 provider 任务去重规则（避免重复付费、跨渠道双向复用）。
- `asset_builders`：正式资产类型、审核命中词、排除词、槽位、pictureType、必查文字，以及配料营养/GTIN/3C/医疗器械门。
- `authentic_evidence`：同 SPU 候选图下载与 OCR 的大小、超时、并发和候选上限（可选证据路径，不是生图前置条件）。
- `candidate_selection`：专项图候选审计关键词和候选抓取并发。
- `post_generation_gates`：制品、上传回执、SHA256、目视和条码门。
- `writeback`：允许写回的生成类型、上传回执、旧值一致性、去重、实时槽位数量和缺失槽位合成规则。
- `channel_equivalence_mappings`：48 种特殊图槽位归并为 7 大物理实质类，定义美团（100）与饿了么（200）的双向等价映射、分证照类型提示词与跨渠道强制复用规则。

新增一个生成图型时，同时更新 `generation.allowed_picture_types`、
`writeback.allowed_generated_picture_types`，并按需要增加 `asset_builders` 与 `writeback.synthetic_missing_slots`。
删除图型时执行相反操作。两个允许类型集合必须完全一致；构建器类型必须是其子集，否则策略加载即失败。

生成允许类型集合包含 `[3, 4, 5, 6, 7, 8, 10, 13, 14, 15]`，支持 3C认证证书 (4) 与医疗器械注册证/备案凭证 (10) 等全部证照类的正规模板图生成；其中 **`picture_type: 14`（尺码表）在 `generation.local_parametric_preferred` 中锁死为优先零成本本地参数化生成**（`scripts/local_size_chart_engine.py` + `scripts/platforms/qnh/apply_local_size_charts.mjs`，详见 [`local-size-chart-generation-v1.md`](local-size-chart-generation-v1.md)），禁止默认消耗付费外部生图额度；其余证照图允许通过上游生图 API 生成，接口、key 与分类型提示词见 [`upstream-image-generation.md`](upstream-image-generation.md)。
仅 `generation.prohibited_legal_content` 命中的明确欺诈内容（伪造证书、假冒公章、虚假报告等）会被拦下；正常证照模板生图一律放行。
同一生成 job 按 `(tenant_scope, spu_id, physical_category)` 业务键去重以避免重复付费；生成图按精确 `pictureType` 跨渠道双向强制复用挂载。

## 修改后的发布门

每次策略变更都必须升级 Skill 版本并新增或更新回归样例，然后运行：

```bash
python3 quick_validate.py
npm test
git diff --check
```

新策略是合同指纹的一部分。运行中的合同遇到策略文件变化会返回 `skill_fingerprint_mismatch`；必须新建 run-dir，
不能把新旧策略混在同一次平台写入中。
