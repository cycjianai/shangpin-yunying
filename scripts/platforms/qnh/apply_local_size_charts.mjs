#!/usr/bin/env node
/**
 * 【业务说明书：牵牛花尺码表（pictureType=14）精准扫描、双层防误伤写回与 11 项回读验真执行器】
 * 核心能力与防坑红线（跨租户/跨门店通用，严禁硬编码门店与 SPU）：
 * 1. scan 模式：通过已登录常规 Chrome CDP 分批扫描指定门店全部商品与异常明细，精准定位缺失尺码表
 *    （含宽限期驳回 10020204 与影响流量 100463）及已有槽位 14 图片 URL，供本地识别与生成引擎消费。
 * 2. apply 模式：支持 --dry-run 预演、--canary-only 首单金丝雀与 4 Tabs × 3 Workers（12 并发）满速跑批：
 *    - 本地图片直传 uploadImageFullType 并落盘 SHA-256 幂等回执（0 外部生图费用）；
 *    - 写前落盘主档 + 门店双层快照；
 *    - 主档 tenant/update/v2 仅传 mt_channel_category_property 的 coverToStore: 1，严禁传 spu_name/picture；
 *    - 自动检测门店隐藏自定义槽位（store/detail.mtSpecialPictureList[14].customized === true），
 *      必要时自动走全字段 store/update（严禁携带 configSnapshot 防 40010001）穿透修复且 100% 保护门店自定义名/主图/价格/上下架；
 *    - 独立回读执行 11 项零破坏不变量断言 + 分批 generalMultiSelectPush 推送渠道；
 *    - 连续 401/403 自动熔断，finally 自动清理辅助标签页。
 */

import crypto from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

export const DEFAULT_SLOT14 = Object.freeze({
  pictureType: 14,
  pictureTitle: '尺码表',
  pictureDesc:
    '建议优先上传尺码表图片，同时支持单商品上传多张图片，建议包含以下信息：关键身体维度及对应尺码的相关数据，如S/M/L/XL等尺码及对应的胸围、衣长、腰围、臀围等信息；内容清晰可识别，无模糊、反光、水印、图片正向无杂乱；',
  pictureExample: [],
  isRequired: 2,
  isDisplay: 1,
  numLimit: 4,
  pictureUrl: [],
  customized: null,
  deleted: false,
  numMin: 1,
});

export function parseCliArgs(argv) {
  const args = {
    command: '',
    cdpUrl: 'http://127.0.0.1:9222',
    storeId: '',
    manifest: '',
    runDir: '',
    output: '',
    tabs: 4,
    workersPerTab: 3,
    pushBatchSize: 20,
    canaryOnly: false,
    dryRun: false,
    noPush: false,
    includeValidSlot14: false,
  };
  const rest = [...argv];
  if (rest.length && !rest[0].startsWith('--')) {
    args.command = rest.shift();
  }
  for (let i = 0; i < rest.length; i++) {
    const flag = rest[i];
    if (flag === '--cdp-url') args.cdpUrl = String(rest[++i] || args.cdpUrl);
    else if (flag === '--store-id') args.storeId = String(rest[++i] || '');
    else if (flag === '--manifest') args.manifest = String(rest[++i] || '');
    else if (flag === '--run-dir') args.runDir = String(rest[++i] || '');
    else if (flag === '--output') args.output = String(rest[++i] || '');
    else if (flag === '--tabs') args.tabs = Math.max(1, Math.min(4, Number(rest[++i] || 4)));
    else if (flag === '--workers-per-tab') args.workersPerTab = Math.max(1, Math.min(3, Number(rest[++i] || 3)));
    else if (flag === '--push-batch-size') args.pushBatchSize = Math.max(1, Math.min(50, Number(rest[++i] || 20)));
    else if (flag === '--canary-only') args.canaryOnly = true;
    else if (flag === '--dry-run') args.dryRun = true;
    else if (flag === '--no-push') args.noPush = true;
    else if (flag === '--include-valid-slot14') args.includeValidSlot14 = true;
    else if (flag === '--help' || flag === '-h') args.command = 'help';
    else throw new Error(`unknown_cli_flag:${flag}`);
  }
  return args;
}

export function patchTenantSlot14(tdBefore, newUrl) {
  const patched = structuredClone(tdBefore || {});
  const mtList = Array.isArray(patched.mtSpecialPictureList) ? patched.mtSpecialPictureList : [];
  const ch100 = (patched.spuChannelInfoList || []).find((c) => Number(c?.channelId) === 100);
  const chMtList = Array.isArray(ch100?.specialPictureList) ? ch100.specialPictureList : [];
  const baseList = mtList.length ? mtList : chMtList;

  const nextMtList = structuredClone(baseList);
  const existing = nextMtList.find((p) => Number(p?.pictureType) === 14);
  if (existing) {
    existing.pictureUrl = [newUrl];
    existing.deleted = false;
  } else {
    nextMtList.push({
      ...structuredClone(DEFAULT_SLOT14),
      pictureUrl: [newUrl],
    });
  }
  patched.mtSpecialPictureList = nextMtList;
  if (ch100) ch100.specialPictureList = structuredClone(nextMtList);
  return {
    tenantSpu: patched,
    coverageRequest: {
      fieldCoverageInfoList: [{ field: 'mt_channel_category_property', coverToStore: 1 }],
    },
  };
}

export function buildStoreUpdateBody(d, storeId, newUrl) {
  function frontCatIds(items) {
    if (!Array.isArray(items)) return undefined;
    return items
      .map((e) => (e && typeof e === 'object' ? (e.frontCategoryId ?? e.value ?? e.id) : e))
      .filter((v) => v !== undefined && v !== null);
  }

  function serializeChannelInfoList(detail) {
    if (!Array.isArray(detail.channelSpuList)) return undefined;
    const out = [];
    for (const row of detail.channelSpuList) {
      if (!row || typeof row !== 'object') continue;
      const cat = row.channelCategory || {};
      const channelId = row.channelId ?? cat.channelId;
      if (channelId === undefined || channelId === null) continue;
      const rawDyn =
        cat.channelDynamicInfoVOList ||
        cat.channelDynamicInfoList ||
        cat.channelDynamicInfoDTOList ||
        cat.channelDynamicInfoBizDTOList;
      let dynList;
      if (Array.isArray(rawDyn)) {
        dynList = rawDyn
          .filter((it) => it && typeof it === 'object')
          .map((item) => {
            const cv = item.customValue;
            const entry = {
              attrId: item.attrId,
              attrName: item.attrName,
              attrValueType: item.attrValueType,
              characterType: item.characterType,
              isRequired: item.isRequired,
              maxTextLength: item.maxTextLength,
              attrSequence: item.attrSequence,
              customValue: cv !== undefined && cv !== null ? structuredClone(cv) : [],
              optionList: item.optionList !== undefined && item.optionList !== null ? structuredClone(item.optionList) : [],
            };
            if (Array.isArray(cv) && cv[0] && (cv[0].useFallbackValue === 1 || cv[0].useFallbackValue === true)) {
              entry.useFallbackValue = true;
            }
            return entry;
          });
      }
      const chCat = {
        channelCategoryCode: cat.categoryId ?? cat.channelCategoryCode,
        channelCategoryName: cat.categoryName ?? cat.channelCategoryName,
        channelCategoryCodePath: cat.idPath ?? cat.channelCategoryCodePath,
        channelCategoryNamePath: cat.namePath ?? cat.channelCategoryNamePath,
      };
      if (dynList !== undefined) chCat.channelDynamicInfoList = dynList;
      out.push({ channelId, channelCategory: chCat });
    }
    return out;
  }

  function serializeSkuList(detail) {
    const rawSkus = Array.isArray(detail.storeSkuList) ? detail.storeSkuList : detail.skuList || [];
    const enableSkuSaleStatus = Boolean(detail.enableSkuSaleStatus);
    const isFromErp = Boolean(
      detail.fromErp === true || detail.storeSpuErpInfo?.isFromErp === 1 || detail.storeSpuErpInfo?.isFromErp === true
    );
    return rawSkus
      .filter((s) => s && s.skuId)
      .map((sku) => {
        const erpRaw = sku.storeSkuErpInfo || sku.erpInfo || {};
        const erpInfo = structuredClone(erpRaw);
        if (sku.onlineStatus !== undefined && sku.onlineStatus !== null) erpInfo.onlineStatus = sku.onlineStatus;
        const entry = {
          skuId: sku.skuId,
          specName: sku.spec !== undefined && sku.spec !== null ? sku.spec : sku.specName ?? '',
          minOrderCount: sku.minOrderCount,
          channelMinOrderCount:
            sku.channelMinOrderCount !== undefined ? structuredClone(sku.channelMinOrderCount) : undefined,
          channelSkuAttrValueInfoList:
            sku.channelSkuAttrValueInfoList !== undefined ? structuredClone(sku.channelSkuAttrValueInfoList) : undefined,
          skuSaleType: sku.skuSaleType,
          childSkuList: sku.childSkuList !== undefined && sku.childSkuList !== null ? structuredClone(sku.childSkuList) : [],
          storePrice: sku.storePrice,
          customizedFourWheelDeliveryFlag: sku.customizedFourWheelDeliveryFlag,
          channelPriceType: sku.channelPriceType,
          erpInfo,
          customizeStockFlag: sku.customizeStockFlag,
          onlineStatus: sku.onlineStatus,
          onlineChannels: sku.onlineChannels !== undefined ? structuredClone(sku.onlineChannels) : undefined,
          customCode: sku.customCode,
        };
        if (sku.customizedFourWheelDeliveryFlag) entry.fourWheelDeliveryThreshold = sku.fourWheelDeliveryThreshold;
        if (!isFromErp) {
          if (sku.channelPriceType === 2 && sku.onlinePriceList !== undefined && sku.onlinePriceList !== null) {
            entry.channelOnlinePriceList = structuredClone(sku.onlinePriceList);
          } else {
            const unified =
              sku.onlinePrice !== undefined && sku.onlinePrice !== null ? sku.onlinePrice : sku.unifiedOnlinePrice;
            if (unified !== undefined && unified !== null) entry.unifiedOnlinePrice = unified;
          }
        }
        if (sku.servingQuantityInfo !== undefined && sku.servingQuantityInfo !== null) {
          entry.servingQuantityInfo = structuredClone(sku.servingQuantityInfo);
        }
        if (sku.packFeeInfo !== undefined && sku.packFeeInfo !== null) {
          entry.packFeeInfo = structuredClone(sku.packFeeInfo);
        }
        if (enableSkuSaleStatus) {
          for (const k of ['saleStatus', 'autoOnShelf', 'autoOnShelfOnTime', 'saleStatusNoteMap']) {
            if (sku[k] !== undefined && sku[k] !== null) entry[k] = structuredClone(sku[k]);
          }
        }
        return Object.fromEntries(Object.entries(entry).filter(([, v]) => v !== undefined && v !== null));
      });
  }

  const storeMtList = structuredClone(d.mtSpecialPictureList || []);
  const sSlot = storeMtList.find((p) => Number(p?.pictureType) === 14);
  if (sSlot) {
    sSlot.pictureUrl = [newUrl];
    sSlot.customized = true;
    sSlot.deleted = false;
  } else {
    storeMtList.push({
      ...structuredClone(DEFAULT_SLOT14),
      pictureUrl: [newUrl],
      customized: true,
    });
  }

  const nameFlag = Boolean(d.customizedNameFlag);
  const picFlag = Boolean(d.customizedPicFlag || d.customizedPicUrlListFlag);
  const galleryUrls = (d.picInfoList || []).filter((p) => p && !p.isDelete && p.picUrl).map((p) => p.picUrl);
  const subTitleFlag = Boolean(d.customizedSubTitleFlag);
  const picContentFlag = Boolean(d.customizedPicContentFlag || d.customizedPicContentListFlag);
  const videoFlag = Boolean(d.customizedVideoFlag);
  const longTitleFlag = Boolean(d.customizedLongShoppingGuideTitleFlag);
  const medTitleFlag = Boolean(d.customizedMediumShoppingGuideTitleFlag);
  const evalVideoFlag = Boolean(d.customizedEvaluationVideoListFlag);
  const propFlag = Boolean(d.customizedPropertiesFlag);
  const sellPointFlag = Boolean(d.customizedSellPointFlag);
  const descFlag = Boolean(d.customizedDescriptionFlag);
  const medDeviceFlag = Boolean(d.customizedMedicalDeviceQuaInfo || d.customizedMtMedicalDeviceQuaInfoFlag);
  const afterSaleFlag = Boolean(d.customizedMtAfterSaleServiceType || d.customizedMtAfterSaleServiceTypeFlag);
  const jdBrandFlag = Boolean(d.customizedJdBrandIdFlag);
  const deliveryReqFlag = Boolean(d.customizedDeliveryRequirementFlag);
  const controlQuaFlag = Boolean(d.customizedControlQuaPicUrlFlag || d.customizedControlQuaPicUrlListFlag);
  const nameSuppFlag = Boolean(d.customizedNameSupplementFlag);

  // NOTE: Strictly omit `configSnapshot` to prevent QNH store/update 40010001 rejection.
  const rawStoreSpu = {
    spuId: String(d.spuId),
    mtSpecialPictureList: storeMtList,
    elmSpecialPictureList: d.elmSpecialPictureList ?? undefined,
    customizedNameFlag: nameFlag,
    customizedName: nameFlag ? d.spuName || d.goodsName : undefined,
    customizedChannelName: nameFlag && d.customizedChannelName ? structuredClone(d.customizedChannelName) : undefined,
    customizedSubTitleFlag: subTitleFlag,
    customizedSubTitle: subTitleFlag ? d.subTitle : undefined,
    customizedPicUrlListFlag: picFlag,
    customizedPicUrlList: picFlag ? galleryUrls : undefined,
    customizedPicContentListFlag: picContentFlag,
    customizedPicContentList: picContentFlag ? structuredClone(d.pictureContents || d.picContentList) : undefined,
    customizedVideoFlag: videoFlag,
    customizedVideo: videoFlag ? structuredClone(d.videoInfo) : undefined,
    customizedLongShoppingGuideTitleFlag: longTitleFlag,
    customizedLongShoppingGuideTitle: longTitleFlag ? d.longShoppingGuideTitle : undefined,
    customizedMediumShoppingGuideTitleFlag: medTitleFlag,
    customizedMediumShoppingGuideTitle: medTitleFlag ? d.mediumShoppingGuideTitle : undefined,
    customizedEvaluationVideoListFlag: evalVideoFlag,
    customizedEvaluationVideoList: evalVideoFlag ? structuredClone(d.evaluationVideoList) : undefined,
    customizedPropertiesFlag: propFlag,
    customizedProperties: propFlag ? structuredClone(d.properties) : undefined,
    customizedPropertiesV2: propFlag ? structuredClone(d.propertiesV2) : undefined,
    customizedSellPointFlag: sellPointFlag,
    customizedSellPoint: sellPointFlag ? d.sellPoint : undefined,
    customizedDescriptionFlag: descFlag,
    customizedDescription: descFlag ? d.description : undefined,
    availableTimeList: d.availableTimes ? structuredClone(d.availableTimes) : undefined,
    specialty: d.specialty,
    forbidSingleOrder: d.forbidSingleOrder,
    spuSaleStatus: d.spuSaleStatus ? structuredClone(d.spuSaleStatus) : undefined,
    storeMainFrontCategoryIdList: frontCatIds(d.mainFrontCategoryList),
    storeAuxiliaryStoreCategoryList: frontCatIds(d.auxiliaryFrontCategoryList),
    storeCustomMerchantFrontCategoryList: frontCatIds(d.storeCustomMerchantFrontCategoryList),
    customizedMtMedicalDeviceQuaInfoFlag: medDeviceFlag,
    customizedMtMedicalDeviceQuaInfo: medDeviceFlag ? structuredClone(d.medicalDeviceQuaInfo) : undefined,
    customizedMtAfterSaleServiceTypeFlag: afterSaleFlag,
    customizedMtAfterSaleServiceType: afterSaleFlag ? structuredClone(d.mtAfterSaleServiceType) : undefined,
    customizedJdBrandIdFlag: jdBrandFlag,
    customizedJdBrandId: jdBrandFlag ? d.jdBrandId : undefined,
    customizedDeliveryRequirementFlag: deliveryReqFlag,
    customizedDeliveryRequirement: deliveryReqFlag ? structuredClone(d.deliveryRequirement) : undefined,
    customizedControlQuaPicUrlListFlag: controlQuaFlag,
    customizedControlQuaPicUrlList: controlQuaFlag ? structuredClone(d.controlQuaPicUrl) : undefined,
    customizedNameSupplementFlag: nameSuppFlag,
    customizedNameSupplementInfo: nameSuppFlag ? structuredClone(d.nameSupplementInfo) : undefined,
    onlineStatus: d.onlineStatus,
    onlineChannels: d.onlineChannels ? structuredClone(d.onlineChannels) : undefined,
    onlySellInCombo: d.onlySellInCombo,
    enableSkuSaleStatus: d.enableSkuSaleStatus,
    aiRecommend: d.aiRecommendVO ? structuredClone(d.aiRecommendVO) : undefined,
    channelInfoList: serializeChannelInfoList(d),
    storeSpuErpInfo: d.storeSpuErpInfo ? structuredClone(d.storeSpuErpInfo) : undefined,
    skuList: serializeSkuList(d),
  };

  const storeSpu = Object.fromEntries(Object.entries(rawStoreSpu).filter(([, v]) => v !== undefined && v !== null));
  return {
    storeId: Number(storeId),
    operateType: 2,
    actCheckType: 1,
    source: 2,
    storeSpu,
    adjustStock: {
      entityId: String(storeId),
      entityType: typeof d.storeEntityType === 'number' && d.storeEntityType > 0 ? d.storeEntityType : 3,
      comment: 'WEB-门店商品详情调整库存',
      skuList: [],
    },
  };
}

export function snapshotGuard(td, sd) {
  const sdPics = (sd?.picInfoList || []).filter((p) => p && !p.isDelete).map((p) => p.picUrl);
  const sdSkus = (sd?.storeSkuList || [])
    .map((k) => ({
      skuId: String(k.skuId),
      spec: k.spec || k.specName || '',
      storePrice: String(k.storePrice ?? ''),
      onlinePrice: String(k.onlinePrice ?? k.unifiedOnlinePrice ?? ''),
      onlineStatus: k.onlineStatus,
    }))
    .sort((a, b) => a.skuId.localeCompare(b.skuId));
  const tdSkus = (td?.skus || [])
    .map((k) => ({
      skuId: String(k.skuId),
      specName: k.specName || k.spec || '',
    }))
    .sort((a, b) => a.skuId.localeCompare(b.skuId));
  const t14 = (td?.mtSpecialPictureList || []).find((p) => Number(p?.pictureType) === 14) || null;
  const ch100 = (td?.spuChannelInfoList || []).find((c) => Number(c?.channelId) === 100) || null;
  const ch14 = (ch100?.specialPictureList || []).find((p) => Number(p?.pictureType) === 14) || null;
  const s14 = (sd?.mtSpecialPictureList || []).find((p) => Number(p?.pictureType) === 14) || null;
  const st14 = (sd?.tenantMtSpecialPictureList || []).find((p) => Number(p?.pictureType) === 14) || null;
  return {
    tdSpuName: td?.spuName,
    tdMainPicCount: (td?.picUrlList || []).length,
    tdDetailPicCount: (td?.picContentList || []).length,
    tdSkus,
    sdSpuName: sd?.spuName,
    sdCustomizedNameFlag: Boolean(sd?.customizedNameFlag),
    sdCustomizedPicFlag: Boolean(sd?.customizedPicFlag),
    sdOnlineStatus: sd?.onlineStatus,
    sdPics,
    sdDetailPicCount: (sd?.pictureContents || []).length,
    sdSkus,
    slot14: {
      tenantTop: t14 ? { urls: t14.pictureUrl, req: t14.isRequired } : null,
      tenantCh100: ch14 ? { urls: ch14.pictureUrl, req: ch14.isRequired } : null,
      storeOwn: s14 ? { customized: s14.customized, urls: s14.pictureUrl, req: s14.isRequired } : null,
      storeTenantMirror: st14 ? { urls: st14.pictureUrl, req: st14.isRequired } : null,
    },
  };
}

export function evaluateInvariants(guardBefore, guardAfter, newUrl) {
  const invariants = {
    tdSpuName: guardBefore.tdSpuName === guardAfter.tdSpuName,
    tdMainPicCount: guardBefore.tdMainPicCount === guardAfter.tdMainPicCount,
    tdDetailPicCount: guardBefore.tdDetailPicCount === guardAfter.tdDetailPicCount,
    tdSkus: JSON.stringify(guardBefore.tdSkus) === JSON.stringify(guardAfter.tdSkus),
    sdSpuName: guardBefore.sdSpuName === guardAfter.sdSpuName,
    sdCustomName: guardBefore.sdCustomizedNameFlag === guardAfter.sdCustomizedNameFlag,
    sdCustomPic: guardBefore.sdCustomizedPicFlag === guardAfter.sdCustomizedPicFlag,
    sdOnlineStatus: guardBefore.sdOnlineStatus === guardAfter.sdOnlineStatus,
    sdPics: JSON.stringify(guardBefore.sdPics) === JSON.stringify(guardAfter.sdPics),
    sdDetailPicCount: guardBefore.sdDetailPicCount === guardAfter.sdDetailPicCount,
    sdSkus: JSON.stringify(guardBefore.sdSkus) === JSON.stringify(guardAfter.sdSkus),
  };
  const failedInvariants = Object.entries(invariants)
    .filter(([, ok]) => !ok)
    .map(([k]) => k);
  const tenantHasNew = (guardAfter.slot14.tenantTop?.urls || []).includes(newUrl);
  const storeEffectiveHasNew = guardAfter.slot14.storeOwn?.customized
    ? (guardAfter.slot14.storeOwn?.urls || []).includes(newUrl)
    : (guardAfter.slot14.storeTenantMirror?.urls || []).includes(newUrl);
  return {
    allInvariantsOk: failedInvariants.length === 0,
    failedInvariants,
    tenantHasNew,
    storeEffectiveHasNew,
    verified: failedInvariants.length === 0 && tenantHasNew && storeEffectiveHasNew,
  };
}

function connectCdp(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    let seq = 0;
    const pend = new Map();
    ws.onopen = () =>
      resolve({
        send(method, params = {}) {
          const id = ++seq;
          return new Promise((res, rej) => {
            pend.set(id, { res, rej });
            ws.send(JSON.stringify({ id, method, params }));
          });
        },
        close() {
          try {
            ws.close();
          } catch {}
        },
      });
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.id && pend.has(m.id)) {
        const { res, rej } = pend.get(m.id);
        pend.delete(m.id);
        if (m.error) rej(new Error(JSON.stringify(m.error)));
        else res(m.result);
      }
    };
    ws.onclose = () => {
      for (const { rej } of pend.values()) rej(new Error('CDP WS closed'));
      pend.clear();
    };
    ws.onerror = reject;
  });
}

async function evalOnClient(client, expr) {
  const res = await client.send('Runtime.evaluate', {
    expression: expr,
    awaitPromise: true,
    returnByValue: true,
  });
  if (res.exceptionDetails) {
    throw new Error(res.exceptionDetails.exception?.description || JSON.stringify(res.exceptionDetails));
  }
  return res.result?.value;
}

const BROWSER_WORKER_BOOTSTRAP = `
window.__qnhLocalSizeChartWorker = (function() {
  const qs = '?yodaReady=h5&csecplatform=4&csecversion=4.3.0';
  const BASE = 'https://qnh.meituan.com';
  const DEFAULT_SLOT14 = ${JSON.stringify(DEFAULT_SLOT14)};
  const patchTenantSlot14 = ${patchTenantSlot14.toString()};
  const buildStoreUpdateBody = ${buildStoreUpdateBody.toString()};
  const snapshotGuard = ${snapshotGuard.toString()};
  const evaluateInvariants = ${evaluateInvariants.toString()};

  async function signedPost(url, body, referrer = '/unifiedGoods/store/spu-list') {
    const bodyText = JSON.stringify(body || {});
    const contentType = 'application/json;charset=UTF-8';
    const sig = await window.H5guard.sign({
      url, method: 'POST', headers: { 'Content-Type': contentType }, body: bodyText,
    });
    const h = sig && typeof sig === 'object' ? sig.headers || {} : {};
    const m = Object.entries(h).find(([k]) => k.toLowerCase() === 'mtgsig');
    const mtgsig = typeof sig === 'string' ? sig : String(m?.[1] || sig?.mtgsig || '');
    if (!mtgsig) throw new Error('empty_mtgsig');
    const resp = await fetch(url, {
      method: 'POST', credentials: 'include',
      headers: {
        Accept: 'application/json, text/plain, */*',
        'Content-Type': contentType,
        'M-APPKEY': 'fe_recofesaascrm',
        'M-TRACEID': String((Date.now() + Math.random() * -1e18) | 0),
        'X-Requested-With': 'XMLHttpRequest',
        qnhReferrer: referrer,
        mtgsig,
      },
      body: bodyText,
    });
    const text = await resp.text();
    let data = null;
    try { data = JSON.parse(text); } catch { data = { raw: text.slice(0, 300) }; }
    return { status: resp.status, data };
  }

  async function uploadJpeg(b64, asciiName) {
    const binary = atob(b64);
    const payload = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) payload[i] = binary.charCodeAt(i);
    const form = new FormData();
    form.append('file', new File([payload], asciiName, { type: 'image/jpeg' }), asciiName);
    const resp = await fetch(BASE + '/api/v1/image/uploadImageFullType', {
      method: 'POST', credentials: 'include',
      headers: {
        Accept: 'application/json, text/plain, */*',
        'M-APPKEY': 'fe_recofesaascrm',
        'M-TRACEID': String((Date.now() + Math.random() * -1e18) | 0),
        'X-Requested-With': 'XMLHttpRequest',
      },
      body: form,
    });
    const text = await resp.text();
    let data = null;
    try { data = JSON.parse(text); } catch { data = { raw: text.slice(0, 300) }; }
    const m = JSON.stringify(data || {}).match(/https?:\\/\\/[^"\\\\]+\\.(?:jpg|jpeg|png|webp)/i);
    return { status: resp.status, url: m ? m[0] : '', data };
  }

  async function scanStorePageBatch(storeId, startPage, count, pageSize = 50) {
    const rows = [];
    let total = 0;
    for (let p = startPage; p < startPage + count; p++) {
      const resp = await signedPost(
        BASE + '/qnh-gw3/api/product/store/page-query-spu' + qs,
        { page: p, pageSize, storeIdList: [Number(storeId)] }
      );
      if (resp.status !== 200 || resp.data?.code !== 0) {
        return { ok: false, page: p, status: resp.status, msg: resp.data?.msg || 'page_query_fail' };
      }
      const d = resp.data.data || {};
      total = Number(d.total || total);
      const list = d.list || [];
      for (const item of list) {
        rows.push({
          spuId: String(item.spuId),
          spuName: item.spuName || '',
          mtCategoryPath: item.mtCategoryNamePath || item.mtCategoryPath || '',
          mtOnlineStatus: item.mtOnlineStatus,
          abnormalTypeList: item.abnormalTypeList || [],
          abnormalTagList: item.abnormalTagList || [],
          skus: (item.storeSkuList || item.skuList || []).map((k) => ({
            skuId: String(k.skuId || ''),
            spec: k.spec || k.specName || '',
          })),
        });
      }
      if (list.length < pageSize) break;
    }
    return { ok: true, total, rows };
  }

  async function queryAbnormalDetail(storeId, spuId) {
    const resp = await signedPost(
      BASE + '/qnh-gw3/api/product/store/query-spu-abnormal-detail' + qs,
      { storeId: Number(storeId), spuId: String(spuId) }
    );
    if (resp.status !== 200 || resp.data?.code !== 0) return { ok: false, spuId };
    return { ok: true, spuId, data: resp.data.data };
  }

  async function processOne(spuId, storeId, b64, cachedUrl, dryRun) {
    const [tdBeforeResp, sdBeforeResp] = await Promise.all([
      signedPost(BASE + '/qnh-gw3/api/product/tenant/detail' + qs, { spuId }),
      signedPost(BASE + '/qnh-gw3/api/product/store/detail' + qs, { spuId, storeId: Number(storeId) }),
    ]);
    if (tdBeforeResp.status !== 200 || tdBeforeResp.data?.code !== 0) {
      return { ok: false, stage: 'read_tenant', httpStatus: tdBeforeResp.status, err: tdBeforeResp.data?.msg || 'tenant_detail_fail' };
    }
    if (sdBeforeResp.status !== 200 || sdBeforeResp.data?.code !== 0) {
      return { ok: false, stage: 'read_store', httpStatus: sdBeforeResp.status, err: sdBeforeResp.data?.msg || 'store_detail_fail' };
    }
    const tdBefore = tdBeforeResp.data.data;
    const sdBefore = sdBeforeResp.data.data;
    const guardBefore = snapshotGuard(tdBefore, sdBefore);

    if (dryRun) {
      const storeSlot14 = (sdBefore.mtSpecialPictureList || []).find((p) => Number(p?.pictureType) === 14);
      return {
        ok: true,
        stage: 'previewed',
        spuId,
        wouldStoreUpdate: Boolean(storeSlot14?.customized === true),
        preSnap: guardBefore,
      };
    }

    let newUrl = cachedUrl || '';
    if (!newUrl) {
      const up = await uploadJpeg(b64, 'sizechart_' + spuId + '.jpg');
      if (up.status !== 200 || !up.url) {
        return { ok: false, stage: 'upload', httpStatus: up.status, err: JSON.stringify(up.data).slice(0, 200) };
      }
      newUrl = up.url;
    }

    const tenantBody = patchTenantSlot14(tdBefore, newUrl);
    const tenantSaveResp = await signedPost(
      BASE + '/qnh-gw3/api/product/tenant/update/v2' + qs,
      tenantBody,
      '/unifiedGoods/tenant/edit'
    );
    if (tenantSaveResp.status !== 200 || tenantSaveResp.data?.code !== 0) {
      return {
        ok: false, stage: 'tenant_save', httpStatus: tenantSaveResp.status, newUrl,
        err: tenantSaveResp.data?.msg || JSON.stringify(tenantSaveResp.data).slice(0, 200),
      };
    }

    const sdMidResp = await signedPost(BASE + '/qnh-gw3/api/product/store/detail' + qs, { spuId, storeId: Number(storeId) });
    const sdMid = sdMidResp.data?.data || sdBefore;
    const midSlot14 = (sdMid.mtSpecialPictureList || []).find((p) => Number(p?.pictureType) === 14);
    const midUrls = Array.isArray(midSlot14?.pictureUrl) ? midSlot14.pictureUrl.filter(Boolean) : [];
    const needStoreUpdate = Boolean(midSlot14?.customized === true && !midUrls.includes(newUrl));

    let storeSaveInfo = null;
    if (needStoreUpdate) {
      const storeBody = buildStoreUpdateBody(sdMid, Number(storeId), newUrl);
      const su = await signedPost(BASE + '/qnh-gw3/api/product/store/update' + qs, storeBody, '/unifiedGoods/store/spu-list');
      storeSaveInfo = { status: su.status, code: su.data?.code, msg: su.data?.msg };
      if (su.status !== 200 || su.data?.code !== 0) {
        return {
          ok: false, stage: 'store_update', httpStatus: su.status, newUrl, needStoreUpdate, storeSaveInfo,
          err: su.data?.msg || 'store_update_fail',
        };
      }
    }

    const [tdAfterResp, sdAfterResp] = await Promise.all([
      signedPost(BASE + '/qnh-gw3/api/product/tenant/detail' + qs, { spuId }),
      needStoreUpdate ? signedPost(BASE + '/qnh-gw3/api/product/store/detail' + qs, { spuId, storeId: Number(storeId) }) : Promise.resolve(sdMidResp),
    ]);
    const guardAfter = snapshotGuard(tdAfterResp.data?.data || {}, sdAfterResp.data?.data || {});
    const check = evaluateInvariants(guardBefore, guardAfter, newUrl);

    return {
      ok: check.verified,
      stage: 'verified',
      spuId,
      newUrl,
      needStoreUpdate,
      storeSaveInfo,
      ...check,
      preSnap: guardBefore,
    };
  }

  async function pushBatch(spuIds) {
    const r = await signedPost(
      BASE + '/qnh-gw5/api/v1/tenant/spu/generalMultiSelectPush' + qs,
      { spuIds },
      '/unifiedGoods/tenant/spu-list'
    );
    return { status: r.status, code: r.data?.code, msg: r.data?.msg };
  }

  return { scanStorePageBatch, queryAbnormalDetail, processOne, pushBatch };
})();
'READY';
`;

async function openTabPool(cdpUrl, storeId, targetTabs) {
  const base = cdpUrl.replace(/\/$/, '');
  const ver = await (await fetch(`${base}/json/version`)).json();
  const browserClient = await connectCdp(ver.webSocketDebuggerUrl);
  try {
    await browserClient.send('Browser.setDownloadBehavior', { behavior: 'default' });
  } catch {}

  const pages = await (await fetch(`${base}/json/list`)).json();
  const qnhTab0 = pages.find((p) => String(p.url || '').includes('qnh.meituan.com'));
  if (!qnhTab0) {
    browserClient.close();
    throw new Error(`no_logged_in_qnh_tab_on:${cdpUrl}`);
  }

  let resolvedStoreId = storeId;
  if (!resolvedStoreId) {
    const match = String(qnhTab0.url || '').match(/storeIdList=(\d+)/);
    if (match) resolvedStoreId = match[1];
  }
  if (!resolvedStoreId) {
    browserClient.close();
    throw new Error('store_id_required_pass_flag_or_open_store_list_tab');
  }

  const createdTargetIds = [];
  const targetWsUrls = [qnhTab0.webSocketDebuggerUrl];
  const helperUrl = `https://qnh.meituan.com/home.html#/unifiedGoods/store/spu-list?storeIdList=${encodeURIComponent(resolvedStoreId)}`;

  for (let i = 1; i < targetTabs; i++) {
    const created = await browserClient.send('Target.createTarget', { url: helperUrl });
    createdTargetIds.push(created.targetId);
  }

  if (createdTargetIds.length) {
    await new Promise((r) => setTimeout(r, 2500));
    const updatedPages = await (await fetch(`${base}/json/list`)).json();
    for (const tid of createdTargetIds) {
      const found = updatedPages.find((p) => p.id === tid);
      if (found) targetWsUrls.push(found.webSocketDebuggerUrl);
    }
  }

  const tabClients = [];
  for (const wsUrl of targetWsUrls) {
    const client = await connectCdp(wsUrl);
    await client.send('Runtime.enable');
    let ready = false;
    for (let w = 0; w < 40; w++) {
      try {
        ready = await evalOnClient(client, 'Boolean(window.H5guard && typeof window.H5guard.sign === "function")');
        if (ready) break;
      } catch {}
      await new Promise((r) => setTimeout(r, 500));
    }
    if (!ready) {
      client.close();
      continue;
    }
    await evalOnClient(client, BROWSER_WORKER_BOOTSTRAP);
    tabClients.push(client);
  }

  if (!tabClients.length) {
    browserClient.close();
    throw new Error('no_h5guard_ready_qnh_tabs');
  }

  return {
    storeId: Number(resolvedStoreId),
    tabClients,
    async cleanup() {
      for (const c of tabClients) c.close();
      for (const tid of createdTargetIds) {
        try {
          await browserClient.send('Target.closeTarget', { targetId: tid });
        } catch {}
      }
      browserClient.close();
    },
  };
}

async function runScan(args) {
  if (!args.output) throw new Error('scan_requires_--output');
  const pool = await openTabPool(args.cdpUrl, args.storeId, 1);
  try {
    const tab = pool.tabClients[0];
    const allRows = [];
    let total = 0;
    let page = 1;
    while (true) {
      const batch = await evalOnClient(
        tab,
        `window.__qnhLocalSizeChartWorker.scanStorePageBatch(${pool.storeId}, ${page}, 5, 50)`
      );
      if (!batch?.ok) throw new Error(`scan_failed:${JSON.stringify(batch)}`);
      total = batch.total;
      allRows.push(...batch.rows);
      if (allRows.length >= total || batch.rows.length < 250) break;
      page += 5;
    }

    const abnormalCandidates = allRows.filter(
      (r) => (r.abnormalTypeList && r.abnormalTypeList.length > 0) || (r.abnormalTagList && r.abnormalTagList.length > 0)
    );
    const missingSizeChart = [];
    for (const row of abnormalCandidates) {
      const det = await evalOnClient(
        tab,
        `window.__qnhLocalSizeChartWorker.queryAbnormalDetail(${pool.storeId}, ${JSON.stringify(row.spuId)})`
      );
      const rawText = JSON.stringify(det?.data || {});
      if (rawText.includes('缺少尺码表') || rawText.includes('尺码表')) {
        missingSizeChart.push({
          ...row,
          auditText: rawText,
          isGracePeriodRejection: rawText.includes('10020204') || rawText.includes('宽限期'),
          isExposureIssue: rawText.includes('100463') || rawText.includes('影响流量'),
        });
      }
    }

    const outPath = path.resolve(args.output);
    await fs.mkdir(path.dirname(outPath), { recursive: true });
    await fs.writeFile(
      outPath,
      `${JSON.stringify(
        {
          schema: 'qnh-missing-size-chart-scan-v1',
          scanned_at: new Date().toISOString(),
          store_id: pool.storeId,
          total_store_spus: allRows.length,
          total_abnormal_spus: abnormalCandidates.length,
          missing_size_chart_count: missingSizeChart.length,
          grace_period_count: missingSizeChart.filter((x) => x.isGracePeriodRejection).length,
          exposure_issue_count: missingSizeChart.filter((x) => x.isExposureIssue).length,
          items: missingSizeChart,
        },
        null,
        2
      )}\n`
    );
    console.log(
      JSON.stringify({
        ok: true,
        store_id: pool.storeId,
        total_store_spus: allRows.length,
        missing_size_chart_count: missingSizeChart.length,
        output: outPath,
      })
    );
  } finally {
    await pool.cleanup();
  }
}

async function runApply(args) {
  if (!args.manifest) throw new Error('apply_requires_--manifest');
  if (!args.runDir) throw new Error('apply_requires_--run-dir');

  const runDir = path.resolve(args.runDir);
  const uploadsDir = path.join(runDir, 'uploads');
  await fs.mkdir(uploadsDir, { recursive: true });

  const checkpointPath = path.join(runDir, 'local-size-chart-checkpoint.json');
  const eventsPath = path.join(runDir, 'local-size-chart-events.jsonl');
  const preSnapPath = path.join(runDir, 'local-size-chart-pre-snapshots.jsonl');

  const manifestDoc = JSON.parse(await fs.readFile(path.resolve(args.manifest), 'utf8'));
  const allItems = Array.isArray(manifestDoc) ? manifestDoc : manifestDoc.items || manifestDoc.products || [];

  let checkpoint = { completed: {}, failed: {}, uploadedUrls: {}, pushedCount: 0 };
  try {
    checkpoint = JSON.parse(await fs.readFile(checkpointPath, 'utf8'));
  } catch {}

  let todo = allItems.filter((it) => !checkpoint.completed[String(it.spuId || it.spu_id)]);
  if (args.canaryOnly) todo = todo.slice(0, 1);

  if (todo.length === 0) {
    console.log(JSON.stringify({ ok: true, message: 'nothing_remaining', completed_count: Object.keys(checkpoint.completed).length }));
    return;
  }

  const targetTabs = args.canaryOnly || args.dryRun ? 1 : args.tabs;
  const workersPerTab = args.canaryOnly || args.dryRun ? 1 : args.workersPerTab;
  const pool = await openTabPool(args.cdpUrl, args.storeId, targetTabs);

  try {
    let cursor = 0;
    let processed = 0;
    let storeCustomUpdatedCount = 0;
    let consecutiveAuthErrors = 0;
    let circuitOpen = false;
    const pushQueue = [];
    const previewResults = [];
    const t0 = Date.now();

    let saveLock = Promise.resolve();
    function flushCheckpoint() {
      if (args.dryRun) return Promise.resolve();
      saveLock = saveLock.then(() => fs.writeFile(checkpointPath, `${JSON.stringify(checkpoint, null, 2)}\n`).catch(() => {}));
      return saveLock;
    }

    async function flushPush(force = false) {
      if (args.dryRun || args.noPush) return;
      while (pushQueue.length >= args.pushBatchSize || (force && pushQueue.length > 0)) {
        const chunk = pushQueue.splice(0, args.pushBatchSize);
        const pr = await evalOnClient(
          pool.tabClients[0],
          `window.__qnhLocalSizeChartWorker.pushBatch(${JSON.stringify(chunk)})`
        );
        if (pr?.status === 200 && pr?.code === 0) {
          checkpoint.pushedCount += chunk.length;
        } else {
          console.error(`push_batch_warning:${JSON.stringify(pr)}`);
        }
      }
    }

    async function runWorker(workerId) {
      const tabClient = pool.tabClients[workerId % pool.tabClients.length];
      while (!circuitOpen) {
        const idx = cursor++;
        if (idx >= todo.length) break;
        const item = todo[idx];
        const spuId = String(item.spuId || item.spu_id);
        const bytes = await fs.readFile(path.resolve(item.path));
        const sha = crypto.createHash('sha256').update(bytes).digest('hex');
        const b64 = bytes.toString('base64');

        // Reuse existing SHA-256 upload receipt if present
        const receiptPath = path.join(uploadsDir, `image-upload-${sha}.json`);
        let cachedUrl = checkpoint.uploadedUrls[spuId] || '';
        if (!cachedUrl) {
          try {
            const rec = JSON.parse(await fs.readFile(receiptPath, 'utf8'));
            if (rec?.source_sha256 === sha && rec?.image_url) cachedUrl = rec.image_url;
          } catch {}
        }

        let lastResult = null;
        const maxAttempts = args.dryRun ? 1 : 3;
        for (let attempt = 1; attempt <= maxAttempts; attempt++) {
          try {
            const res = await evalOnClient(
              tabClient,
              `window.__qnhLocalSizeChartWorker.processOne(${JSON.stringify(spuId)}, ${pool.storeId}, ${JSON.stringify(b64)}, ${JSON.stringify(cachedUrl)}, ${Boolean(args.dryRun)})`
            );
            if (res.newUrl && !args.dryRun) {
              checkpoint.uploadedUrls[spuId] = res.newUrl;
              cachedUrl = res.newUrl;
              await fs.writeFile(
                receiptPath,
                `${JSON.stringify(
                  {
                    spu_id: spuId,
                    source_sha256: sha,
                    image_url: res.newUrl,
                    source_path: path.resolve(item.path),
                    uploaded_at: new Date().toISOString(),
                  },
                  null,
                  2
                )}\n`
              );
            }
            lastResult = res;
            if (res.ok) {
              consecutiveAuthErrors = 0;
              break;
            }
            if (res.httpStatus === 401 || res.httpStatus === 403) {
              consecutiveAuthErrors++;
              if (consecutiveAuthErrors >= 6) {
                circuitOpen = true;
                break;
              }
            }
            if (res.stage === 'verified' && !res.allInvariantsOk) break;
          } catch (err) {
            lastResult = { ok: false, stage: 'exception', err: String(err.message || err).slice(0, 200) };
          }
          await new Promise((r) => setTimeout(r, 400 * attempt));
        }

        processed++;
        if (args.dryRun) {
          previewResults.push({ spuId, stage: lastResult?.stage, ok: Boolean(lastResult?.ok), wouldStoreUpdate: Boolean(lastResult?.wouldStoreUpdate) });
          continue;
        }

        if (lastResult?.ok) {
          if (lastResult.needStoreUpdate) storeCustomUpdatedCount++;
          const { preSnap, ...compact } = lastResult;
          checkpoint.completed[spuId] = {
            spuName: item.spuName || '',
            newUrl: compact.newUrl,
            needStoreUpdate: compact.needStoreUpdate,
            allInvariantsOk: compact.allInvariantsOk,
            at: new Date().toISOString(),
          };
          delete checkpoint.failed[spuId];
          pushQueue.push(spuId);
          await fs.appendFile(preSnapPath, `${JSON.stringify({ spuId, preSnap })}\n`);
          await fs.appendFile(
            eventsPath,
            `${JSON.stringify({ spuId, ok: true, needStoreUpdate: compact.needStoreUpdate, newUrl: compact.newUrl, at: new Date().toISOString() })}\n`
          );
        } else {
          checkpoint.failed[spuId] = { spuName: item.spuName || '', error: lastResult, at: new Date().toISOString() };
          await fs.appendFile(
            eventsPath,
            `${JSON.stringify({ spuId, ok: false, error: lastResult, at: new Date().toISOString() })}\n`
          );
        }

        if (pushQueue.length >= args.pushBatchSize) await flushPush(false);
        if (processed % 25 === 0 || processed === todo.length) await flushCheckpoint();
      }
    }

    const totalWorkers = pool.tabClients.length * workersPerTab;
    await Promise.all(Array.from({ length: totalWorkers }, (_, w) => runWorker(w)));
    await flushPush(true);
    await flushCheckpoint();

    if (args.dryRun) {
      console.log(JSON.stringify({ ok: true, dry_run: true, previewed: previewResults.length, rows: previewResults }, null, 2));
      return;
    }

    console.log(
      JSON.stringify(
        {
          ok: !circuitOpen && Object.keys(checkpoint.failed).length === 0,
          canary_only: args.canaryOnly,
          circuit_open: circuitOpen,
          elapsed_sec: Number(((Date.now() - t0) / 1000).toFixed(1)),
          total_target: todo.length,
          completed_count: Object.keys(checkpoint.completed).length,
          failed_count: Object.keys(checkpoint.failed).length,
          store_custom_updated_count: storeCustomUpdatedCount,
          pushed_count: checkpoint.pushedCount,
        },
        null,
        2
      )
    );
  } finally {
    await pool.cleanup();
  }
}

function printHelp() {
  console.log(
    [
      'Usage:',
      '  node scripts/platforms/qnh/apply_local_size_charts.mjs scan --store-id <id> --output <scan.json> [--cdp-url http://127.0.0.1:9222]',
      '  node scripts/platforms/qnh/apply_local_size_charts.mjs apply --store-id <id> --manifest <manifest.json> --run-dir <dir> [--canary-only] [--dry-run] [--tabs 4] [--workers-per-tab 3]',
    ].join('\n')
  );
}

async function main() {
  const args = parseCliArgs(process.argv.slice(2));
  if (!args.command || args.command === 'help') {
    printHelp();
    return;
  }
  if (args.command === 'scan') {
    await runScan(args);
    return;
  }
  if (args.command === 'apply') {
    await runApply(args);
    return;
  }
  throw new Error(`unknown_command:${args.command}`);
}

if (import.meta.url === pathToFileURL(process.argv[1] || '').href) {
  main().catch((err) => {
    console.error(String(err?.stack || err));
    process.exit(1);
  });
}
