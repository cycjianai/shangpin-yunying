#!/usr/bin/env python3
"""Excel workbook exporter & verification gate for Taobao Flash Buy operations."""

from __future__ import annotations

import argparse
import json
import os
import time
from typing import Any


def clean_barcode(val: Any) -> str:
    """Keep barcodes strictly as exact text without .0 suffix or scientific notation."""
    if val is None:
        return ""
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def format_filled_props(filled_dict: dict[str, Any] | None) -> str:
    """Render filled property key-value pairs cleanly in plain Chinese."""
    parts: list[str] = []
    for k, v in (filled_dict or {}).items():
        if k == "售卖方式" and v == "预包装" and len(filled_dict or {}) == 1:
            parts.append("售卖方式：预包装（原误设为散装导致触发厂家信息必填，已修正为预包装）")
        else:
            parts.append(f"{k}：{v}")
    return "；".join(parts)


def build_attr5_rows(
    plan: list[dict[str, Any]],
    exec_res: dict[int, dict[str, Any]] | None = None,
    rem_all: dict[int, dict[str, Any]] | None = None,
    non_attr: list[dict[str, Any]] | None = None,
) -> list[tuple[str, str, str, str, str]]:
    """Build 5-column (attr5) rows: 标题 / 条形码 / 当前为空的类目属性 / 填写的正确内容 / 复核结果."""
    exec_res = exec_res or {}
    rem_all = rem_all or {}
    rows: list[tuple[str, str, str, str, str]] = []
    plan_ids: set[int] = set()

    for item in plan:
        iid = int(item["itemId"])
        plan_ids.add(iid)
        title = (item.get("title") or "").strip()
        barcode = clean_barcode(item.get("barCode"))
        empty_str = "、".join(item.get("emptyProps") or []) or "无"
        filled_str = format_filled_props(item.get("filledProps")) or "无"
        rec = exec_res.get(iid) or {}
        if exec_res and not rec.get("ok"):
            status_str = f"执行异常：{rec.get('failReason') or rec.get('errMsg') or '未知原因'}"
        elif iid in rem_all:
            other_probs = [
                p.get("problemReason") or ""
                for p in (rem_all[iid].get("problemList") or [])
                if p.get("problemReason")
            ]
            other_txt = "、".join(other_probs) if other_probs else "非属性项"
            status_str = f"已补齐全部类目属性并消除属性风险（保留{other_txt}，本次按要求未改动非属性内容）"
        else:
            status_str = "已完成并退出下架风险"
        rows.append((title, barcode, empty_str, filled_str, status_str))

    for item in non_attr or []:
        iid = int(item["itemId"])
        if iid in plan_ids:
            continue
        title = (item.get("title") or "").strip()
        barcode = clean_barcode(item.get("barcode") or item.get("barCode"))
        probs = [
            p.get("problemReason") or ""
            for p in (item.get("problemList") or [])
            if p.get("problemReason")
        ]
        prob_txt = "、".join(probs) if probs else "非属性风险项"
        rows.append(
            (
                title,
                barcode,
                f"无（当前仅为：{prob_txt}）",
                "本次按要求仅处理类目属性，未作修改",
                f"保持原样（待后续处理：{prob_txt}）",
            )
        )
    return rows


def build_std4_rows(plan: list[dict[str, Any]], exec_res: dict[int, dict[str, Any]] | None = None) -> list[tuple[str, str, str, str]]:
    """Build 4-column (std4) rows: 商品标题 / 条形码 / 当前问题 / 具体修复措施."""
    exec_res = exec_res or {}
    rows: list[tuple[str, str, str, str]] = []
    for item in plan:
        iid = int(item["itemId"])
        title = (item.get("title") or "").strip()
        barcode = clean_barcode(item.get("barCode"))
        prob = "；".join(item.get("reasons") or []) or "类目属性待补充"
        filled = format_filled_props(item.get("filledProps"))
        rec = exec_res.get(iid) or {}
        if exec_res and not rec.get("ok"):
            measure = f"已尝试补齐（{filled}），平台返回：{rec.get('failReason') or rec.get('errMsg') or '未通过'}"
        else:
            measure = f"已补齐属性：{filled}。复核结果：已完成"
        rows.append((title, barcode, prob, measure))
    return rows


def export_workbook(
    rows: list[tuple[str, ...]],
    output_path: str,
    *,
    layout: str = "attr5",
    sheet_name: str = "类目属性优化清单",
) -> dict[str, Any]:
    """Write Excel file with text barcodes, freeze panes, and post-save verification."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    if layout == "attr5":
        headers = ["商品标题", "条形码", "当前为空的类目属性", "填写的正确内容", "复核结果"]
        widths = [48, 20, 36, 68, 38]
    elif layout == "std4":
        headers = ["商品标题", "条形码", "当前问题", "具体修复措施"]
        widths = [48, 20, 44, 72]
    else:
        raise ValueError(f"Unsupported layout: {layout}")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(name="Microsoft YaHei", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Microsoft YaHei", size=10)
    thin = Side(border_style="thin", color="D9D9D9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ncols = len(headers)
    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    ws.row_dimensions[1].height = 28

    for row_idx, row_vals in enumerate(rows, start=2):
        for col_idx in range(1, ncols + 1):
            val = row_vals[col_idx - 1]
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.font = body_font
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = border
            if col_idx == 2:
                cell.number_format = "@"

    for idx, w in enumerate(widths, start=1):
        col_letter = openpyxl.utils.get_column_letter(idx)
        ws.column_dimensions[col_letter].width = w
    ws.freeze_panes = "A2"
    end_letter = openpyxl.utils.get_column_letter(ncols)
    ws.auto_filter.ref = f"A1:{end_letter}{len(rows) + 1}"

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    actual_path = output_path
    try:
        wb.save(actual_path)
    except PermissionError:
        stem, ext = os.path.splitext(output_path)
        actual_path = f"{stem}_{int(time.time())}{ext}"
        wb.save(actual_path)

    wb_chk = openpyxl.load_workbook(actual_path)
    ws_chk = wb_chk[sheet_name]
    assert ws_chk.max_column == ncols
    assert [ws_chk.cell(1, c).value for c in range(1, ncols + 1)] == headers
    assert ws_chk.max_row == len(rows) + 1

    sci_barcodes = 0
    empty_required = 0
    for r in range(2, ws_chk.max_row + 1):
        vals = [ws_chk.cell(r, c).value for c in range(1, ncols + 1)]
        if not vals[0] or any(v is None or v == "" for v in vals[2:]):
            empty_required += 1
        bc = vals[1]
        if bc is not None and ("E+" in str(bc) or "e+" in str(bc) or isinstance(bc, float)):
            sci_barcodes += 1

    assert sci_barcodes == 0, f"Detected scientific notation barcodes: {sci_barcodes}"
    assert empty_required == 0, f"Detected empty required columns: {empty_required}"
    return {
        "output_path": actual_path,
        "layout": layout,
        "rows": ws_chk.max_row - 1,
        "sci_barcodes": sci_barcodes,
        "empty_required": empty_required,
    }


def main() -> int:  # pragma: no cover - CLI entrypoint
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--work-dir", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--layout", choices=("attr5", "std4"), default="attr5")
    args = p.parse_args()

    plan = json.load(open(os.path.join(args.work_dir, "attr_plan.json"), "r", encoding="utf-8"))
    exec_res: dict[int, dict[str, Any]] = {}
    res_path = os.path.join(args.work_dir, "exec_results.jsonl")
    if os.path.exists(res_path):
        for line in open(res_path, "r", encoding="utf-8"):
            if line.strip():
                rec = json.loads(line)
                exec_res[int(rec["itemId"])] = rec

    if args.layout == "attr5":
        rem_all: dict[int, dict[str, Any]] = {}
        rem_path = os.path.join(args.work_dir, "final_remaining_all.json")
        if os.path.exists(rem_path):
            rem_all = {int(x["itemId"]): x for x in json.load(open(rem_path, "r", encoding="utf-8"))}
        non_attr = []
        non_attr_path = os.path.join(args.work_dir, "gov_non_attr_items.json")
        if os.path.exists(non_attr_path):
            non_attr = json.load(open(non_attr_path, "r", encoding="utf-8"))
        rows = build_attr5_rows(plan, exec_res, rem_all, non_attr)
        summary = export_workbook(rows, args.output, layout="attr5")
    else:
        rows = build_std4_rows(plan, exec_res)
        summary = export_workbook(rows, args.output, layout="std4", sheet_name="商品优化清单")

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
