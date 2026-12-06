#!/usr/bin/env python3
"""Chrome CDP & MTOP session helpers for Taobao Flash Buy (nr.ele.me)."""

from __future__ import annotations

import base64
import json
import os
import urllib.request
from typing import Any


DEFAULT_CDP_PORTS = (9222, 9223, 9224)


def find_nr_ws_url(
    port: int | None = None,
    fallback_ports: tuple[int, ...] = DEFAULT_CDP_PORTS,
) -> str:
    """Attach to an already-open normal Chrome tab logged into nr.ele.me."""
    ports = (port,) if port is not None else fallback_ports
    last_err: Exception | None = None
    for p in ports:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{p}/json/list", timeout=3) as resp:
                tabs = json.loads(resp.read().decode("utf-8"))
            for tab in tabs:
                if tab.get("type") == "page" and "nr.ele.me" in (tab.get("url") or ""):
                    ws_url = tab.get("webSocketDebuggerUrl")
                    if ws_url:
                        return str(ws_url)
        except Exception as exc:  # pragma: no cover - runtime browser discovery
            last_err = exc
    raise RuntimeError(f"No nr.ele.me page tab found on CDP ports {ports}: {last_err}")


class CDPClient:
    """Minimal async Chrome DevTools Protocol client over websockets."""

    def __init__(self, ws_url: str) -> None:
        self.ws_url = ws_url
        self.ws: Any = None
        self.msg_id = 0

    async def __aenter__(self) -> "CDPClient":
        import websockets  # Lazy import so offline unit tests require zero runtime browser deps

        self.ws = await websockets.connect(self.ws_url, max_size=50 * 1024 * 1024)
        return self

    async def __aexit__(self, *args: Any) -> None:
        if self.ws is not None:
            await self.ws.close()

    async def eval(self, expr: str) -> Any:
        self.msg_id += 1
        mid = self.msg_id
        await self.ws.send(
            json.dumps(
                {
                    "id": mid,
                    "method": "Runtime.evaluate",
                    "params": {"expression": expr, "returnByValue": True, "awaitPromise": True},
                }
            )
        )
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == mid:
                result = msg.get("result") or {}
                if "exceptionDetails" in result:
                    raise RuntimeError(json.dumps(result["exceptionDetails"], ensure_ascii=False))
                return (result.get("result") or {}).get("value")


async def init_mtop_session(
    cdp: CDPClient,
    expected_seller_id: int | None = None,
    expected_store_id: int | None = None,
) -> dict[str, Any]:
    """Inject window.__ydMtop helper in MAIN world and verify current merchant store identity."""
    meta = await cdp.eval(
        r"""(() => {
            const getCookie = name => {
                const m = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
                return m ? decodeURIComponent(m[1]) : "";
            };
            const u = window.getShopUserResponse?.data || window.getShopUserResponse || {};
            const sellerId = Number(u.shopInfo?.sellerId);
            const storeId = Number(u.shopInfo?.storeId);
            const merchantName = u.merchantName || u.shopInfo?.shopName || "";
            if (!window.lib?.mtop?.request) {
                return {error: "mtop_unavailable"};
            }
            window.__ydMtop = (api, data, prefix = "mtop") => new Promise(res => window.lib.mtop.request({
                api,
                v: "1.0",
                data,
                ecode: 0,
                type: "POST",
                dataType: "json",
                prefix,
                subDomain: "",
                mainDomain: "ele.me",
                H5Request: true,
                headers: {"x-ele-eb-token": getCookie("OUTER_AUTH_LOGIN"), "x-ele-platform": "eb"}
            }, r => res(r), e => res({__err: e})));
            return {sellerId, storeId, merchantName};
        })()"""
    )
    if not meta or meta.get("error"):
        raise RuntimeError(f"Failed to initialize nr.ele.me MTOP session: {meta}")
    if not meta.get("sellerId") or not meta.get("storeId"):
        raise RuntimeError(f"Missing active store identity on nr.ele.me tab: {meta}")
    if expected_seller_id is not None and int(meta["sellerId"]) != int(expected_seller_id):
        raise RuntimeError(f"Seller identity mismatch: expected {expected_seller_id}, got {meta['sellerId']}")
    if expected_store_id is not None and int(meta["storeId"]) != int(expected_store_id):
        raise RuntimeError(f"Store identity mismatch: expected {expected_store_id}, got {meta['storeId']}")
    return meta


async def upload_tuchuang_image(
    cdp: CDPClient,
    seller_id: int,
    store_id: int,
    file_path: str,
) -> str:
    """Upload a local PNG/JPG image directly to item.kunlun.alibaba-inc.com/pic/upload."""
    if not os.path.isfile(file_path):
        raise FileNotFoundError(f"Image file not found: {file_path}")
    fname = os.path.basename(file_path)
    mime = "image/jpeg" if fname.lower().endswith((".jpg", ".jpeg")) else "image/png"
    with open(file_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    resp = await cdp.eval(
        f"""(async () => {{
            const getCookie = name => {{
                const m = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
                return m ? decodeURIComponent(m[1]) : "";
            }};
            const bin = atob({json.dumps(b64)});
            const bytes = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
            const blob = new Blob([bytes], {{type: {json.dumps(mime)}}});
            const fd = new FormData();
            fd.append("file", blob, {json.dumps(fname)});
            fd.append("sellerId", {json.dumps(str(seller_id))});
            fd.append("storeId", {json.dumps(str(store_id))});
            const r = await fetch("https://item.kunlun.alibaba-inc.com/pic/upload", {{
                method: "POST",
                body: fd,
                credentials: "omit",
                headers: {{
                    "x-ele-platform": "eb",
                    "x-ele-eb-token": getCookie("OUTER_AUTH_LOGIN")
                }}
            }});
            const txt = await r.text();
            return {{status: r.status, body: txt}};
        }})()"""
    )
    if not resp or int(resp.get("status") or 0) != 200:
        raise RuntimeError(f"Tuchuang upload failed: {resp}")
    body = json.loads(resp["body"])
    url = (body.get("data") if isinstance(body.get("data"), str) else (body.get("data") or {}).get("url")) or body.get("url")
    if not url or not str(url).startswith("http"):
        raise RuntimeError(f"Unexpected tuchuang response: {body}")
    return str(url)


async def fetch_governance_counts(cdp: CDPClient, seller_id: int, store_id: int) -> dict[str, Any]:
    """Call governance.queryCount for the active store."""
    return await cdp.eval(
        f'window.__ydMtop("mtop.ele.newretail.commodity.governance.queryCount", '
        f'{{sellerId: {int(seller_id)}, commodityType: 2, storeListStr: "[{int(store_id)}]"}})'
    )


async def fetch_governance_list(
    cdp: CDPClient,
    seller_id: int,
    store_id: int,
    control_task_type: int = 1,
    problem_types: tuple[int, ...] = (4,),
    dual_slice: bool = True,
    concurrency: int = 5,
) -> list[dict[str, Any]]:
    """Paginate governance.pageList across optional dual sort slices to prevent pagination drift."""
    extra_slices: list[dict[str, Any]] = []
    pt_str = json.dumps(list(problem_types))
    extra_slices.append({"problemTypeList": pt_str})
    if dual_slice:
        extra_slices.append({"problemTypeList": pt_str, "sortFiled": "month_sales"})

    items = await cdp.eval(
        f"""(async () => {{
            const fetchSlice = async (extra) => {{
                const all = [];
                const p1 = await window.__ydMtop("mtop.ele.newretail.commodity.governance.pageList", {{
                    sellerId: {int(seller_id)}, controlTaskType: {int(control_task_type)}, commodityType: 2,
                    pageNum: 1, pageSize: 100, storeListStr: "[{int(store_id)}]", ...extra
                }});
                const total = p1?.data?.total || 0;
                const pages = Math.ceil(total / 100);
                all.push(...(p1?.data?.data || []));
                const todo = [];
                for (let p = 2; p <= pages; p++) todo.push(p);
                let idx = 0;
                await Promise.all(Array.from({{length: {int(concurrency)}}}, async () => {{
                    while (idx < todo.length) {{
                        const pg = todo[idx++];
                        for (let a = 0; a < 3; a++) {{
                            const r = await window.__ydMtop("mtop.ele.newretail.commodity.governance.pageList", {{
                                sellerId: {int(seller_id)}, controlTaskType: {int(control_task_type)}, commodityType: 2,
                                pageNum: pg, pageSize: 100, storeListStr: "[{int(store_id)}]", ...extra
                            }});
                            if (r?.data?.data) {{ all.push(...r.data.data); break; }}
                            await new Promise(ok => setTimeout(ok, 300));
                        }}
                    }}
                }}));
                return all;
            }};
            const merged = {{}};
            for (const sl of {json.dumps(extra_slices)}) {{
                const rows = await fetchSlice(sl);
                for (const row of rows) merged[row.itemId] = row;
            }}
            return Object.values(merged);
        }})()"""
    )
    return list(items or [])


async def fetch_item_snapshots(
    cdp: CDPClient,
    seller_id: int,
    store_id: int,
    item_ids: list[int],
    snap_path: str,
    concurrency: int = 10,
    batch_size: int = 80,
) -> dict[int, dict[str, Any]]:
    """Resumable batch snapshot dump via mtop.ele.newretail.item.query."""
    snaps: dict[int, dict[str, Any]] = {}
    if os.path.exists(snap_path):
        with open(snap_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        d = json.loads(line)
                        snaps[int(d["itemId"])] = d
                    except Exception:
                        pass

    todo = [int(iid) for iid in item_ids if int(iid) not in snaps]
    for i in range(0, len(todo), batch_size):
        batch = todo[i : i + batch_size]
        rows = await cdp.eval(
            f"""(async () => {{
                const ids = {json.dumps(batch)};
                const out = [];
                let idx = 0;
                await Promise.all(Array.from({{length: {int(concurrency)}}}, async () => {{
                    while (idx < ids.length) {{
                        const id = ids[idx++];
                        for (let a = 0; a < 3; a++) {{
                            const r = await window.__ydMtop("mtop.ele.newretail.item.query", {{
                                sellerId: {int(seller_id)}, storeId: {int(store_id)}, itemId: id
                            }});
                            const d = r?.data?.data;
                            if (d) {{
                                out.push(d);
                                break;
                            }}
                            await new Promise(ok => setTimeout(ok, 300));
                        }}
                    }}
                }}));
                return out;
            }})()"""
        )
        if rows:
            with open(snap_path, "a", encoding="utf-8") as f:
                for row in rows:
                    snaps[int(row["itemId"])] = row
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return snaps


async def fetch_category_schemas(
    cdp: CDPClient,
    seller_id: int,
    store_id: int,
    cate_ids: list[int],
    cache_path: str | None = None,
    concurrency: int = 6,
    batch_size: int = 30,
) -> dict[str, list[dict[str, Any]]]:
    """Load persistent cross-store category schemas first, fetching only missing cateIds."""
    cat_map: dict[str, list[dict[str, Any]]] = {}
    if cache_path and os.path.exists(cache_path):
        with open(cache_path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
            if isinstance(loaded, dict):
                cat_map.update(loaded)

    missing = sorted({int(c) for c in cate_ids if c and str(c) not in cat_map})
    for i in range(0, len(missing), batch_size):
        batch = missing[i : i + batch_size]
        res = await cdp.eval(
            f"""(async () => {{
                const cates = {json.dumps(batch)};
                const out = {{}};
                let idx = 0;
                await Promise.all(Array.from({{length: {int(concurrency)}}}, async () => {{
                    while (idx < cates.length) {{
                        const cid = cates[idx++];
                        for (let a = 0; a < 3; a++) {{
                            const r = await window.__ydMtop("mtop.ele.newretail.category.queryProperty", {{
                                sellerId: {int(seller_id)}, storeId: {int(store_id)}, categoryId: cid
                            }});
                            if (Array.isArray(r?.data?.data)) {{
                                out[String(cid)] = r.data.data.map(p => ({{
                                    propertyId: p.propertyId,
                                    propertyName: p.propertyName,
                                    required: p.required,
                                    requiredProp: p.requiredProp,
                                    disabledProp: p.disabledProp,
                                    enumProp: p.enumProp,
                                    inputProp: p.inputProp,
                                    multiSelect: p.multiSelect,
                                    propValueType: p.propValueType,
                                    unitStandardScale: p.unitStandardScale,
                                    supportRange: p.supportRange,
                                    valLength: p.valLength,
                                    hasFallbackValue: p.hasFallbackValue,
                                    fallbackValueId: p.fallbackValueId,
                                    fallbackValueText: p.fallbackValueText,
                                    options: p.options,
                                    dimensionList: p.dimensionList,
                                    propertyValues: (p.required || p.requiredProp || (p.propertyValues || []).length <= 200)
                                        ? (p.propertyValues || [])
                                        : (p.propertyValues || []).slice(0, 50)
                                }}));
                                break;
                            }}
                            await new Promise(ok => setTimeout(ok, 250));
                        }}
                    }}
                }}));
                return out;
            }})()"""
        )
        if res:
            cat_map.update(res)

    if cache_path and missing:
        os.makedirs(os.path.dirname(os.path.abspath(cache_path)), exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cat_map, f, ensure_ascii=False)
    return cat_map


async def fetch_punish_list(
    cdp: CDPClient,
    seller_id: int,
    store_id: int,
    tabs: tuple[int, ...] = (2, 3, 4),
) -> list[dict[str, Any]]:
    """Fetch 信息违规 items from item.power.punish.list across Tabs 2/3/4."""
    items = await cdp.eval(
        f"""(async () => {{
            const all = {{}};
            for (const tid of {json.dumps(list(tabs))}) {{
                let pg = 1;
                while (true) {{
                    const r = await window.__ydMtop("mtop.ele.newretail.item.power.punish.list", {{
                        sellerId: {int(seller_id)}, storeId: {int(store_id)}, showTabId: tid, queryType: 1, curPage: pg, perPage: 100
                    }});
                    const d = r?.data || {{}};
                    const batch = d.data || [];
                    if (!batch.length) break;
                    for (const row of batch) {{
                        row._showTabId = tid;
                        all[row.punishId || (tid + "_" + row.itemId)] = row;
                    }}
                    if (batch.length < 100 || pg * 100 >= (d.total || 0)) break;
                    pg += 1;
                }}
            }}
            return Object.values(all);
        }})()"""
    )
    return list(items or [])
