import assert from 'node:assert/strict';
import {
  buildStoreUpdateBody,
  evaluateInvariants,
  parseCliArgs,
  patchTenantSlot14,
  snapshotGuard,
} from './platforms/qnh/apply_local_size_charts.mjs';

const NEW_URL = 'https://p0.meituan.net/example/local_size_chart_999.jpg';

// 1. patchTenantSlot14 synthesizes missing slot 14 and ONLY sets mt_channel_category_property coverage
{
  const tdBefore = {
    spuId: '9990001',
    spuName: '测试女士上衣',
    picUrlList: ['https://example.invalid/main1.jpg'],
    picContentList: ['https://example.invalid/detail1.jpg'],
    mtSpecialPictureList: null,
    spuChannelInfoList: [{ channelId: 100, specialPictureList: null }],
    skus: [{ skuId: '111', specName: 'M' }],
  };
  const body = patchTenantSlot14(tdBefore, NEW_URL);
  assert.deepEqual(body.coverageRequest, {
    fieldCoverageInfoList: [{ field: 'mt_channel_category_property', coverToStore: 1 }],
  });
  const top14 = body.tenantSpu.mtSpecialPictureList.find((p) => p.pictureType === 14);
  const ch14 = body.tenantSpu.spuChannelInfoList[0].specialPictureList.find((p) => p.pictureType === 14);
  assert.deepEqual(top14.pictureUrl, [NEW_URL]);
  assert.deepEqual(ch14.pictureUrl, [NEW_URL]);
  assert.equal(top14.pictureTitle, '尺码表');
}

// 2. buildStoreUpdateBody penetrates customized store slot 14 while preserving all store-custom fields & omitting configSnapshot
{
  const sd = {
    spuId: '9990001',
    spuName: '门店独立自定义名称',
    customizedNameFlag: true,
    customizedPicFlag: true,
    onlineStatus: 2,
    onlineChannels: [100],
    storeEntityType: 3,
    configSnapshot: { shouldNeverBeSent: true },
    picInfoList: [
      { picUrl: 'https://example.invalid/store_main1.jpg', isDelete: false },
      { picUrl: 'https://example.invalid/deleted.jpg', isDelete: true },
    ],
    mainFrontCategoryList: [{ frontCategoryId: 501 }],
    mtSpecialPictureList: [
      { pictureType: 14, pictureTitle: '尺码表', customized: true, pictureUrl: ['https://example.invalid/old_bad.jpg'] },
    ],
    storeSkuList: [
      {
        skuId: '111',
        spec: 'M',
        storePrice: '39.9',
        onlinePrice: '42.9',
        onlineStatus: 2,
        storeSkuErpInfo: { isFromErp: 0 },
      },
    ],
  };
  const req = buildStoreUpdateBody(sd, 123456, NEW_URL);
  assert.equal(req.storeId, 123456);
  assert.equal(req.operateType, 2);
  assert.equal(req.adjustStock.entityId, '123456');
  assert.equal(req.storeSpu.customizedNameFlag, true);
  assert.equal(req.storeSpu.customizedName, '门店独立自定义名称');
  assert.equal(req.storeSpu.customizedPicUrlListFlag, true);
  assert.deepEqual(req.storeSpu.customizedPicUrlList, ['https://example.invalid/store_main1.jpg']);
  assert.equal(req.storeSpu.onlineStatus, 2);
  assert.deepEqual(req.storeSpu.storeMainFrontCategoryIdList, [501]);
  assert.equal(req.storeSpu.skuList[0].storePrice, '39.9');
  assert.equal(req.storeSpu.skuList[0].unifiedOnlinePrice, '42.9');
  assert.equal('configSnapshot' in req.storeSpu, false);
  const slot14 = req.storeSpu.mtSpecialPictureList.find((p) => p.pictureType === 14);
  assert.deepEqual(slot14.pictureUrl, [NEW_URL]);
  assert.equal(slot14.customized, true);
}

// 3. evaluateInvariants passes on clean write and catches any accidental mutation
{
  const tdBefore = {
    spuName: '女士T恤',
    picUrlList: ['https://example.invalid/m1.jpg'],
    picContentList: ['https://example.invalid/d1.jpg'],
    skus: [{ skuId: '1', specName: 'S' }],
    mtSpecialPictureList: [],
    spuChannelInfoList: [{ channelId: 100, specialPictureList: [] }],
  };
  const sdBefore = {
    spuName: '女士T恤',
    customizedNameFlag: false,
    customizedPicFlag: false,
    onlineStatus: 1,
    picInfoList: [{ picUrl: 'https://example.invalid/m1.jpg', isDelete: false }],
    pictureContents: ['https://example.invalid/d1.jpg'],
    storeSkuList: [{ skuId: '1', spec: 'S', storePrice: '29.9', onlinePrice: '29.9', onlineStatus: 1 }],
    mtSpecialPictureList: [{ pictureType: 14, customized: false, pictureUrl: null }],
    tenantMtSpecialPictureList: [],
  };
  const tdAfter = structuredClone(tdBefore);
  tdAfter.mtSpecialPictureList = [{ pictureType: 14, pictureUrl: [NEW_URL] }];
  const sdAfter = structuredClone(sdBefore);
  sdAfter.tenantMtSpecialPictureList = [{ pictureType: 14, pictureUrl: [NEW_URL] }];

  const gb = snapshotGuard(tdBefore, sdBefore);
  const ga = snapshotGuard(tdAfter, sdAfter);
  const okCheck = evaluateInvariants(gb, ga, NEW_URL);
  assert.equal(okCheck.verified, true);
  assert.deepEqual(okCheck.failedInvariants, []);

  // Mutate price -> invariant MUST catch it!
  const sdBroken = structuredClone(sdAfter);
  sdBroken.storeSkuList[0].storePrice = '19.9';
  const brokenCheck = evaluateInvariants(gb, snapshotGuard(tdAfter, sdBroken), NEW_URL);
  assert.equal(brokenCheck.verified, false);
  assert.ok(brokenCheck.failedInvariants.includes('sdSkus'));
}

// 4. parseCliArgs clamps tabs/workers and parses flags cleanly
{
  const parsed = parseCliArgs(['apply', '--store-id', '778899', '--manifest', 'm.json', '--run-dir', 'run', '--canary-only', '--tabs', '99']);
  assert.equal(parsed.command, 'apply');
  assert.equal(parsed.storeId, '778899');
  assert.equal(parsed.canaryOnly, true);
  assert.equal(parsed.tabs, 4);
}

console.log(JSON.stringify({ passed: true, suite: 'local_size_chart_qnh_writer' }));
