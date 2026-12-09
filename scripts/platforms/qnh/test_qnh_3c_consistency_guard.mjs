import assert from 'node:assert/strict';
import {
  fillProperty,
  has3cCertQualification,
  is3cConsistencySensitiveAttr,
  isPropEmpty,
  processSpuRecord,
  shouldSkipFor3cConsistencyGuard,
} from './required_property_rules.mjs';

function makeProp(attrId, attrName, isRequired, value = '', extra = {}) {
  return {
    attrId: String(attrId),
    attrName,
    attrValueType: '3',
    characterType: '1,2,3,4',
    isRequired,
    customValue: value ? [{ attrValueId: null, attrValue: value, structAttrValueList: [] }] : [],
    originalInputValue: value || null,
    maxTextLength: 40,
    ...extra,
  };
}

// 1. 3C certificate qualification detection
const detailWithUploaded3c = {
  spuName: '示例品牌 氮化镓PD30W双C口快充套装',
  skus: [{ specName: '1套' }],
  mtSpecialPictureList: [
    {
      pictureType: 4,
      pictureTitle: '3C证书',
      pictureDesc: '本商品对应的《中国国家强制性产品认证证书》',
      isRequired: 1,
      pictureUrl: ['https://example.com/3c.jpg'],
      deleted: false,
    },
  ],
  spuChannelInfoList: [
    {
      channelId: 100,
      categoryCode: '1001',
      categoryName: '充电器',
      categoryProperties: [
        makeProp('1', '3C认证证书编号', 1, '2024230907005279', { characterType: '3' }),
        makeProp('2', '生产厂家名称', 2, ''),
        makeProp('3', '生产厂家地址', 2, ''),
        makeProp('4', '生产者（制造商）的统一社会信用代码', 2, '', { characterType: '1,2,3' }),
        makeProp('5', '生产者（制造商）名称', 1, '示例电子科技有限公司'),
      ],
    },
    {
      channelId: 200,
      categoryCode: '2001',
      categoryName: '充电器',
      categoryProperties: [
        makeProp('11', '强制性产品认证证书编号', 1, ''),
        makeProp('12', '生产企业', 2, ''),
        makeProp('13', '生产厂家地址', 2, ''),
      ],
    },
  ],
};

assert.equal(has3cCertQualification(detailWithUploaded3c), true);
assert.equal(is3cConsistencySensitiveAttr('生产者（制造商）的统一社会信用代码'), true);
assert.equal(is3cConsistencySensitiveAttr('生产厂家名称'), true);
assert.equal(is3cConsistencySensitiveAttr('生产者（制造商）名称'), true);
assert.equal(is3cConsistencySensitiveAttr('生产企业'), true);
assert.equal(is3cConsistencySensitiveAttr('生产厂家地址'), false);
assert.equal(is3cConsistencySensitiveAttr('生产企业卫生许可证号'), false);
assert.equal(is3cConsistencySensitiveAttr('3C认证证书编号'), false);

// Even if official recommendations try to fill non-required factory/credit code, 3C guard must block them!
const rec100 = [
  { attrId: '2', attrName: '生产厂家名称', customValue: [{ attrValue: '推荐厂家名' }] },
  { attrId: '4', attrName: '生产者（制造商）的统一社会信用代码', customValue: [{ attrValue: '91110000000000000X' }] },
];
const res3c = processSpuRecord({ spuId: 'TEST_3C_1', detail: structuredClone(detailWithUploaded3c), rec100, rec200: [] });

const mtProps = new Map(res3c.ch100.categoryProperties.map(p => [p.attrName, p]));
const elmProps = new Map(res3c.ch200.categoryProperties.map(p => [p.attrName, p]));

// Non-required factory name & credit code MUST stay empty on both channels
assert.equal(isPropEmpty(mtProps.get('生产厂家名称')), true);
assert.equal(isPropEmpty(mtProps.get('生产者（制造商）的统一社会信用代码')), true);
assert.equal(isPropEmpty(elmProps.get('生产企业')), true);

// Required manufacturer name & 3C cert code & non-sensitive address MUST remain / be filled
assert.equal(mtProps.get('生产者（制造商）名称').customValue[0].attrValue, '示例电子科技有限公司');
assert.equal(mtProps.get('生产厂家地址').customValue[0].attrValue, '中国境内');
assert.equal(elmProps.get('强制性产品认证证书编号').customValue[0].attrValue, '2024230907005279');
assert.equal(elmProps.get('生产厂家地址').customValue[0].attrValue, '中国境内');

// Unfilled metadata explicitly marks the 3C guard reason
const skippedNames100 = res3c.unfilled100
  .filter(u => u.skippedReason === '3c_cert_non_required_manufacturer_or_credit_code')
  .map(u => u.attrName)
  .sort();
assert.deepEqual(skippedNames100, ['生产厂家名称', '生产者（制造商）的统一社会信用代码']);
const skippedNames200 = res3c.unfilled200
  .filter(u => u.skippedReason === '3c_cert_non_required_manufacturer_or_credit_code')
  .map(u => u.attrName);
assert.deepEqual(skippedNames200, ['生产企业']);

// 2. Pre-existing real credit code on a 3C product MUST NOT be cleared or overwritten
const detailPreExisting3c = structuredClone(detailWithUploaded3c);
detailPreExisting3c.spuChannelInfoList[0].categoryProperties[3] = makeProp(
  '4',
  '生产者（制造商）的统一社会信用代码',
  2,
  '913301015660590600',
  { characterType: '1,2,3' },
);
const resPre = processSpuRecord({ spuId: 'TEST_3C_PRE', detail: detailPreExisting3c, rec100: [], rec200: [] });
const preCredit = resPre.ch100.categoryProperties.find(p => p.attrName === '生产者（制造商）的统一社会信用代码');
assert.equal(preCredit.customValue[0].attrValue, '913301015660590600');

// 3. Required credit code / required manufacturer name MUST still be filled by fillProperty
const reqMfrProp = makeProp('5', '生产者（制造商）名称', 1, '');
const nonReqMfrProp = makeProp('2', '生产厂家名称', 2, '');
const nonReqCreditProp = makeProp('4', '生产者（制造商）的统一社会信用代码', 2, '');
assert.equal(shouldSkipFor3cConsistencyGuard(reqMfrProp, detailWithUploaded3c), false);
assert.equal(shouldSkipFor3cConsistencyGuard(nonReqMfrProp, detailWithUploaded3c), true);
assert.equal(shouldSkipFor3cConsistencyGuard(nonReqCreditProp, detailWithUploaded3c), true);
assert.equal(fillProperty(nonReqMfrProp, '示例品牌 充电器', { detail: detailWithUploaded3c }), null);
assert.equal(fillProperty(nonReqCreditProp, '示例品牌 充电器', { detail: detailWithUploaded3c }), null);
const filledReqMfr = fillProperty(reqMfrProp, '示例品牌 充电器', { detail: detailWithUploaded3c });
assert.ok(filledReqMfr && filledReqMfr[0].attrValue.length > 0);

// 4. Non-3C product (e.g., snack with ingredient picture only) MUST still fill non-required factory name normally
const detailNon3c = {
  spuName: '测试零食 锅巴 100g/袋',
  skus: [{ specName: '100g/袋' }],
  mtSpecialPictureList: [
    { pictureType: 5, pictureTitle: '配料&营养成分图', pictureUrl: ['https://example.com/ing.jpg'], deleted: false },
  ],
  spuChannelInfoList: [
    { channelId: 100, categoryCode: '10', categoryName: '膨化食品', categoryProperties: [] },
    {
      channelId: 200,
      categoryCode: '20',
      categoryName: '膨化食品',
      categoryProperties: [
        makeProp('201', '生产厂家名称', 2, ''),
        makeProp('202', '生产企业卫生许可证号', 2, ''),
      ],
    },
  ],
};
assert.equal(has3cCertQualification(detailNon3c), false);
const resNon3c = processSpuRecord({ spuId: 'TEST_NON_3C', detail: detailNon3c, rec100: [], rec200: [] });
const non3cMfr = resNon3c.ch200.categoryProperties.find(p => p.attrName === '生产厂家名称');
const non3cLic = resNon3c.ch200.categoryProperties.find(p => p.attrName === '生产企业卫生许可证号');
assert.ok(non3cMfr.customValue[0].attrValue.includes('商品生产企业'));
assert.equal(non3cLic.customValue[0].attrValue, '不适用');

// 5. Fallback detection when specialPictureList is omitted (e.g., list payload) but 3C attribute exists
const detailWithoutPicList = structuredClone(detailWithUploaded3c);
delete detailWithoutPicList.mtSpecialPictureList;
assert.equal(has3cCertQualification(detailWithoutPicList), true);
const resNoPicList = processSpuRecord({ spuId: 'TEST_3C_NO_PIC_LIST', detail: detailWithoutPicList, rec100, rec200: [] });
const mtPropsNoPic = new Map(resNoPicList.ch100.categoryProperties.map(p => [p.attrName, p]));
const elmPropsNoPic = new Map(resNoPicList.ch200.categoryProperties.map(p => [p.attrName, p]));
assert.equal(isPropEmpty(mtPropsNoPic.get('生产厂家名称')), true);
assert.equal(isPropEmpty(mtPropsNoPic.get('生产者（制造商）的统一社会信用代码')), true);
assert.equal(isPropEmpty(elmPropsNoPic.get('生产企业')), true);

// 6. Unconditional non-required credit-code block even when fillProperty is called WITHOUT detail/context
const standaloneNonReqCredit = makeProp('99', '生产者（制造商）的统一社会信用代码', 2, '', { characterType: '1,2,3' });
assert.equal(shouldSkipFor3cConsistencyGuard(standaloneNonReqCredit, null), true);
assert.equal(fillProperty(standaloneNonReqCredit, '任意普通商品'), null);

console.log('test_qnh_3c_consistency_guard.mjs: ALL PASSED');
