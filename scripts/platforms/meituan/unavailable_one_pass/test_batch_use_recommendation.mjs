#!/usr/bin/env node
import assert from 'node:assert/strict';
import {
  chunkIds,
  filterSafeRecommendationSpus,
  isGiftAffirmativeRecommendation,
} from './batch_use_recommendation.mjs';

const sampleList = [
  {
    id: 1001,
    name: '卫生巾示例',
    autoFixType: 2,
    walleProblemItemDetail: {
      recommendItems: [{ code: 12, name: '属性描述', items: [{ attrName: '材质', values: [{ value: '棉柔' }] }] }],
    },
  },
  {
    id: 1002,
    name: '正在审核中的商品',
    autoFixType: 2,
    walleProblemItemDetail: { recommendItems: [{ code: 3, name: '商品类目', value: '食品>零食' }] },
  },
  {
    id: 1003,
    name: '推荐赠品风险商品',
    autoFixType: 1,
    walleProblemItemDetail: {
      recommendItems: [{ code: 12, name: '属性描述', items: [{ attrName: '赠品', values: [{ value: '赠礼袋' }] }] }],
    },
  },
  {
    id: 1004,
    name: '推荐否定赠品安全商品',
    autoFixType: 2,
    walleProblemItemDetail: {
      recommendItems: [{ code: 12, name: '属性描述', items: [{ attrName: '提供礼赠包装', values: [{ value: '普通包装' }] }] }],
    },
  },
  {
    id: 1005,
    name: '运行后新增不在首帧冻结集合的商品',
    autoFixType: 2,
    walleProblemItemDetail: { recommendItems: [] },
  },
  {
    id: 1006,
    name: '不可自动优化项',
    autoFixType: 0,
    walleProblemItemDetail: { recommendItems: [] },
  },
];

assert.equal(isGiftAffirmativeRecommendation(sampleList[2].walleProblemItemDetail.recommendItems), true);
assert.equal(isGiftAffirmativeRecommendation(sampleList[3].walleProblemItemDetail.recommendItems), false);
assert.equal(
  isGiftAffirmativeRecommendation([{ code: 3, name: '商品类目', value: '水果>果切/果捞>鲜果切/果拼' }], '果园现摘新鲜梨子约300g'),
  true,
);
assert.equal(
  isGiftAffirmativeRecommendation([{ code: 3, name: '商品类目', value: '水果>果切/果捞>鲜果切/果拼' }], '盒装新鲜果切西瓜拼盘300g'),
  false,
);

const res = filterSafeRecommendationSpus(sampleList, {
  frozenCohortIds: ['1001', '1002', '1003', '1004', '1006'],
  inReviewIds: ['1002'],
});

assert.deepEqual(res.safeIds, [1001, 1004]);
assert.deepEqual(res.skippedInReview, ['1002']);
assert.equal(res.skippedGiftRisk.length, 1);
assert.equal(res.skippedGiftRisk[0].spu_id, '1003');
assert.deepEqual(res.skippedOutOfCohort, ['1005']);
assert.deepEqual(res.skippedNotAutoFixable, ['1006']);

assert.deepEqual(chunkIds([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]]);

// v1.9.6: includeInReview + allowCategoryRecsWithFollowup mode for recurring cron / multi-pass cleanup
const recurringRes = filterSafeRecommendationSpus(
  [
    ...sampleList,
    {
      id: 1007,
      name: '【新鲜水果】本地红心火龙果整果 约200g',
      autoFixType: 2,
      walleProblemItemDetail: { recommendItems: [{ code: 3, name: '商品类目', value: '水果>果切/果捞>鲜果切/果拼' }] },
    },
  ],
  {
    frozenCohortIds: ['1001', '1002', '1003', '1004', '1007'],
    inReviewIds: ['1002'],
    includeInReview: true,
    allowCategoryRecsWithFollowup: true,
  },
);
assert.deepEqual(recurringRes.safeIds, [1001, 1002, 1004, 1007]);
assert.deepEqual(recurringRes.categoryFollowupIds, [1002, 1007]);
assert.equal(recurringRes.skippedGiftRisk.length, 1);

console.log(JSON.stringify({ ok: true, suite: 'batch_use_recommendation', tests: 12 }));
