#!/usr/bin/env node
/**
 * Meituan Flash-Buy Step 0: Batch Official "使用推荐" (AutoFix) Engine.
 *
 * Live-verified protocol (v1.9.0):
 *   1. Discovery MUST pass `tabType: 1` to `req(69282).fetchList({ effectType: 2, tabType: 1, needAudit: true, ... })`
 *      (and `req(69282).fetchProductStatistics({ effectType: 2 })` reports `tabCountList` -> `tabType: 1`).
 *      Without `tabType: 1`, `autoFixType` returns 0 and recommendation-eligible items are invisible.
 *   2. Execution MUST call `req(88988).submitAutoFix({ spuIds: chunk, activityId: 0 })`
 *      -> `POST /reuse/sc/product/retail/walle/w/autoFix` (with `M-Context: 商品管家` and comma-joined `spuIds`).
 *      Do NOT call deprecated `req(69282).submitAutoFix` (`/sg/product/pc/walle/w/autoFix`), which returns HTML/SERVER_BIZ_ERROR.
 *   3. Safety gates:
 *      - Only operate on items inside `frozenCohortIds` when provided (initial frozen cohort scope contract).
 *      - Skip items currently in `effectType=7` (under review).
 *      - Skip any recommendation proposing affirmative gift/giveaway attributes (Rule 35).
 */
import fs from 'node:fs/promises';
import { realpathSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

export function isGiftAffirmativeRecommendation(recommendItems = [], productName = '', options = {}) {
  const recJson = JSON.stringify(recommendItems || []);
  const directGift = /赠品|礼袋|礼盒|赠杯子|赠开瓶器|赠吸管|提供礼赠包装|赠餐具/.test(recJson)
    && !/无|不|普通|环保|非/.test(recJson);
  if (directGift) return true;
  // v1.9.6: when allowCategoryRecsWithFollowup is true, category recommendations into 鲜果切/果拼
  // are accepted via autoFix and immediately followed up by filling required attrs (leaving 赠餐具 blank).
  if (options.allowCategoryRecsWithFollowup) return false;
  // v1.9.1 guard: prevent moving whole fresh fruit into cut-fruit category unless follow-up attr fill is enabled
  const isWholeFruit = /整果|鲜果|现摘|梨子|火龙果|苹果|脐橙|蜜柚|猕猴桃/.test(String(productName || ''))
    && !/果切|果拼|果捞|切块|切好/.test(String(productName || ''));
  const movesToCutFruit = /果切|果拼|果捞/.test(recJson);
  return isWholeFruit && movesToCutFruit;
}

export function filterSafeRecommendationSpus(recList = [], options = {}) {
  const frozenSet = options.frozenCohortIds
    ? new Set([...options.frozenCohortIds].map(String))
    : null;
  const inReviewSet = new Set([...(options.inReviewIds || [])].map(String));
  const includeInReview = Boolean(options.includeInReview);
  const allowCategoryRecsWithFollowup = Boolean(options.allowCategoryRecsWithFollowup);

  const safeIds = [];
  const skippedOutOfCohort = [];
  const skippedInReview = [];
  const skippedGiftRisk = [];
  const skippedNotAutoFixable = [];
  const categoryFollowupIds = [];

  for (const row of recList || []) {
    const idStr = String(row?.id ?? row?.spuId ?? '');
    if (!idStr) continue;
    const af = Number(row?.autoFixType || 0);
    if (af !== 1 && af !== 2) {
      skippedNotAutoFixable.push(idStr);
      continue;
    }
    if (frozenSet && !frozenSet.has(idStr)) {
      skippedOutOfCohort.push(idStr);
      continue;
    }
    if (!includeInReview && inReviewSet.has(idStr)) {
      skippedInReview.push(idStr);
      continue;
    }
    const recs = row?.walleProblemItemDetail?.recommendItems || [];
    if (isGiftAffirmativeRecommendation(recs, row?.name || '', { allowCategoryRecsWithFollowup })) {
      skippedGiftRisk.push({ spu_id: idStr, name: row?.name || '', recs });
      continue;
    }
    if (recs.some(r => Number(r?.code) === 3 || String(r?.name || '').includes('类目'))) {
      categoryFollowupIds.push(Number(idStr));
    }
    safeIds.push(Number(idStr));
  }

  return {
    safeIds,
    categoryFollowupIds,
    skippedOutOfCohort,
    skippedInReview,
    skippedGiftRisk,
    skippedNotAutoFixable,
  };
}

export function chunkIds(ids = [], chunkSize = 15) {
  const size = Math.max(1, Math.min(Number(chunkSize) || 15, 20));
  const out = [];
  for (let i = 0; i < ids.length; i += size) {
    out.push(ids.slice(i, i + size));
  }
  return out;
}

class CdpClient {
  constructor(wsUrl) { this.wsUrl = wsUrl; this.id = 0; this.pending = new Map(); }
  async connect() {
    this.ws = new WebSocket(this.wsUrl);
    await new Promise((res, rej) => {
      this.ws.addEventListener('open', res, { once: true });
      this.ws.addEventListener('error', rej, { once: true });
    });
    this.ws.addEventListener('message', (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      }
    });
  }
  send(method, params = {}, timeoutMs = 60000) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, timeoutMs);
      this.pending.set(id, { resolve: v => { clearTimeout(timer); resolve(v); }, reject: e => { clearTimeout(timer); reject(e); } });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async evalFn(fn, arg, timeoutMs = 90000) {
    const res = await this.send('Runtime.evaluate', { expression: `(${fn.toString()})(${JSON.stringify(arg)})`, returnByValue: true, awaitPromise: true }, timeoutMs);
    if (res.exceptionDetails) throw new Error('JS Exception: ' + JSON.stringify(res.exceptionDetails));
    return res.result?.value;
  }
  close() { try { this.ws?.close(); } catch {} }
}

async function runCli() {
  const flag = (k, def = '') => {
    const idx = process.argv.indexOf(k);
    return idx >= 0 ? process.argv[idx + 1] : def;
  };
  const cdpUrl = flag('--cdp-url', 'http://127.0.0.1:9222');
  const cohortFile = flag('--frozen-cohort', '');
  const dryRun = process.argv.includes('--dry-run');
  const chunkSize = Number(flag('--chunk-size', '15'));

  let frozenCohortIds = null;
  if (cohortFile) {
    const raw = JSON.parse(await fs.readFile(path.resolve(cohortFile), 'utf8'));
    const list = Array.isArray(raw) ? raw : (raw.spus || raw.ids || raw.items || []);
    frozenCohortIds = list.map(x => String(typeof x === 'object' ? (x.id ?? x.spuId ?? x.spu_id) : x)).filter(Boolean);
  }

  const tabs = await (await fetch(`${cdpUrl}/json/list`)).json();
  const mtTab = tabs.find(t => t.type === 'page' && ((t.url || '').includes('manager/home') || (t.url || '').includes('optimizeList')));
  if (!mtTab) throw new Error('Meituan manager/home or optimizeList tab not found on ' + cdpUrl);

  const cm = new CdpClient(mtTab.webSocketDebuggerUrl);
  await cm.connect();

  const discovery = await cm.evalFn(async () => {
    // v1.10.1: Scan top window + all same-origin iframes (skipping ai_beautification etc.) for webpackChunkmrn_product_pc
    const wins = [window];
    for (const f of Array.from(document.querySelectorAll('iframe'))) {
      try { if (f.contentWindow) wins.push(f.contentWindow); } catch {}
    }
    const w = wins.find(win => {
      try { return Array.isArray(win.webpackChunkmrn_product_pc) && win.webpackChunkmrn_product_pc.length > 0; } catch { return false; }
    });
    if (!w) throw new Error('webpackChunkmrn_product_pc_not_found_in_any_frame');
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
    let wmPoiId = pickPoiId();
    if (!wmPoiId) throw new Error('wmPoiId_not_found_in_url_cookie_or_session');
    let homeBefore;
    try {
      homeBefore = await api.fetchHomePage({ wmPoiId });
    } catch (err) {
      const code = Number(err?.code || 0);
      const message = String(err?.message || err || '');
      if (code === 1001 || /重新登录|未登录/.test(message)) {
        return { sessionExpired: true, code: code || 1001, message: message || '连接出现异常，请重新登录', wmPoiId, recAll: [], et7Ids: [] };
      }
      throw new Error(`fetchHomePage_failed:${code}:${message}`);
    }
    const recAll = [];
    for (let pageNum = 1; pageNum <= 50; pageNum++) {
      const res = await api.fetchList({ ...(wmPoiId ? { wmPoiId } : {}), effectType: 2, tabType: 1, needAudit: true, pageNum, pageSize: 50, searchWord: '' });
      const spus = res?.spus || [];
      if (!spus.length) break;
      recAll.push(...spus);
      const total = Number(res?.totalCount || 0);
      if (total > 0 ? pageNum * 50 >= total : spus.length < 50) break;
    }
    const et7Ids = [];
    for (let pageNum = 1; pageNum <= 50; pageNum++) {
      const res = await api.fetchList({ ...(wmPoiId ? { wmPoiId } : {}), effectType: 7, needAudit: true, pageNum, pageSize: 100, searchWord: '' });
      const spus = res?.spus || [];
      if (!spus.length) break;
      et7Ids.push(...spus.map(x => String(x.id)));
      const total = Number(res?.totalCount || 0);
      // v1.10.1: Never stop on spus.length < 100 when totalCount > pageNum * 100 (server post-filtering can return 97 < 100 on page 1!)
      if (total > 0 ? pageNum * 100 >= total : spus.length < 100) break;
    }
    return { wmPoiId, homeBefore, recAll, et7Ids };
  }, null);

  if (discovery.sessionExpired) {
    cm.close();
    console.log(JSON.stringify({
      ok: false,
      sessionExpired: true,
      errorCode: 'MEITUAN_SESSION_EXPIRED',
      wmPoiId: discovery.wmPoiId,
      message: discovery.message,
    }, null, 2));
    process.exit(2);
  }

  const filtered = filterSafeRecommendationSpus(discovery.recAll, {
    frozenCohortIds,
    inReviewIds: discovery.et7Ids,
  });

  if (dryRun || !filtered.safeIds.length) {
    cm.close();
    console.log(JSON.stringify({ ok: true, dryRun, discovered: discovery.recAll.length, ...filtered, safeCount: filtered.safeIds.length }, null, 2));
    return;
  }

  const chunks = chunkIds(filtered.safeIds, chunkSize);
  const execRes = await cm.evalFn(async ({ wmPoiId, chunks }) => {
    const wins = [window];
    for (const f of Array.from(document.querySelectorAll('iframe'))) {
      try { if (f.contentWindow) wins.push(f.contentWindow); } catch {}
    }
    const w = wins.find(win => {
      try { return Array.isArray(win.webpackChunkmrn_product_pc) && win.webpackChunkmrn_product_pc.length > 0; } catch { return false; }
    });
    if (!w) throw new Error('webpackChunkmrn_product_pc_not_found_in_any_frame');
    let r;
    w.webpackChunkmrn_product_pc.push([[Math.floor(Math.random() * 1e9)], {}, x => { r = x; }]);
    // v1.9.1: module 88988 may not be lazy-loaded yet on manager/home; scan loaded modules or fall back to direct fetch
    let walleApi = null;
    try {
      if (r.m && r.m[88988]) walleApi = r(88988);
    } catch {}
    if (!walleApi || typeof walleApi.submitAutoFix !== 'function') {
      for (const [mid, fn] of Object.entries(r.m || {})) {
        if (String(fn).includes('/reuse/sc/product/retail/walle/w/autoFix')) {
          try {
            const mod = r(mid);
            if (typeof mod?.submitAutoFix === 'function') { walleApi = mod; break; }
          } catch {}
        }
      }
    }
    const mgrApi = r(69282);
    const batchResults = [];
    for (const chunk of chunks) {
      let res;
      if (walleApi && typeof walleApi.submitAutoFix === 'function') {
        res = await walleApi.submitAutoFix({ spuIds: chunk, activityId: 0 });
      } else {
        const body = new URLSearchParams({ wmPoiId: String(wmPoiId), spuIds: chunk.join(','), activityId: '0' });
        const resp = await w.fetch('/reuse/sc/product/retail/walle/w/autoFix', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
            'M-Context': encodeURIComponent('商品管家'),
          },
          credentials: 'include',
          body: body.toString(),
        });
        const j = await resp.json();
        res = j?.data || j;
      }
      batchResults.push(res);
      await new Promise(x => setTimeout(x, 450));
    }
    await new Promise(x => setTimeout(x, 2500));
    const homeAfter = await mgrApi.fetchHomePage({ wmPoiId });
    const statAfter = await mgrApi.fetchProductStatistics({ effectType: 2 });
    return {
      successSpuIds: batchResults.flatMap(x => x?.successSpuIds || []),
      errorMsgModels: batchResults.flatMap(x => x?.errorMsgModels || []),
      homeAfter: {
        goodSpuCount: homeAfter.goodSpuCount,
        totalSpuCount: homeAfter.totalSpuCount,
        underAuditSpuCount: homeAfter.underAuditSpuCount,
        cards: homeAfter.qualityEffectItems,
      },
      statAfter: statAfter?.effectStatisticList || [],
    };
  }, { wmPoiId: discovery.wmPoiId, chunks });

  cm.close();
  console.log(JSON.stringify({
    ok: true,
    wmPoiId: discovery.wmPoiId,
    discovered: discovery.recAll.length,
    targeted: filtered.safeIds.length,
    succeeded: execRes.successSpuIds.length,
    errors: execRes.errorMsgModels,
    skippedInReview: filtered.skippedInReview.length,
    skippedOutOfCohort: filtered.skippedOutOfCohort.length,
    skippedGiftRisk: filtered.skippedGiftRisk.length,
    homeAfter: execRes.homeAfter,
  }, null, 2));
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  runCli().catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
