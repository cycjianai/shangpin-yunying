#!/usr/bin/env node
import assert from 'node:assert/strict';
import {
  buildShelfLifeOption,
  extractBrandCandidates,
  filterToInitialCohort,
  isStrictGiftAttr,
  parseAttrValueSugList,
  parseWalleProblemsIncludingEmpty,
  selectConcreteAttributeOption,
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

console.log(JSON.stringify({ ok: true, suite: 'v19_guards', tests: 18 }));
