#!/usr/bin/env node
/**
 * Meituan V2 (`detail-v2/editNew`, `sourceId=4`) Fast Deep Scanner & Pre-Flight Engine (v1.10.1).
 *
 * Replaces the deprecated Windows `&oldVersion=true` runner with the cross-platform, focus-safe
 * V2 runtime scanner that reads complete per-SPU core facts in ~1.5s/item:
 *   - Discovers `wmPoiId`, home quality overview, `effectType=1/5/6` (无法售卖), `effectType=2` (影响流量),
 *     `tabType=1` (可使用推荐), and `effectType=7` (审核中) from the active `manager/home` iframe without navigating it.
 *   - Opens focus-safe silent `background: true` V2 tabs (`Target.createTarget`) and recycles them every 6 items
 *     so Chrome never throttles or freezes background workers; closes ONLY self-created tabs in `finally {}`.
 *   - Extracts full V2 core state per SPU: `errC1` (红字必改错误), `sellRisks` (下架风险), `exploreTips` (提升建议),
 *     `suggestCategory` & `suggestCatAttr` (类目属性 → 使用全部推荐), unmigrated `vt=10` `originValue`,
 *     missing `picRequired: true` CPV slots, `auditRejectDetails`, `productTextDesc`, and SKU price/stock invariants.
 *
 * Usage:
 *   node fast_runner.mjs --cdp-url http://127.0.0.1:9222 --mode overview
 *   node fast_runner.mjs --cdp-url http://127.0.0.1:9222 --mode scan --out /tmp/v2_scan.json [--frozen-cohort cohort.json] [--limit 50]
 */
import fs from 'node:fs/promises';
import { realpathSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { buildV2EditUrl } from './engine.mjs';
import { shouldContinueQualityListPagination } from './v19_guards.mjs';

class CdpClient {
  constructor(wsUrl) { this.wsUrl = wsUrl; this.id = 0; this.pending = new Map(); }
  async connect() {
    this.ws = new WebSocket(this.wsUrl);
    await new Promise((res, rej) => {
      this.ws.addEventListener('open', res, { once: true });
      this.ws.addEventListener('error', rej, { once: true });
    });
    this.ws.addEventListener('message', (ev) => {
      const m = JSON.parse(ev.data);
      if (m.id && this.pending.has(m.id)) {
        const p = this.pending.get(m.id);
        this.pending.delete(m.id);
        m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result);
      }
    });
  }
  send(method, params = {}, timeoutMs = 45000) {
    const id = ++this.id;
    return new Promise((res, rej) => {
      const t = setTimeout(() => { this.pending.delete(id); rej(new Error('timeout:' + method)); }, timeoutMs);
      this.pending.set(id, { res: v => { clearTimeout(t); res(v); }, rej: e => { clearTimeout(t); rej(e); } });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async evalFn(fn, arg, timeoutMs = 35000) {
    const r = await this.send('Runtime.evaluate', {
      expression: `(${fn.toString()})(${JSON.stringify(arg)})`,
      returnByValue: true,
      awaitPromise: true,
    }, timeoutMs);
    if (r.exceptionDetails) throw new Error('eval_err:' + JSON.stringify(r.exceptionDetails));
    return r.result?.value;
  }
  close() { try { this.ws?.close(); } catch {} }
}

export async function readLiveStoreOverview(cdpUrl = 'http://127.0.0.1:9222') {
  const tabs = await (await fetch(`${cdpUrl}/json/list`)).json();
  const mtTab = tabs.find(t => t.type === 'page' && ((t.url || '').includes('manager/home') || (t.url || '').includes('optimizeList')));
  if (!mtTab) throw new Error(`No Meituan manager/home or optimizeList tab found on ${cdpUrl}`);
  const cm = new CdpClient(mtTab.webSocketDebuggerUrl);
  await cm.connect();
  try {
    return await cm.evalFn(async ({ paginationSource }) => {
      const shouldCont = new Function('return ' + paginationSource)();
      const wins = [window];
      for (const f of Array.from(document.querySelectorAll('iframe'))) {
        try { if (f.contentWindow) wins.push(f.contentWindow); } catch {}
      }
      const w = wins.find(win => {
        try { return Array.isArray(win.webpackChunkmrn_product_pc) && win.webpackChunkmrn_product_pc.length > 0; } catch { return false; }
      });
      if (!w) throw new Error('webpackChunkmrn_product_pc_not_found');
      let r;
      w.webpackChunkmrn_product_pc.push([[Math.floor(Math.random() * 1e9)], {}, x => { r = x; }]);
      const api = r(69282);
      const pickPoiId = () => {
        const candidates = [
          new URL(w.location.href).searchParams.get('wmPoiId'),
          (String(w.location.href).match(/wmPoiId=(\d+)/) || [])[1],
          (String(window.location.href).match(/wmPoiId=(\d+)/) || [])[1],
          (String(w.document?.cookie || '').match(/(?:^|;\s*)wmPoiId=(\d+)/) || [])[1],
          (String(document.cookie || '').match(/(?:^|;\s*)wmPoiId=(\d+)/) || [])[1],
          w.sessionStorage?.getItem('lastWmPoiId'),
          sessionStorage.getItem('lastWmPoiId'),
        ];
        for (const c of candidates) {
          const s = String(c || '').trim();
          if (/^\d{5,20}$/.test(s)) return s;
        }
        try {
          const p = String(r(47140)?.getPoiId?.() || '').trim();
          if (/^\d{5,20}$/.test(p)) return p;
        } catch {}
        return '';
      };
      const wmPoiId = pickPoiId();
      if (!wmPoiId) throw new Error('wmPoiId_not_found_in_url_cookie_or_session');
      const fetchAll = async (effectType, tabType = 0, pageSize = 100) => {
        const all = [];
        for (let pageNum = 1; pageNum <= 40; pageNum++) {
          const res = await api.fetchList({ wmPoiId, effectType, tabType, needAudit: true, pageNum, pageSize, searchWord: '' });
          const spus = res?.spus || [];
          all.push(...spus);
          if (!shouldCont(spus.length, pageNum, pageSize, res?.totalCount || 0)) break;
        }
        return all;
      };
      try {
        const home = await api.fetchHomePage({ wmPoiId });
        const [et1, et5, et6, et2, et2Rec, et7] = await Promise.all([
          fetchAll(1), fetchAll(5), fetchAll(6), fetchAll(2, 0), fetchAll(2, 1, 50), fetchAll(7),
        ]);
        return { wmPoiId, home, et1, et5, et6, et2, et2Rec, et7 };
      } catch (err) {
        const code = Number(err?.code || 0);
        const message = String(err?.message || err || '');
        if (code === 1001 || /重新登录|未登录/.test(message)) {
          return { sessionExpired: true, code: code || 1001, message: message || '连接出现异常，请重新登录', wmPoiId, et1: [], et5: [], et6: [], et2: [], et2Rec: [], et7: [] };
        }
        throw new Error(`readLiveStoreOverview_failed:${code}:${message}`);
      }
    }, { paginationSource: shouldContinueQualityListPagination.toString() });
  } finally {
    cm.close();
  }
}

const browserV2ScanOneFn = async ({ sid, wmPoiId }) => {
  let r;
  window.webpackChunkpackage_detail_v2.push([[Math.floor(Math.random() * 1e9)], {}, x => { r = x; }]);
  const getConfig = r(45082).zj, ni = r(61417), ei = r(92260), dr = r(60011), valStore = r(62428), formStore = r(19181);
  const sugMod = r(33046), qStore = r(88696), auditStore = r(35312), constMod = r(3066);

  history.replaceState(null, '', `/reuse/sc/product/page/detail-v2/editNew?spuId=${sid}&wmPoiId=${wmPoiId}&sellerCenter=%7B%22editSource%22%3A8%7D&hasPostMessage=true&routerTagId=20&sourceId=4`);
  valStore._w();
  qStore.P.getState().resetQualityInfo();
  sugMod.y0();
  const session = ei.lS(); ei.Ed(); ei.Q5();
  await ni.D({ isProductPageEdit: true, getConfig, session });
  await dr.Y$();
  const st = formStore.E.getState();

  await Promise.all([
    sugMod.hn.getState().triggerAllSuggest({}).catch(() => {}),
    qStore.P.getState().triggerQualityScoreCheck(st, constMod._u).catch(() => ({})),
  ]);

  const fq = qStore.P.getState().fieldQualityInfo || {};
  const sellRisks = [], exploreTips = [];
  for (const [field, info] of Object.entries(fq)) {
    for (const s of (info?.sellInfo || [])) {
      sellRisks.push({ field, title: s.problemTitle || '', msgs: (s.problemList || []).map(p => p.name || p.tips || '').filter(Boolean) });
    }
    for (const e of (info?.exploreInfo || [])) {
      exploreTips.push({ field, title: e.problemTitle || '', msgs: (e.problemList || []).map(p => p.name || p.tips || '').filter(Boolean) });
    }
  }

  const unmigratedOriginAttrs = [];
  const missingRequiredAttrs = [];
  for (const a of (st.normalAttributes || [])) {
    const ve = st.normalAttributesValueMap?.[a.id] || {};
    const sel = (ve.options || []).filter(o => o?.selected);
    if (ve.originValue && !sel.length) unmigratedOriginAttrs.push({ id: a.id, name: a.name, originValue: ve.originValue, valueType: a.valueType });
    if (a.required && !sel.length) missingRequiredAttrs.push({ id: a.id, name: a.name, valueType: a.valueType });
  }

  const missingRequiredCpvs = [];
  for (const [k, v] of Object.entries(st.cpvGuidePicMap || {})) {
    if (v?.picRequired && !(v.urlList || []).length) {
      missingRequiredCpvs.push({ imgType: Number(k), imgTitle: v.imgTitle });
    }
  }

  const au = auditStore.n_.getState();
  return {
    sid: String(sid),
    name: st.name || st.productName || '',
    categoryId: st.category?.id ?? st.categoryId,
    categoryPath: st.category?.namePath || [],
    errC1: valStore.C1() || [],
    sellRisks,
    exploreTips,
    unmigratedOriginAttrs,
    missingRequiredAttrs,
    missingRequiredCpvs,
    suggestCategory: sugMod.gD.getState().category || null,
    suggestCatAttr: sugMod.gD.getState().categoryAttr || [],
    auditStatus: au.auditStatus,
    auditRejectDetails: au.auditRejectDetails || null,
    hasProductTextDesc: Boolean((st.productTextDesc || '').trim()),
    skuCount: (st.skuList || []).length,
  };
};

async function runCli() {
  const flag = (k, def = '') => {
    const idx = process.argv.indexOf(k);
    return idx >= 0 ? process.argv[idx + 1] : def;
  };
  if (process.argv.includes('--help')) {
    console.log('Usage: node fast_runner.mjs [--cdp-url http://127.0.0.1:9222] [--mode overview|scan] [--out scan.json] [--frozen-cohort cohort.json] [--limit 50]');
    return;
  }
  const cdpUrl = flag('--cdp-url', 'http://127.0.0.1:9222');
  const mode = flag('--mode', 'overview');
  const outFile = flag('--out', '');
  const cohortFile = flag('--frozen-cohort', '');
  const limit = Number(flag('--limit', '0'));

  const ov = await readLiveStoreOverview(cdpUrl);
  if (ov.sessionExpired) {
    console.log(JSON.stringify({
      ok: false,
      sessionExpired: true,
      errorCode: 'MEITUAN_SESSION_EXPIRED',
      wmPoiId: ov.wmPoiId,
      message: ov.message,
    }, null, 2));
    process.exit(2);
  }
  let frozenSet = null;
  if (cohortFile) {
    const raw = JSON.parse(await fs.readFile(path.resolve(cohortFile), 'utf8'));
    const list = Array.isArray(raw) ? raw : (raw.spus || raw.ids || raw.items || []);
    frozenSet = new Set(list.map(x => String(typeof x === 'object' ? (x.id ?? x.spuId ?? x.spu_id) : x)).filter(Boolean));
  }

  const summary = {
    ok: true,
    wmPoiId: ov.wmPoiId,
    cards: (ov.home?.qualityEffectItems || []).map(x => `${x.name}:${x.count}`),
    goodSpuCount: ov.home?.goodSpuCount,
    totalSpuCount: ov.home?.totalSpuCount,
    underAuditSpuCount: ov.home?.underAuditSpuCount,
    unavailableIdsCount: new Set([...ov.et1, ...ov.et5, ...ov.et6].map(s => String(s.id))).size,
    trafficImpactCount: ov.et2.length,
    step0AutoFixRecommendCount: ov.et2Rec.length,
    underReviewEt7Count: ov.et7.length,
  };

  if (mode === 'overview') {
    console.log(JSON.stringify(summary, null, 2));
    return;
  }

  const et7Set = new Set(ov.et7.map(s => String(s.id)));
  const candidates = [];
  const seen = new Set();
  for (const row of [...ov.et1, ...ov.et5, ...ov.et6, ...ov.et2]) {
    const sid = String(row.id);
    if (seen.has(sid)) continue;
    if (frozenSet && !frozenSet.has(sid)) continue;
    if (et7Set.has(sid)) continue;
    seen.add(sid);
    candidates.push(sid);
  }
  const targets = limit > 0 ? candidates.slice(0, limit) : candidates;

  const ver = await (await fetch(`${cdpUrl}/json/version`)).json();
  const bcdp = new CdpClient(ver.webSocketDebuggerUrl);
  await bcdp.connect();
  const scanned = [];
  let handle = null;
  let used = 0;

  const closeTab = async () => {
    if (handle) {
      handle.c.close();
      await bcdp.send('Target.closeTarget', { targetId: handle.targetId }).catch(() => {});
      handle = null;
      used = 0;
    }
  };

  try {
    for (const sid of targets) {
      if (!handle || used >= 6) {
        await closeTab();
        const { targetId } = await bcdp.send('Target.createTarget', {
          url: buildV2EditUrl(sid, ov.wmPoiId),
          background: true,
        }, 60000);
        await new Promise(r => setTimeout(r, 4000));
        const tabs = await (await fetch(`${cdpUrl}/json/list`)).json();
        const tab = tabs.find(t => t.id === targetId);
        const c = new CdpClient(tab.webSocketDebuggerUrl);
        await c.connect();
        for (let k = 0; k < 25; k++) {
          const ok = await c.evalFn(() => !!(window.webpackChunkpackage_detail_v2 && window.webpackChunkpackage_detail_v2.length > 0), {}, 10000).catch(() => false);
          if (ok) break;
          await new Promise(r => setTimeout(r, 400));
        }
        handle = { targetId, c };
      }
      const item = await handle.c.evalFn(browserV2ScanOneFn, { sid, wmPoiId: ov.wmPoiId }, 35000);
      used++;
      scanned.push(item);
    }
  } finally {
    await closeTab();
    bcdp.close();
  }

  const payload = { summary, scannedCount: scanned.length, scanned };
  if (outFile) await fs.writeFile(path.resolve(outFile), JSON.stringify(payload, null, 2));
  console.log(JSON.stringify({ ...summary, scannedCount: scanned.length, savedTo: outFile || null }, null, 2));
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  runCli().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
