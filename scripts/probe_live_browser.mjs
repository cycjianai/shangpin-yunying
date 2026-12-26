#!/usr/bin/env node
/**
 * Unified 6-Platform Live Browser Fast Core-Info Probe (Read-Only, Focus-Safe, <1.5s).
 *
 * Connects to an active Chrome CDP endpoint (default `http://127.0.0.1:9222`),
 * discovers all open merchant tabs across the 6 supported platforms
 * (`meituan`, `qnh`, `aoxiang`, `taobao_flash`, `minicheng`, `eleme`),
 * and extracts login health, store/tenant identity, and actionable problem/recommendation counts
 * without navigating, stealing window focus, or mutating any data.
 */
import { realpathSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

export function classifyMerchantTabUrl(rawUrl = '') {
  const u = String(rawUrl || '').trim();
  const lower = u.toLowerCase();
  if (!lower || lower.startsWith('devtools://') || lower.startsWith('chrome://') || lower.startsWith('about:')) {
    return null;
  }
  if (/qnh\.meituan\.com|\/qnh-gw3\//.test(lower)) return 'qnh';
  if (/saas-retail\.ele\.me|tc-supply-chain-portal\.ele\.me/.test(lower)) return 'aoxiang';
  if (/(?:^|\/\/)nr\.ele\.me/.test(lower)) return 'taobao_flash';
  if (/(?:shangoue|waimaie|yiyao)\.meituan\.com/.test(lower)) return 'meituan';
  if (/guodongcheng\.cn/.test(lower)) return 'minicheng';
  if (/\.ele\.me/.test(lower)) return 'eleme';
  return null;
}

class CdpClient {
  constructor(wsUrl) { this.wsUrl = wsUrl; this.id = 0; this.pending = new Map(); }
  async connect(timeoutMs = 5000) {
    this.ws = new WebSocket(this.wsUrl);
    await new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error('ws_connect_timeout')), timeoutMs);
      this.ws.addEventListener('open', () => { clearTimeout(t); res(); }, { once: true });
      this.ws.addEventListener('error', (e) => { clearTimeout(t); rej(e); }, { once: true });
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
  send(method, params = {}, timeoutMs = 12000) {
    const id = ++this.id;
    return new Promise((res, rej) => {
      const t = setTimeout(() => { this.pending.delete(id); rej(new Error('timeout:' + method)); }, timeoutMs);
      this.pending.set(id, { res: v => { clearTimeout(t); res(v); }, rej: e => { clearTimeout(t); rej(e); } });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async evalFn(fn, arg, timeoutMs = 12000) {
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

async function probeSingleTab(tab, platform) {
  const cm = new CdpClient(tab.webSocketDebuggerUrl);
  try {
    await cm.connect();
    const detail = await cm.evalFn(async ({ platform }) => {
      const href = String(window.location.href || '');
      const isLoginUrl = /\/login|passport|account\/login/i.test(href);
      if (platform === 'meituan') {
        const wins = [window];
        for (const f of Array.from(document.querySelectorAll('iframe'))) {
          try { if (f.contentWindow) wins.push(f.contentWindow); } catch {}
        }
        const w = wins.find(win => {
          try { return Array.isArray(win.webpackChunkmrn_product_pc) && win.webpackChunkmrn_product_pc.length > 0; } catch { return false; }
        });
        const cands = [
          w ? new URL(w.location.href).searchParams.get('wmPoiId') : '',
          w ? (String(w.location.href).match(/wmPoiId=(\d+)/) || [])[1] : '',
          (String(href).match(/wmPoiId=(\d+)/) || [])[1],
          w ? (String(w.document?.cookie || '').match(/(?:^|;\s*)wmPoiId=(\d+)/) || [])[1] : '',
          (String(document.cookie || '').match(/(?:^|;\s*)wmPoiId=(\d+)/) || [])[1],
          w?.sessionStorage?.getItem('lastWmPoiId'),
          sessionStorage.getItem('lastWmPoiId'),
        ];
        const wmPoiId = cands.map(c => String(c || '').trim()).find(s => /^\d{5,20}$/.test(s)) || '';
        if (!w) {
          return {
            loggedIn: !isLoginUrl,
            wmPoiId,
            hasManagerRuntime: false,
            hasV2DetailRuntime: Boolean(window.webpackChunkpackage_detail_v2?.length),
            isYiyao: /yiyao\.meituan\.com/.test(href),
          };
        }
        let r;
        w.webpackChunkmrn_product_pc.push([[Math.floor(Math.random() * 1e9)], {}, x => { r = x; }]);
        const api = r(69282);
        try {
          const [home, stat2] = await Promise.all([
            api.fetchHomePage(wmPoiId ? { wmPoiId } : {}),
            api.fetchProductStatistics ? api.fetchProductStatistics({ effectType: 2 }).catch(() => null) : Promise.resolve(null),
          ]);
          const tab1 = (stat2?.tabCountList || []).find(x => Number(x?.tabType) === 1);
          return {
            loggedIn: true,
            wmPoiId: String(wmPoiId || home?.wmPoiId || ''),
            hasManagerRuntime: true,
            goodSpuCount: home?.goodSpuCount ?? null,
            totalSpuCount: home?.totalSpuCount ?? null,
            underAuditSpuCount: home?.underAuditSpuCount ?? null,
            cards: (home?.qualityEffectItems || []).map(x => ({ effectType: x.effectType, name: x.name, count: x.count })),
            step0AutoFixRecommendCount: tab1?.count ?? null,
          };
        } catch (err) {
          const code = Number(err?.code || 0);
          const msg = String(err?.message || err || '');
          if (code === 1001 || /重新登录|未登录/.test(msg)) {
            return { loggedIn: false, sessionExpired: true, code: code || 1001, wmPoiId, message: msg || '连接出现异常，请重新登录' };
          }
          return { loggedIn: !isLoginUrl, wmPoiId, probeError: msg };
        }
      }

      if (platform === 'qnh') {
        const hasH5guard = typeof window.H5guard?.sign === 'function';
        const totalMatch = (document.body?.innerText || '').match(/共\s*(\d+)\s*条/);
        return {
          loggedIn: !isLoginUrl && Boolean(document.cookie),
          hasH5guard,
          routeHash: window.location.hash || '',
          visibleTotalRows: totalMatch ? Number(totalMatch[1]) : null,
        };
      }

      if (platform === 'taobao_flash') {
        const hasMtop = Boolean(window.lib?.mtop?.request);
        return {
          loggedIn: !isLoginUrl,
          hasMtop,
          routeHash: window.location.hash || '',
        };
      }

      return {
        loggedIn: !isLoginUrl,
        routeHash: window.location.hash || '',
      };
    }, { platform });

    return {
      tabId: tab.id,
      platform,
      title: tab.title || '',
      url: tab.url || '',
      ...detail,
    };
  } catch (err) {
    return {
      tabId: tab.id,
      platform,
      title: tab.title || '',
      url: tab.url || '',
      probeError: String(err?.message || err),
    };
  } finally {
    cm.close();
  }
}

export async function probeLiveBrowser(cdpUrl = 'http://127.0.0.1:9222') {
  const tabs = await (await fetch(`${cdpUrl}/json/list`)).json();
  const merchantTabs = tabs
    .filter(t => t.type === 'page')
    .map(t => ({ tab: t, platform: classifyMerchantTabUrl(t.url) }))
    .filter(x => Boolean(x.platform));

  const results = await Promise.all(merchantTabs.map(({ tab, platform }) => probeSingleTab(tab, platform)));
  return {
    ok: true,
    cdpUrl,
    totalPageTabs: tabs.filter(t => t.type === 'page').length,
    merchantTabCount: results.length,
    platformsDetected: [...new Set(results.map(r => r.platform))],
    tabs: results,
  };
}

async function runCli() {
  const idx = process.argv.indexOf('--cdp-url');
  const cdpUrl = idx >= 0 ? process.argv[idx + 1] : 'http://127.0.0.1:9222';
  const res = await probeLiveBrowser(cdpUrl);
  console.log(JSON.stringify(res, null, 2));
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  runCli().catch((err) => {
    console.error(JSON.stringify({ ok: false, error: String(err?.message || err) }, null, 2));
    process.exit(1);
  });
}
