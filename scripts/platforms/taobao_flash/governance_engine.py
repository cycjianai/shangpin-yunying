#!/usr/bin/env python3
"""Governance execution, safety isolation, Canary gate & boundary triage for Taobao Flash Buy."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections import Counter
from typing import Any

from .attribute_resolver import build_brand_cosmetic_maps, plan_item_attributes
from .cdp_mtop import (
    CDPClient,
    fetch_category_schemas,
    fetch_governance_counts,
    fetch_governance_list,
    fetch_item_snapshots,
    fetch_punish_list,
    find_nr_ws_url,
    init_mtop_session,
)


NON_ATTR_PROTECTED_FIELDS = ("title", "cateId", "price", "quantity", "barCode", "status", "description")


def build_control_dto(
    seller_id: int,
    store_id: int,
    product_id: Any,
    item_id: int,
    control_types: list[int],
    *,
    item_prop_values: list[dict[str, Any]] | None = None,
    images: list[dict[str, Any]] | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """Build strict field-isolated batchupdatecontrolinfov2 DTO (no cross-field leakage)."""
    ctrl_entry: dict[str, Any] = {
        "sellerId": int(seller_id),
        "storeId": int(store_id),
        "productId": product_id,
        "itemId": int(item_id),
        "controlTypeList": list(control_types),
        "isUseSuggest": False,
    }
    types_set = {int(c) for c in control_types}
    if 231 in types_set and item_prop_values is not None:
        ctrl_entry["itemPropValues"] = item_prop_values
    if 222 in types_set and images is not None:
        ctrl_entry["images"] = images
    if 223 in types_set and description is not None:
        ctrl_entry["description"] = description
    return {
        "sellerId": int(seller_id),
        "storeId": int(store_id),
        "productId": product_id,
        "itemId": int(item_id),
        "controlList": [ctrl_entry],
    }


def build_channel_edit_dto(
    snap: dict[str, Any],
    target_cate_id: int,
    new_props: list[dict[str, Any]],
    *,
    title: str | None = None,
    images: list[dict[str, Any]] | None = None,
    description: str | None = None,
    special_pictures: dict[str, Any] | list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build full channel.item.update payload preserving price, stock, barcode, status & custom categories."""
    cc_list: list[dict[str, Any]] = []
    for cc in snap.get("customCategoryList") or []:
        cid = cc.get("customCategoryId") if isinstance(cc, dict) else cc
        if cid:
            cc_list.append({"customCategoryId": cid})
    if not cc_list and snap.get("customCategoryId"):
        cc_list = [{"customCategoryId": snap["customCategoryId"]}]

    imgs = (
        images
        if images is not None
        else [{"url": x["url"], "isMaster": bool(x.get("isMaster"))} for x in (snap.get("images") or []) if x.get("url")]
    )

    dto: dict[str, Any] = {
        "itemId": int(snap["itemId"]),
        "sellerId": int(snap["sellerId"]),
        "storeId": int(snap["storeId"]),
        "cateId": int(target_cate_id),
        "title": title if title is not None else snap.get("title", ""),
        "barCode": snap.get("barCode") or "",
        "images": imgs,
        "description": description if description is not None else (snap.get("description") or ""),
        "customCategoryList": cc_list,
        "itemPropValues": new_props,
        "price": snap.get("price"),
        "quantity": snap.get("quantity"),
        "itemWeight": snap.get("itemWeight"),
        "status": snap.get("status", 0),
        "isWeight": bool(snap.get("isWeight", False)),
        "packageFlag": bool(snap.get("packageFlag", False)),
        "singleFlag": bool(snap.get("singleFlag", False)),
        "outId": snap.get("outId") or "",
        "subTitle": snap.get("subTitle") or "",
        "shelvesNum": snap.get("shelvesNum") or "",
        "sevenDaysWithOutReason": snap.get("sevenDaysWithOutReason"),
        "sevenDaysWithOutReasonType": snap.get("sevenDaysWithOutReasonType"),
        "sceneType": "newHandFormPc",
    }
    if snap.get("itemSkuList"):
        dto["itemSkuList"] = snap["itemSkuList"]
    if snap.get("purchaseQuantity") is not None:
        dto["purchaseQuantity"] = snap["purchaseQuantity"]
    if special_pictures is not None:
        dto["specialPictures"] = special_pictures
    return dto


def diff_item_integrity(
    before_snap: dict[str, Any],
    after_snap: dict[str, Any],
    allowed_fields: tuple[str, ...] = (),
) -> list[str]:
    """Verify non-target fields remain 100% untouched after an update."""
    allowed = set(allowed_fields)
    diffs: list[str] = []
    for field in NON_ATTR_PROTECTED_FIELDS:
        if field in allowed:
            continue
        if before_snap.get(field) != after_snap.get(field):
            diffs.append(f"{field}:{before_snap.get(field)}->{after_snap.get(field)}")

    if "images" not in allowed:
        b_imgs = [x.get("url") for x in (before_snap.get("images") or [])]
        a_imgs = [x.get("url") for x in (after_snap.get("images") or [])]
        if b_imgs != a_imgs:
            diffs.append(f"images:{len(b_imgs)}->{len(a_imgs)}")

    if "itemSkuList" not in allowed:
        b_skus = before_snap.get("itemSkuList") or []
        a_skus = after_snap.get("itemSkuList") or []
        if len(b_skus) != len(a_skus):
            diffs.append(f"itemSkuList:{len(b_skus)}->{len(a_skus)}")
    return diffs


def select_diverse_canaries(plan: list[dict[str, Any]], max_count: int = 8) -> list[tuple[str, dict[str, Any]]]:
    """Select one representative item per high-risk archetype before opening full concurrency."""
    rules = [
        ("food_fmcg", lambda x: "净含量" in (x.get("filledProps") or {}) and "备案编号/注册证号" not in (x.get("filledProps") or {}) and "强制性产品认证证书编号" not in (x.get("filledProps") or {})),
        ("cosmetic", lambda x: "备案编号/注册证号" in (x.get("filledProps") or {})),
        ("elec_3c", lambda x: "强制性产品认证证书编号" in (x.get("filledProps") or {}) and "玩具" not in (x.get("cateName") or "") and "模型" not in (x.get("cateName") or "")),
        ("toy_3c", lambda x: "强制性产品认证证书编号" in (x.get("filledProps") or {}) and ("玩具" in (x.get("cateName") or "") or "棋牌" in (x.get("cateName") or ""))),
        ("size_dim", lambda x: "尺寸" in (x.get("filledProps") or {})),
        ("fabric", lambda x: "面料成分" in (x.get("filledProps") or {})),
        ("alcohol", lambda x: "酒精度(%vol)" in (x.get("filledProps") or {})),
        ("beer_bulk", lambda x: (x.get("filledProps") or {}).get("售卖方式") == "预包装" and any("厂家" in r for r in (x.get("reasons") or []))),
    ]
    chosen: list[tuple[str, dict[str, Any]]] = []
    seen: set[int] = set()
    for label, pred in rules:
        for item in plan:
            iid = int(item["itemId"])
            if iid not in seen and pred(item):
                chosen.append((label, item))
                seen.add(iid)
                break
        if len(chosen) >= max_count:
            break
    if not chosen and plan:
        chosen.append(("default", plan[0]))
    return chosen


def classify_error_boundary(err_msg: str | None) -> str:
    """Classify platform rejection into hard stop boundaries vs fallback/retryable paths."""
    msg = str(err_msg or "")
    if "侵权" in msg or "商标" in msg:
        return "ip_trademark_block"
    if "保证金" in msg or "贵价酒" in msg:
        return "deposit_required"
    if "经营" in msg or "资质" in msg or "第二类医疗器械" in msg or "酒类资质" in msg:
        return "business_license_boundary"
    if "4-50" in msg or "商品名称不能为空" in msg:
        return "title_length_invalid"
    if "依赖请求失败" in msg or "背签图" in msg:
        return "dependency_fallback_channel_update"
    return "transient_retryable"


def triage_illegal_items(punish_items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Partition 信息违规 Tab 2/3/4 records into actionable vs non-actionable boundaries."""
    buckets: dict[str, list[dict[str, Any]]] = {
        "auto_cleared_warning": [],
        "deleted_or_license_boundary": [],
        "already_resolved": [],
        "actionable": [],
    }
    for row in punish_items:
        tab = int(row.get("_showTabId") or 0)
        ps = row.get("punishStatus")
        rs = str(row.get("punishReason") or "")
        if "酒类资质" in rs or "第二类医疗器械" in rs or tab == 4:
            buckets["deleted_or_license_boundary"].append(row)
        elif tab == 2 and "水印" in rs:
            buckets["auto_cleared_warning"].append(row)
        elif ps in (7, 8):
            buckets["already_resolved"].append(row)
        else:
            buckets["actionable"].append(row)
    return buckets


async def run_pipeline(args: argparse.Namespace) -> dict[str, Any]:
    """Execute end-to-end dump, planning, Canary gate, bulk writes, and independent readback."""
    os.makedirs(args.work_dir, exist_ok=True)
    ws_url = find_nr_ws_url(port=args.cdp_port)
    async with CDPClient(ws_url) as cdp:
        meta = await init_mtop_session(cdp, args.expected_seller_id, args.expected_store_id)
        seller_id = int(meta["sellerId"])
        store_id = int(meta["storeId"])

        with open(os.path.join(args.work_dir, "shop_meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)

        baseline_counts = await fetch_governance_counts(cdp, seller_id, store_id)
        with open(os.path.join(args.work_dir, "baseline_counts.json"), "w", encoding="utf-8") as f:
            json.dump(baseline_counts, f, ensure_ascii=False, indent=2)

        if args.mode == "illegal-triage":
            punish = await fetch_punish_list(cdp, seller_id, store_id)
            buckets = triage_illegal_items(punish)
            with open(os.path.join(args.work_dir, "illegal_triage.json"), "w", encoding="utf-8") as f:
                json.dump({k: len(v) for k, v in buckets.items()}, f, ensure_ascii=False, indent=2)
            return {"mode": args.mode, "counts": {k: len(v) for k, v in buckets.items()}}

        pt_tuple = (4,) if args.mode == "attr-only" else (2, 4, 5, 7)
        gov_items = await fetch_governance_list(cdp, seller_id, store_id, control_task_type=1, problem_types=pt_tuple)
        with open(os.path.join(args.work_dir, "gov_items.json"), "w", encoding="utf-8") as f:
            json.dump(gov_items, f, ensure_ascii=False)

        snap_path = os.path.join(args.work_dir, "item_snapshots.jsonl")
        snaps = await fetch_item_snapshots(cdp, seller_id, store_id, [int(x["itemId"]) for x in gov_items], snap_path)
        cids = [int(x.get("cateId") or 0) for x in gov_items if x.get("cateId")]
        cat_map = await fetch_category_schemas(cdp, seller_id, store_id, cids, cache_path=args.schema_cache)
        with open(os.path.join(args.work_dir, "category_properties.json"), "w", encoding="utf-8") as f:
            json.dump(cat_map, f, ensure_ascii=False)

        if args.mode == "audit":
            return {"mode": "audit", "gov_items": len(gov_items), "snapshots": len(snaps), "schemas": len(cat_map)}

        brand_beian, brand_lic = build_brand_cosmetic_maps(snaps)
        plan = [
            plan_item_attributes(it, snaps[int(it["itemId"])], cat_map.get(str(snaps[int(it["itemId"])].get("cateId")), []), brand_beian, brand_lic)
            for it in gov_items
            if int(it["itemId"]) in snaps and any(p.get("problemType") == 4 for p in (it.get("problemList") or []))
        ]
        with open(os.path.join(args.work_dir, "attr_plan.json"), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)

        if not (args.canary_only or args.execute):
            return {"mode": args.mode, "planned": len(plan), "resolve_errors": sum(len(x["resolveErrors"]) for x in plan)}

        res_path = os.path.join(args.work_dir, "exec_results.jsonl")
        done_ok: set[int] = set()
        if os.path.exists(res_path):
            with open(res_path, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        rec = json.loads(line)
                        if rec.get("ok"):
                            done_ok.add(int(rec["itemId"]))

        canaries = [it for _, it in select_diverse_canaries(plan) if int(it["itemId"]) not in done_ok]
        for c in canaries:
            iid = int(c["itemId"])
            dto = build_control_dto(seller_id, store_id, c["productId"], iid, [231], item_prop_values=c["itemPropValues"])
            resp = await cdp.eval(
                f'window.__ydMtop("mtop.ele.newretail.goodscontrol.batchupdatecontrolinfov2", '
                f'{{dtoList: JSON.stringify([{json.dumps(dto, ensure_ascii=False)}])}})'
            )
            await asyncio.sleep(1.2)
            q = await cdp.eval(
                f'window.__ydMtop("mtop.ele.newretail.item.query", {{sellerId: {seller_id}, storeId: {store_id}, itemId: {iid}}})'
            )
            after = (q or {}).get("data", {}).get("data") or {}
            diffs = diff_item_integrity(snaps[iid], after)
            d = (resp or {}).get("data", {}).get("data") or {}
            agg = (d.get("aggregatedResponseVOList") or [{}])[0]
            ok = agg.get("successNum") == 1 and agg.get("failNum") == 0 and not diffs
            fr = agg.get("failReason") or d.get("failReason")
            rec = {"itemId": iid, "ok": ok, "failReason": fr, "diffs": diffs, "mode": "canary_231"}
            with open(res_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if not ok:
                raise RuntimeError(f"Canary gate blocked execution on item {iid}: {rec}")
            done_ok.add(iid)

        if args.canary_only:
            return {"mode": args.mode, "canary_passed": len(canaries)}

        todo = [p for p in plan if int(p["itemId"]) not in done_ok]
        failures: list[dict[str, Any]] = []
        for i in range(0, len(todo), 40):
            chunk = todo[i : i + 40]
            jobs = [
                build_control_dto(seller_id, store_id, p["productId"], int(p["itemId"]), [231], item_prop_values=p["itemPropValues"])
                for p in chunk
            ]
            res_list = await cdp.eval(
                f"""(async () => {{
                    const jobs = {json.dumps(jobs, ensure_ascii=False)};
                    const out = [];
                    let idx = 0;
                    await Promise.all(Array.from({{length: 8}}, async () => {{
                        while (idx < jobs.length) {{
                            const dto = jobs[idx++];
                            let resp = null;
                            for (let a = 0; a < 2; a++) {{
                                resp = await window.__ydMtop("mtop.ele.newretail.goodscontrol.batchupdatecontrolinfov2", {{dtoList: JSON.stringify([dto])}});
                                if (resp?.data?.data) break;
                                await new Promise(ok => setTimeout(ok, 250));
                            }}
                            out.push({{itemId: dto.itemId, resp}});
                        }}
                    }}));
                    return out;
                }})()"""
            )
            with open(res_path, "a", encoding="utf-8") as f:
                for entry in res_list or []:
                    d = ((entry["resp"] or {}).get("data") or {}).get("data") or {}
                    agg = (d.get("aggregatedResponseVOList") or [{}])[0]
                    ok = agg.get("successNum") == 1 and agg.get("failNum") == 0
                    fr = agg.get("failReason") or d.get("failReason")
                    rec = {"itemId": entry["itemId"], "ok": ok, "failReason": fr, "boundary": None if ok else classify_error_boundary(fr), "mode": "bulk_231"}
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    if ok:
                        done_ok.add(int(entry["itemId"]))
                    else:
                        failures.append(rec)

        final_counts = await fetch_governance_counts(cdp, seller_id, store_id)
        remaining_attr = await fetch_governance_list(cdp, seller_id, store_id, control_task_type=1, problem_types=(4,), dual_slice=True)
        with open(os.path.join(args.work_dir, "final_counts.json"), "w", encoding="utf-8") as f:
            json.dump(final_counts, f, ensure_ascii=False, indent=2)
        with open(os.path.join(args.work_dir, "final_remaining_attr.json"), "w", encoding="utf-8") as f:
            json.dump(remaining_attr, f, ensure_ascii=False)
        return {
            "mode": args.mode,
            "ok_total": len(done_ok),
            "fail_total": len(failures),
            "remaining_attr": len(remaining_attr),
            "failure_boundaries": dict(Counter(x.get("boundary") for x in failures)),
        }


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode", choices=("audit", "attr-only", "media-fill", "illegal-triage"), default="audit")
    p.add_argument("--work-dir", required=True)
    p.add_argument("--schema-cache", default=None)
    p.add_argument("--cdp-port", type=int, default=None)
    p.add_argument("--expected-seller-id", type=int, default=None)
    p.add_argument("--expected-store-id", type=int, default=None)
    p.add_argument("--canary-only", action="store_true")
    p.add_argument("--execute", action="store_true")
    return p.parse_args()


def main() -> int:  # pragma: no cover - runtime CDP entrypoint
    args = parse_args()
    summary = asyncio.run(run_pipeline(args))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
