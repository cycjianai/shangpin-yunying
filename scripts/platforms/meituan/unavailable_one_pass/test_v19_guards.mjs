#!/usr/bin/env node
import assert from 'node:assert/strict';
import {
  applySkuSpecWriteback,
  assertV2PatchFieldsValid,
  buildShelfLifeOption,
  buildV2StructuredVt10Option,
  classify3CMandatory,
  classifyBarcodeMismatchRoute,
  enforceSingleSelectOptionLimit,
  extractBrandCandidates,
  filterSafeAutoFixCandidates,
  filterToInitialCohort,
  findNonStandardImageUrls,
  isLegacyV2OriginValueUnmigrated,
  isSafeV2CategoryAttrSuggest,
  isStrictGiftAttr,
  isTempAuditTabUrl,
  isUsbHandheldFanExemptFrom3c,
  isValidCommercialEan13,
  matchStrictBrandSuggestion,
  normalizeMedicalSpecModelValue,
  normalizeNumericOnlyFreeTextValue,
  parseAttrValueSugList,
  parseWalleProblemsIncludingEmpty,
  parseXRayAuditRejectInfo,
  pruneConflictingMediaIndices,
  purgeAcceptedRecsFromCatMap,
  replaceTranscodedImageUrls,
  resolveAuditImageSlot,
  resolveChineseBeerStandardSpecs,
  resolveFullAuditImageSlot,
  resolveMainImageFrameStrategy,
  resolveMedicalDeviceOverrides,
  resolvePromptedCpvForceOverwriteTypes,
  sanitizeOcrUnitAndRandomTokens,
  selectConcreteAttributeOption,
  selectSanitaryPadMaterials,
  selectSanitarySurfaceOption,
  shouldContinueQualityListPagination,
  shouldRepairInReviewItem,
  shouldUseCustomTextOverride,
  stripResidualOtherFromMultiMaterialOptions,
  syncLivePriceStockAndCompareInvariants,
  VERIFIED_MFR_CREDIT_MAP,
} from './v19_guards.mjs';

// 1. Strict Rule 35 gift-attribute scoping (must NEVER misfire on non-gift attrs)
assert.equal(isStrictGiftAttr('提供礼赠包装'), true);
assert.equal(isStrictGiftAttr('是否赠吸管'), true);
assert.equal(isStrictGiftAttr('是否赠开瓶器'), true);
assert.equal(isStrictGiftAttr('是否赠杯子'), true);
assert.equal(isStrictGiftAttr('赠品'), true);
assert.equal(isStrictGiftAttr('是否礼盒装'), true);
for (const nonGift of ['商品类别', '款式', '适用餐具材质', '3C强制认证', '原装', '生产企业名称', '送达包装', '口味', '材质', '品牌']) {
  assert.equal(isStrictGiftAttr(nonGift), false, `false positive on non-gift attr: ${nonGift}`);
}

// 2. Brand candidates (no-space prefixes) & categoryAttrValueVos parsing
const c1 = extractBrandCandidates('香其酱东北特产大酱150g/袋');
assert.ok(c1.includes('香其') || c1.includes('香其酱'));
const c2 = extractBrandCandidates('MINISO珍珠纹洗脸巾100抽');
assert.equal(c2[0], 'MINISO');
const sug = parseAttrValueSugList({ totalCount: 0, categoryAttrValueVos: [{ valueId: 1001664, value: '乐而雅（Laurier）' }] });
assert.equal(sug.length, 1);
assert.equal(sug[0].valueId, 1001664);

// 3. Concrete attribute matcher banning "其他" on sanitary pads & tableware
const padOpts = [
  { id: 1, name: '其他' },
  { id: 2, name: '无纺布' },
  { id: 3, name: '棉柔' },
  { id: 4, name: '纯棉' },
];
assert.equal(selectConcreteAttributeOption('材质', '花王乐而雅零触感特薄卫生巾 7片', padOpts).name, '棉柔');
assert.equal(selectConcreteAttributeOption('材质', '高洁丝海岛纯棉夜用卫生巾 7片', padOpts).name, '纯棉');
assert.equal(selectConcreteAttributeOption('适用餐具材质', '立白洗洁精', [{ id: 1, name: '陶瓷' }, { id: 2, name: '通用' }]).name, '通用');
assert.equal(selectConcreteAttributeOption('3C强制认证', '公牛插座', [{ id: 1, name: '否' }, { id: 2, name: '是' }]).name, '是');

// 4. Composite valueType=9 shelf-life JSON serialization
const sl = buildShelfLifeOption({ id: 12001, name: '保质期' }, '青岛啤酒 500ml/罐');
assert.equal(sl.name, sl.value);
assert.deepEqual(JSON.parse(sl.name), { unitCode: 100, unitName: '天', value: '360' });

// 5. Walle empty-prompt problem parsing
const probs = parseWalleProblemsIncludingEmpty({
  walleProblemItemDetail: {
    problemItemDetails: [
      { code: 3, name: '商品类目错误', qualityScorePromptList: [] },
      { code: 13, name: '规格名称为空', qualityScorePromptList: [] },
      { code: 12, name: '必填属性不准确', qualityScorePromptList: [{ problemMsg: '材质填写错误' }] },
    ],
  },
});
assert.equal(probs.length, 3);
assert.equal(probs[0].source, 'walle_empty_prompt');
assert.equal(probs[0].code, 3);
assert.equal(probs[1].code, 13);
assert.equal(probs[2].message, '材质填写错误');

// 6. Frozen initial cohort scope guard
const cohortRes = filterToInitialCohort([{ spu_id: '101' }, { spu_id: '102' }, { spu_id: '999' }], ['101', '102']);
assert.deepEqual(cohortRes.kept.map(x => x.spu_id), ['101', '102']);
assert.deepEqual(cohortRes.excludedNewlyEntered, ['999']);

// 7. v1.9.1 Sanitary pad multi-select material composition (20/20 live-verified)
const fullPadOpts = ['无纺布', '绒毛浆', '纯棉', '棉柔', 'PE膜', '高分子吸收树脂', '其他'].map((name, i) => ({ id: i + 1, name }));
assert.deepEqual(
  selectSanitaryPadMaterials('【苏菲】极薄29cm棉柔夜用卫生巾7片/包', fullPadOpts).map(o => o.name).sort(),
  ['PE膜', '无纺布', '棉柔', '绒毛浆', '高分子吸收树脂'].sort(),
);
assert.deepEqual(
  selectSanitaryPadMaterials('高洁丝 海岛奢宠240mm纯棉极薄日用卫生巾 9片/袋', fullPadOpts).map(o => o.name).sort(),
  ['PE膜', '无纺布', '纯棉', '绒毛浆', '高分子吸收树脂'].sort(),
);

// 8. v1.9.1 Single-SKU categoryAttrList (`parentName: "售卖规格"`) synchronized writeback
const singleSku = {
  id: '551',
  spec: '103g*1袋',
  specName: '103g*1袋',
  __descates_key__: '1200004519_$$_103g*1袋',
  categoryAttrList: [
    { id: 'customized_attr_value_103g*1袋', valueId: 'customized_attr_value_103g*1袋', parentName: '售卖规格', name: '103g*1袋', label: '103g*1袋', value: '103g*1袋' },
  ],
};
const sellMap = { 1200004519: [{ id: 'customized_attr_value_103g*1袋', valueId: 'customized_attr_value_103g*1袋', name: '103g*1袋', label: '103g*1袋', value: '103g*1袋' }] };
applySkuSpecWriteback(singleSku, '99g*1袋', sellMap);
assert.equal(singleSku.spec, '99g*1袋');
assert.equal(singleSku.categoryAttrList[0].value, '99g*1袋');
assert.equal(singleSku.categoryAttrList[0].id, 'customized_attr_value_99g*1袋');
assert.equal(sellMap[1200004519][0].value, '99g*1袋');

// 9. v1.9.1 Strict URL-scoped temp audit tab detector
assert.equal(isTempAuditTabUrl('https://shangoue.meituan.com/reuse/sc/product/page/detail/audit?spuId=1&oldVersion=true'), true);
assert.equal(isTempAuditTabUrl('https://shangoue.meituan.com/#/reuse/sc/product/views/product/manager/home'), false);
assert.equal(isTempAuditTabUrl('https://work.1688.com/'), false);

// 10. v1.9.2 Live-state ET2 ∩ ET7 audit-overlap gate
assert.equal(shouldRepairInReviewItem('商品图片质量差:缺少尺码表', { cpvMap: {} }), true);
assert.equal(shouldRepairInReviewItem('商品图片质量差:缺少尺码表', { cpvMap: { '14': { urlList: ['http://x/1.jpg'] } } }), false);
assert.equal(shouldRepairInReviewItem('商品图片质量差:缺少生产许可证', { cpvMap: {} }), true);
assert.equal(shouldRepairInReviewItem('商品图片质量差:缺少生产许可证', { liveCpvTypes: { '36': 1 } }), false);

// 11. v1.9.2 Precise 3C强制认证 boolean classifier
assert.equal(classify3CMandatory('电动车头盔（白雪糕妹）国家3C认证'), '是');
assert.equal(classify3CMandatory('儿童惯性警车玩具仿真警察车模型'), '是');
assert.equal(classify3CMandatory('秋冬季保暖二合一口罩骑行护耳面罩'), '否');
assert.equal(classify3CMandatory('电动车手把防晒手套挡风被'), '否');
assert.equal(classify3CMandatory('螺丝刀 6寸 十字维修工具'), '否');

// 12. v1.9.2 NMPA medical device brand registry & lowercase 'i 类' / garbage scrubbing
const medAttrs = [
  { name: '医疗器械分类', options: [{ name: '非医疗器械' }, { name: 'II 类' }, { name: 'I 类' }], selected: [{ name: '非医疗器械' }] },
  { name: '产品名称', options: [], selected: [] },
  { name: '规格（型号）', options: [], selected: [] },
  { name: '注册证编号/备案凭证编号', options: [], selected: [{ name: '1' }] },
  { name: '医疗器械生产许可证/备案编号', options: [], selected: [] },
  { name: '生产企业名称', options: [], selected: [{ name: '以实物为准' }] },
  { name: '有效期', options: [], selected: [{ name: '5' }] },
];
const jiss = resolveMedicalDeviceOverrides('杰士邦猫舌颗粒多6只装避孕套/盒', '杰士邦', '', medAttrs);
assert.equal(jiss['医疗器械分类'], 'II 类');
assert.equal(jiss['注册证编号/备案凭证编号'], '国械注进20162184352');
assert.equal(jiss['医疗器械生产许可证/备案编号'], '国械注进20162184352');
assert.equal(jiss['生产企业名称'], '素瑞特斯有限公司');
assert.equal(jiss['有效期'], '5年');

const lowerClsAttrs = [
  { name: '医疗器械分类', options: [{ name: 'i 类' }, { name: 'ii 类' }], selected: [] },
  { name: '产品名称', options: [], selected: [] },
  { name: '注册证编号/备案凭证编号', options: [], selected: [{ name: '以实物为准' }] },
];
const chair = resolveMedicalDeviceOverrides('折叠靠背坐便椅马桶凳/个', '其他品牌', '1个', lowerClsAttrs);
assert.equal(chair['医疗器械分类'], 'i 类');
assert.equal(chair['产品名称'], '折叠助行坐便椅');

// 13. v1.9.2 Free-text valueType=3 override guard & multi-SKU EAN-13 validator
assert.equal(shouldUseCustomTextOverride({ valueType: 3, options: [{ name: '1', isCustomized: true }] }), true);
assert.equal(shouldUseCustomTextOverride({ valueType: 1, options: [{ name: 'I 类', isCustomized: false }] }), false);
assert.equal(isValidCommercialEan13('2080371065325'), false); // in-store 20x prefix rejected
assert.equal(isValidCommercialEan13('6901234567892'), true);
assert.equal(isValidCommercialEan13('6901234567890'), false); // bad check digit

// 14. v1.9.2 Strict brand suggestion guard (never match "海边" -> "海边猴" or "黑色" -> "黑色诱惑")
assert.equal(matchStrictBrandSuggestion([{ value: '海边猴' }], '海边', '海边度假超仙气质长款吊带连衣裙'), null);
assert.equal(matchStrictBrandSuggestion([{ value: '黑色诱惑' }], '黑色', '黑色冰丝防晒袖套夏季薄款/双'), null);
assert.equal(matchStrictBrandSuggestion([{ value: '苏菲（SOFY）' }], '苏菲', '苏菲 超熟睡420mm夜用卫生巾')?.value, '苏菲（SOFY）');
assert.equal(matchStrictBrandSuggestion([{ value: '无品牌' }], '无品牌', '海边度假连衣裙')?.value, '无品牌');

// 15. v1.9.3 Descriptive non-brand stop-list & sequential audit image slot mapper
assert.equal(matchStrictBrandSuggestion([{ value: '天鹅绒' }], '天鹅绒', '天鹅绒黑色小腿包芯丝袜/双'), null);
assert.equal(matchStrictBrandSuggestion([{ value: '网红' }], '网红', '网红毛线帽女秋冬加绒帽子'), null);
assert.equal(matchStrictBrandSuggestion([{ value: '亚克力' }], '亚克力', '亚克力透明卤菜凉菜盘'), null);
assert.deepEqual(resolveAuditImageSlot(4, 2, 1, 1), { slot: 'cpv_9', zeroBasedIndex: 0 });
assert.deepEqual(resolveAuditImageSlot(3, 2, 2, 0), { slot: 'cpv_8', zeroBasedIndex: 0 });
assert.deepEqual(resolveAuditImageSlot(4, 4, 1, 2), { slot: 'main', zeroBasedIndex: 3 });

// 16. v1.9.4 Full 3-tier audit image slot resolver (main -> cpv -> detail), real 3C credit map, USB fan 3C exemption, OCR typo & random sanitizer
assert.deepEqual(resolveFullAuditImageSlot(5, 4, {}, 1), { slot: 'detail', zeroBasedIndex: 0 });
assert.deepEqual(resolveFullAuditImageSlot(3, 1, { '5': 1 }, 10), { slot: 'detail', zeroBasedIndex: 0 });
assert.deepEqual(resolveFullAuditImageSlot(6, 5, { '3': 1, '4': 1, '13': 1 }, 2), { slot: 'cpv_3', imgType: 3, zeroBasedIndex: 0 });
assert.deepEqual(resolveFullAuditImageSlot(7, 3, { '3': 1, '4': 1, '13': 2 }, 5), { slot: 'cpv_13', imgType: 13, zeroBasedIndex: 1 });
assert.equal(VERIFIED_MFR_CREDIT_MAP['浙江苏泊尔家电制造有限公司'], '91330108757219514R');
assert.equal(VERIFIED_MFR_CREDIT_MAP['东莞市佳荷电子科技有限公司'], '91441900MA54YYR772');
assert.equal(VERIFIED_MFR_CREDIT_MAP['广东铁达信实业有限公司'], '91440101MA59GJLK0Y');
assert.equal(VERIFIED_MFR_CREDIT_MAP['成都彩虹电器（集团）股份有限公司'], '915101002019667683');
assert.equal(VERIFIED_MFR_CREDIT_MAP['广东美的环境电器制造有限公司'], '91442000755614545L');
assert.equal(isUsbHandheldFanExemptFrom3c('900000951', '优选 手持电风扇 USB充电桌面小电扇'), true);
assert.equal(isUsbHandheldFanExemptFrom3c('900000952', '京选电风扇家用宿舍落地扇16寸'), false);
assert.equal(sanitizeOcrUnitAndRandomTokens('脉动 维生素饮料 口味随机 600mI/瓶'), '脉动 维生素饮料 600ml/瓶');
assert.equal(sanitizeOcrUnitAndRandomTokens('农夫山泉茶兀 口味随机 茶饮料500m|/瓶'), '农夫山泉茶兀 茶饮料500ml/瓶');
assert.equal(sanitizeOcrUnitAndRandomTokens('乐事 青柠味原切马铃薯片 70g/袋*"2'), '乐事 青柠味原切马铃薯片 70g*2袋');

// 17. v1.9.5 Cotton-feel vs pure-cotton guard, X-ray auditRejectInfo parser, targeted media pruner, official rec catMap purger
const surfaceOpts = [{ name: '纯棉' }, { name: '干爽网面' }, { name: '棉柔' }, { name: '蚕丝' }];
assert.equal(selectSanitarySurfaceOption('【高洁丝】放肆睡350mm丝薄棉柔夜用卫生巾5片/包', surfaceOpts)?.name, '棉柔');
assert.equal(selectSanitarySurfaceOption('花王乐而雅 零触感超丝特薄亲肤棉柔卫生巾 240mm', surfaceOpts)?.name, '棉柔');
assert.equal(selectSanitarySurfaceOption('七度空间 少女新超薄100%纯棉日用卫生巾 245mm', surfaceOpts)?.name, '纯棉');
assert.equal(selectSanitarySurfaceOption('护舒宝 干爽网面瞬吸卫生巾 240mm', surfaceOpts)?.name, '干爽网面');

const xr = parseXRayAuditRejectInfo('1.商品图片与商品名称不符（图2与标题不一致,【标题描述为乌龙茶，但图片显示产品为绿茶】图5展示500ml）；2.建议“商品类别”改为“乌龙茶”，“是否含糖”改为“0蔗糖”，“品牌”改为“农夫山泉,东方树叶”');
assert.deepEqual(xr.picIndices, [2, 5]);
assert.deepEqual(xr.suggestedAttrs, { '商品类别': '乌龙茶', '是否含糖': '0蔗糖', '品牌': '农夫山泉,东方树叶' });

const pr1 = pruneConflictingMediaIndices(['m0', 'm1', 'm2'], ['d0', 'd1', 'd2'], { removeMainIndices: [0, 2], removeDetailIndices: [1] });
assert.deepEqual(pr1.mainPics, ['m0', 'm1']); // main[0] protected by default
assert.deepEqual(pr1.detailPics, ['d0', 'd2']);
const pr2 = pruneConflictingMediaIndices(['m0_bad318ml', 'm1_good500ml'], ['d0'], { removeMainIndices: [0], allowRemoveMain0: true });
assert.deepEqual(pr2.mainPics, ['m1_good500ml']); // main[0] safely dropped when replacement exists
const pr3 = pruneConflictingMediaIndices(['m0_only'], [], { removeMainIndices: [0], allowRemoveMain0: true });
assert.deepEqual(pr3.mainPics, ['m0_only']); // never empties mainPics

const purged = purgeAcceptedRecsFromCatMap({ '29128845402': { id: 200005239 }, '29120000001': { id: 200001382 } }, ['29128845402']);
assert.deepEqual(purged, { '29120000001': { id: 200001382 } });

// 18. v1.9.8 Object-shaped sellAttributesValueMap, expanded Class II NMPA brands, .gif/.webp transcode guard,
//     live ie.jn price/stock pre-sync & unit normalization invariant, 3-way barcode mismatch router,
//     主体占比较小 vs 未完整展示 router, and GS1 8°P beer specs
const objSellMap = {
  1200004519: {
    id: 1200004519,
    name: '售卖规格',
    options: [{ id: 'customized_attr_value_12毫升', valueId: 'customized_attr_value_12毫升', name: '12毫升', label: '12毫升', value: '12毫升' }],
    optionsMap: {},
  },
};
const skuObjTest = { id: '901', spec: '12毫升', specName: '12毫升', categoryAttrList: [{ id: 'customized_attr_value_12毫升', parentName: '售卖规格', value: '12毫升' }] };
applySkuSpecWriteback(skuObjTest, '120ml/瓶', objSellMap, 1);
assert.equal(objSellMap[1200004519].options[0].value, '120ml/瓶');
assert.ok(objSellMap[1200004519].optionsMap['customized_attr_value_120ml/瓶']);

const pleAttrs = [
  { name: '医疗器械分类', options: [{ name: 'I 类' }, { name: 'II 类' }], selected: [] },
  { name: '注册证编号/备案凭证编号', options: [], selected: [{ name: '详见内包装' }] },
  { name: '医疗器械生产许可证/备案编号', options: [], selected: [] },
  { name: '生产企业名称', options: [], selected: [] },
];
const ple = resolveMedicalDeviceOverrides('倍力乐大号超薄避孕套10只/盒', '倍力乐', '10只/盒', pleAttrs);
assert.equal(ple['医疗器械分类'], 'II 类');
assert.equal(ple['注册证编号/备案凭证编号'], '桂械注准20172180041');
const david = resolveMedicalDeviceOverrides('大卫 早早孕(HCG)检测试纸 2条/盒', '大卫', '2条/盒', pleAttrs);
assert.equal(david['医疗器械分类'], 'II 类');
assert.equal(david['注册证编号/备案凭证编号'], '粤械注准20152400626');

const prodWithGif = {
  pictureList: ['http://p0.meituan.net/sgopen/a1.gif', 'http://p0.meituan.net/sgopen/a2.jpg'],
  pictureContentList: ['https://p1.meituan.net/sgopen/d1.webp?w=790&h=1000'],
  cpvGuidePicMap: { '10': { urlList: ['http://p0.meituan.net/sgopen/c1.png'] } },
};
assert.equal(findNonStandardImageUrls(prodWithGif).length, 2);
const repCnt = replaceTranscodedImageUrls(prodWithGif, {
  'http://p0.meituan.net/sgopen/a1.gif': 'http://p0.meituan.net/shangouproductapi/a1_clean.jpg',
  'http://p1.meituan.net/sgopen/d1.webp': 'http://p0.meituan.net/shangouproductapi/d1_clean.jpg',
});
assert.equal(repCnt, 2);
assert.equal(prodWithGif.pictureList[0], 'http://p0.meituan.net/shangouproductapi/a1_clean.jpg');
assert.equal(prodWithGif.pictureContentList[0], 'http://p0.meituan.net/shangouproductapi/d1_clean.jpg?w=790&h=1000');

const auditProd = { skuList: [{ id: '1', price: { value: 25.99, unit: '个' }, stock: 15, sellStatus: 0 }] };
const liveBefore = { skuList: [{ id: '1', price: { value: 25.99, unit: '个' }, stock: 12, sellStatus: 0 }] };
const liveAfter = { skuList: [{ id: '1', price: { value: 25.99, unit: '份' }, stock: 12, sellStatus: 0 }] };
const inv = syncLivePriceStockAndCompareInvariants(auditProd, liveBefore, liveAfter);
assert.equal(auditProd.skuList[0].stock, 12); // stale audit stock 15 overwritten with live stock 12
assert.equal(inv.ok, true); // unit normalization '个' -> '份' does not false-fail numeric price invariant

assert.equal(classifyBarcodeMismatchRoute({ name: '老雪12°P啤酒 500ml*12听', skuList: [{ id: 1 }, { id: 2 }] }, '条形码不符'), 'multi_sku_title_spec_conflict');
assert.equal(classifyBarcodeMismatchRoute({ name: '激薄避孕套10只装', skuList: [{ id: 1, upc: '4547691689726' }] }, '商品图片所示信息与商品标题存在信息冲突'), 'image_or_title_spec_conflict');
assert.equal(classifyBarcodeMismatchRoute({ name: '勇闯天涯啤酒500ml*3罐', skuList: [{ id: 1, upc: '6921317905122' }] }, '条形码对应单听装'), 'replace_or_allow_empty_upc');

assert.deepEqual(resolveMainImageFrameStrategy('商品图片:商品主体占比较小', [0, 0, 6]), { action: 'promote_white_bg_packshot', promoteMainIndex: 3 });
assert.deepEqual(resolveMainImageFrameStrategy('商品图片:商品主体占比较小', [0, 1, 0]), { action: 'crop_zoom_subject', targetFillRatio: 0.84 });
assert.deepEqual(resolveMainImageFrameStrategy('商品图片:商品主体未完整展示', [6]), { action: 'pad_full_frame', targetFillRatio: 0.82 });

assert.deepEqual(resolveChineseBeerStandardSpecs('雪花勇闯天涯 8°P啤酒 500ml/罐'), { shelfLifeDays: '360', alcohol: '≥3.0', wort: '8' });
assert.deepEqual(resolveChineseBeerStandardSpecs('雪花 勇闯天涯8.0°P啤酒 500ml*12瓶 整箱装', '500ml*12瓶'), { shelfLifeDays: '180', alcohol: '≥3.0', wort: '8.0' });
assert.deepEqual(resolveChineseBeerStandardSpecs('雪花 经典老雪12°P浓色醇香啤酒 整箱装', '640ml*12瓶'), { shelfLifeDays: '270', alcohol: '≥4.7', wort: '12' });
assert.deepEqual(resolveChineseBeerStandardSpecs('雪花 经典老雪12°P浓色醇香啤酒 500ml*12罐'), { shelfLifeDays: '360', alcohol: '≥4.7', wort: '12' });
assert.deepEqual(resolveChineseBeerStandardSpecs('雪花 勇闯天涯SuperX 8.0°P啤酒 500ml*12听'), { shelfLifeDays: '360', alcohol: '≥3.0', wort: '8.0' });
assert.deepEqual(resolveChineseBeerStandardSpecs('雪花 勇闯天涯SuperX 9.0°P啤酒 500ml*12听'), { shelfLifeDays: '360', alcohol: '≥3.1', wort: '9.0' });
assert.deepEqual(resolveChineseBeerStandardSpecs('崂山啤酒 清爽型 500mlx12罐/箱 听装8°P'), { shelfLifeDays: '365', alcohol: '≥3.1', wort: '8' });
assert.deepEqual(resolveChineseBeerStandardSpecs('乌苏啤酒 红乌苏11°P啤酒 620ml/瓶', '620ml*1瓶'), { shelfLifeDays: '270', alcohol: '≥4.0', wort: '11' });

// 19. V2 `detail-v2/editNew` legacy `originValue` detection, 2D `valueExtend.valueList` vt=10 builder, & numeric-only vt=3 normalizer
const fabricMeta = {
  id: 1200004753,
  name: '面料成分',
  valueType: 10,
  required: true,
  valueFormatTypes: [{ type: 1 }],
  valueFormat: [
    { sequence: 1, type: 1 },
    { sequence: 2, type: 4, numberMin: 1, numberMax: 100 },
    { sequence: 3, type: 5, inputTypeSelect: [{ unitCode: 100, unitName: '%' }] },
  ],
};
assert.equal(isLegacyV2OriginValueUnmigrated(fabricMeta, { options: [], originValue: '涤纶(聚酯纤维)' }), true);
const builtFabric = buildV2StructuredVt10Option(fabricMeta, '涤纶(聚酯纤维)', '惠选 堆堆袜套 均码/双 白色', '白色');
assert.equal(builtFabric.value, '聚酯纤维100%');
assert.equal(builtFabric.valueExtend.valueList[0].length, 3);
assert.equal(isLegacyV2OriginValueUnmigrated(fabricMeta, { options: [builtFabric] }), false);

const packCountMeta = {
  id: 1200256708,
  name: '包装规格（只装）',
  valueType: 10,
  required: true,
  valueFormatTypes: [{ type: 1 }],
  valueFormat: [
    { sequence: 1, type: 4, numberMin: 1, numberMax: 200 },
    { sequence: 2, type: 5, inputTypeSelect: [{ unitCode: 201, unitName: '只' }] },
  ],
};
const builtPack = buildV2StructuredVt10Option(packCountMeta, '', '倍力乐 XXL大号避孕套 10只/盒', '10只/盒');
assert.equal(builtPack.value, '10只');
assert.equal(builtPack.valueExtend.valueList[0][0].value, '10');

assert.equal(normalizeNumericOnlyFreeTextValue({ name: '电源线长（m）', valueType: 3 }, '1m'), '1');
assert.equal(normalizeNumericOnlyFreeTextValue({ name: '产品名称', valueType: 3 }, '1m数据线'), '1m数据线');
assert.deepEqual(resolvePromptedCpvForceOverwriteTypes(['商品图片质量差:缺少包装标签图']), [3]);
assert.deepEqual(resolvePromptedCpvForceOverwriteTypes(['缺少配料表', '缺少尺码表']), [5, 14]);
assert.equal(isSafeV2CategoryAttrSuggest({ id: 1200000088, name: '品牌', required: false }, [{ valueName: '开学季' }], '【开学季】 惠选 男士速干五分短裤'), false);
assert.equal(isSafeV2CategoryAttrSuggest({ id: 1200000088, name: '品牌', required: true }, [{ valueName: '品胜（PISEN）' }], '原适 小冰充45W氮化镓快充充电器套装'), false);
assert.equal(isSafeV2CategoryAttrSuggest({ id: 1200000088, name: '品牌', required: true }, [{ valueName: '尤妮佳（unicharm）,苏菲（SOFY）' }], '苏菲 口袋魔法日用卫生巾240mmx10片'), true);
assert.equal(isSafeV2CategoryAttrSuggest({ id: 1200000088, name: '品牌', required: true }, [{ valueName: '杰士邦（jissbon）,第六感（SIXSEX）' }], '第6感 玻尿酸避孕套'), true);
const cleanedMat = stripResidualOtherFromMultiMaterialOptions([
  { name: '棉柔', selected: true },
  { name: '无纺布', selected: true },
  { name: '其他', selected: true },
]);
assert.deepEqual(cleanedMat.filter(x => x.selected).map(x => x.name), ['棉柔', '无纺布']);

// 20. v1.10.0 V2 productTextDesc guard, vt=1 single-select limit, ET7 pagination fix, medical spec normalization, & Step-0 every-pass autoFix filter
assert.equal(assertV2PatchFieldsValid({ description: 'dead v1 field' }).ok, false);
assert.equal(assertV2PatchFieldsValid({ productTextDesc: '规范商品说明' }).ok, true);

const singleLimited = enforceSingleSelectOptionLimit(
  { name: '提供礼赠包装', valueType: 1 },
  [{ name: '普通包装', selected: true }, { name: '环保包装', selected: true }],
);
assert.equal(singleLimited.length, 1);
assert.equal(singleLimited[0].name, '普通包装');

assert.equal(shouldContinueQualityListPagination(97, 1, 100, 184), true);
assert.equal(shouldContinueQualityListPagination(84, 2, 100, 184), false);
assert.equal(shouldContinueQualityListPagination(0, 2, 100, 184), false);

assert.equal(normalizeMedicalSpecModelValue('1片×1袋/袋'), '1片/袋');
assert.equal(normalizeMedicalSpecModelValue('10片×1盒/盒'), '10片/盒');
assert.equal(normalizeMedicalSpecModelValue('10只/盒'), '10只（1盒装）');
assert.equal(normalizeMedicalSpecModelValue('单人份装/盒'), '1人份/盒');
assert.equal(normalizeMedicalSpecModelValue('1件装', '人绒毛膜测定试纸 1人份/盒'), '1人份/盒');

const autoFixFiltered = filterSafeAutoFixCandidates([
  { id: '101', name: '糖果', auditInfo: { bizAuditStatus: 2 }, walleProblemItemDetail: { recommendItems: [{ name: '商品类目', value: '散装糖果' }] } },
  { id: '102', name: '圈外新增商品', auditInfo: { bizAuditStatus: 2 }, walleProblemItemDetail: { recommendItems: [{ name: '商品类目', value: '零食' }] } },
  { id: '103', name: '在审商品', auditInfo: { bizAuditStatus: 6 }, walleProblemItemDetail: { recommendItems: [{ name: '商品类目', value: '零食' }] } },
  { id: '104', name: '洗发水', auditInfo: { bizAuditStatus: 2 }, walleProblemItemDetail: { recommendItems: [{ name: '提供礼赠包装', value: '礼盒装' }] } },
  { id: '105', name: '整颗苹果', auditInfo: { bizAuditStatus: 2 }, walleProblemItemDetail: { recommendItems: [{ name: '商品类目', value: '鲜果切' }] } },
], { frozenIds: ['101', '103', '104', '105'], inReviewIds: [] });
assert.deepEqual(autoFixFiltered.map(x => x.id), ['101']);

console.log(JSON.stringify({ ok: true, suite: 'v19_guards', tests: 127 }));
