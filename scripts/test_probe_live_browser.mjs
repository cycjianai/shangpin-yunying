import assert from 'node:assert/strict';
import { classifyMerchantTabUrl } from './probe_live_browser.mjs';

assert.equal(classifyMerchantTabUrl('https://qnh.meituan.com/home.html#/unifiedGoods/tenant/spu-list'), 'qnh');
assert.equal(classifyMerchantTabUrl('https://saas-retail.ele.me/#/goods/list'), 'aoxiang');
assert.equal(classifyMerchantTabUrl('https://tc-supply-chain-portal.ele.me/#/home'), 'aoxiang');
assert.equal(classifyMerchantTabUrl('https://nr.ele.me/#/pc/storeCommodityManagementPc/'), 'taobao_flash');
assert.equal(classifyMerchantTabUrl('https://shangoue.meituan.com/#/reuse/sc/product/views/product/manager/home'), 'meituan');
assert.equal(classifyMerchantTabUrl('https://waimaie.meituan.com/#/home'), 'meituan');
assert.equal(classifyMerchantTabUrl('https://yiyao.meituan.com/#/product'), 'meituan');
assert.equal(classifyMerchantTabUrl('https://mini.guodongcheng.cn/#/goods'), 'minicheng');
assert.equal(classifyMerchantTabUrl('https://melody.shop.ele.me/#/goods'), 'eleme');
assert.equal(classifyMerchantTabUrl('chrome://extensions/'), null);
assert.equal(classifyMerchantTabUrl('https://example.com/'), null);

console.log(JSON.stringify({ passed: true, cases: 11 }));
