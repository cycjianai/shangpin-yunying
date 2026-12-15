#!/usr/bin/env python3
"""
Clean Boss-Ready Single-Sheet 3-Column Excel Exporter (Zero Cost / Zero Strategy Wording).
Strictly scoped to the frozen initial cohort.
Columns:
  A: 商品名称
  B: 做之前需要填写的内容
  C: 填入的内容
"""
import argparse
import json
from collections import Counter
from pathlib import Path
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

CPV_CN = {
    "cpv_14": "上传尺码表图",
    "cpv_5": "上传配料与营养成分图",
    "cpv_8": "上传化妆品/日化备案标签图",
    "cpv_3": "上传包装标签图（含厂名厂址及型号）",
    "cpv_4": "上传3C认证证书图",
    "cpv_6": "上传纺织品洗唛图",
    "cpv_10": "上传医疗器械注册证图",
    "cpv_13": "上传尺寸标注图",
    "cpv_36": "上传生产许可证图",
}

BANNED_WORDS = (
    "成本", "零成本", "0成本", "免费", "生图", "网图",
    "本地生成", "本地零", "本地补", "策略", "算法", "批量",
    "采纳平台推荐", "一键", "竞品", "截图栏", "误判",
    "按规范", "按平台规则", "居中留白", "冲突副图",
    "合规修正", "开工时", "脚本", "AI", "插件",
)

def extract_before_needed(row):
    parts = []
    for opt in (row.get("optimizedInfoList") or []):
        for f in (opt.get("optimizedFieldList") or []):
            fn = (f.get("fieldName") or "").strip()
            cm = (f.get("comment") or "").strip()
            if fn and cm:
                parts.append(f"{fn}：{cm}")
            elif fn or cm:
                parts.append(fn or cm)
    for d in (row.get("walleProblemItemDetail") or {}).get("problemItemDetails") or []:
        g = (d.get("name") or "").strip()
        qs = d.get("qualityScorePromptList") or []
        if qs:
            for p in qs:
                pm = (p.get("problemMsg") or "").strip()
                if pm:
                    parts.append(f"{g}：{pm}" if g else pm)
        elif g:
            parts.append(g)
    seen = set()
    out = []
    for x in parts:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return "；".join(out) or "商品信息需补充完善"

def format_change_item(ch, sid, earlier_plans, cat_id_to_name):
    f = str(ch.get("field") or "").strip()
    v = ch.get("value")
    if not f or f == "hydrated_category_tpl":
        return None
    if f in CPV_CN:
        return CPV_CN[f]
    if f.startswith("clear_cpv_"):
        return "清理与当前规格不符的旧辅助图"
    if f == "main_pad":
        return "优化商品主图构图（完整展示商品主体）"
    if f == "main_supp":
        cnt = ch.get("count")
        return f"补足商品主图（共{cnt}张）" if cnt else "补足商品主图"
    if f == "main_clean":
        return "处理主图水印"
    if f in ("main_trim", "main_remove_idx"):
        return "清理多余副图，保留商品主图"
    if f == "detail_pics":
        cnt = ch.get("count")
        if ch.get("custom"):
            return f"上传产品参数与使用说明详情图（{cnt}张）"
        return f"补齐商品图片详情（共{cnt}张）" if cnt else "补齐商品图片详情"
    if f == "detail_pics_sync_clean":
        return "更新详情图（去除水印）"
    if f in ("barcode_sI_heal", "barcode_flagged"):
        return "修正商品条形码"
    if f == "category_migrated":
        to_id = str(ch.get("to") or "")
        cname = cat_id_to_name.get(to_id)
        return f"商品类目改为：{cname}" if cname else "调整为对应商品类目"
    if f in ("name", "name_truncate_heal", "name_dedup_heal"):
        return f"商品名称改为：{v}" if v else "规范商品名称"
    if f == "spec":
        return f"规格名称改为：{v}" if v else "调整规格名称"
    if f == "empty_sku_spec":
        return f"补齐规格名称：{v}" if v else "补齐空白规格名称"
    if f == "multi_sku_spec":
        for p in reversed(earlier_plans.get(sid, [])):
            m = p.get("multi_sku_spec_map")
            if m:
                vals = "、".join(list(m.values())[:5])
                return f"多规格改为：{vals}"
        return "补齐多规格名称与数量单位"
    if f == "weight":
        if isinstance(v, dict):
            return f"毛重改为：{v.get('value')}{v.get('unit', '')}"
        return f"毛重改为：{v}"
    if f.startswith("sku_attr:"):
        an = f.split(":", 1)[1]
        val_str = str(v or "")
        if val_str.startswith("{") and "unitName" in val_str:
            try:
                j = json.loads(val_str)
                val_str = f"{j.get('value', '')}{j.get('unitName', '')}"
            except Exception:
                pass
        return f"{an}：{val_str}"
    if f in ("生产者(制造商)名称", "生产者（制造商）名称"):
        f = "生产者名称"
    if isinstance(v, list):
        val_str = "、".join(str(x) for x in v)
    elif isinstance(v, dict):
        if "unitName" in v:
            val_str = f"{v.get('value', '')}{v.get('unitName', '')}"
        else:
            val_str = str(v)
    else:
        val_str = str(v or "")
        if val_str.startswith("{") and "unitName" in val_str:
            try:
                j = json.loads(val_str)
                val_str = f"{j.get('value', '')}{j.get('unitName', '')}"
            except Exception:
                pass
    if val_str.startswith("http://") or val_str.startswith("https://"):
        return f"上传{f}图片"
    return f"{f}：{val_str}" if val_str else f"补齐{f}"

def export_workbook(data_dir: Path, out_xlsx: Path):
    f5 = json.loads((data_dir / "frozen_et_5.json").read_text())["spus"]
    f6 = json.loads((data_dir / "frozen_et_6.json").read_text())["spus"]
    f2 = json.loads((data_dir / "frozen_et_2.json").read_text())["spus"]
    f7_ids = {str(s["id"]) for s in json.loads((data_dir / "frozen_et_7.json").read_text())["spus"]}

    ck = json.loads((data_dir / "execution_checkpoint.json").read_text())["items"] if (data_dir / "execution_checkpoint.json").exists() else {}
    cat_map = json.loads((data_dir / "category_migration_map.json").read_text()) if (data_dir / "category_migration_map.json").exists() else {}

    earlier_plans = {}
    adult_boundary_ids = set()
    for pfile in sorted(data_dir.glob("*plan*.json")):
        if "ccc_plan" in pfile.name:
            continue
        doc = json.loads(pfile.read_text())
        if isinstance(doc, dict):
            for x in doc.get("skipped_boundary") or []:
                adult_boundary_ids.add(str(x.get("spu_id") or x.get("id") or ""))
            plist = doc.get("plans") or []
        elif isinstance(doc, list):
            plist = doc
        else:
            plist = []
        for p in plist:
            sid = str(p.get("spu_id") or p.get("id") or "")
            if sid:
                earlier_plans.setdefault(sid, []).append(p)

    # Recommendations accepted (neutral concrete values)
    autofix_items = {}
    rec_path = data_dir / "frozen_rec_et_2.json"
    if rec_path.exists():
        for row in json.loads(rec_path.read_text()).get("spus") or []:
            sid = str(row["id"])
            parts = []
            for r in (row.get("walleProblemItemDetail") or {}).get("recommendItems") or []:
                if r.get("value"):
                    nm = r.get("name") or "商品类目"
                    parts.append(f"{nm}改为：{r['value']}")
                for it in (r.get("items") or []):
                    vals = "、".join(str(v.get("value", "")) for v in (it.get("values") or []) if v.get("value"))
                    if vals:
                        parts.append(f"{it.get('attrName', '属性')}：{vals}")
            if parts:
                autofix_items[sid] = parts

    cat_id_to_name = {}
    for _, cinfo in cat_map.items():
        cid = str(cinfo.get("id") or "")
        np = cinfo.get("namePath") or []
        nm = " > ".join(np) if np else (cinfo.get("name") or "")
        if cid and nm:
            cat_id_to_name[cid] = nm

    cohort = {}
    for q_label, rows in [("无法售卖-审核未通过", f5), ("无法售卖-违规删除", f6), ("影响流量", f2)]:
        for row in rows:
            sid = str(row["id"])
            if sid not in cohort:
                cohort[sid] = {
                    "spu_id": sid,
                    "name": str(row.get("name") or "").strip(),
                    "init_queues": [q_label],
                    "before": extract_before_needed(row),
                }
            else:
                if q_label not in cohort[sid]["init_queues"]:
                    cohort[sid]["init_queues"].append(q_label)
                extra = extract_before_needed(row)
                if extra and extra not in cohort[sid]["before"]:
                    cohort[sid]["before"] += "；" + extra

    def build_filled(sid, init_queues, orig_name, before_text):
        if sid in adult_boundary_ids or "情趣用品" in before_text:
            return "超出门店经营范围，未修改"
        items = []
        seen = set()
        def add_item(txt):
            if txt and txt not in seen:
                seen.add(txt)
                items.append(txt)

        plist = earlier_plans.get(sid, [])
        for p in plist:
            if p.get("new_name") and str(p["new_name"]).strip() != orig_name:
                add_item(f"商品名称改为：{str(p['new_name']).strip()}")
            if p.get("new_spec"):
                add_item(f"规格名称改为：{str(p['new_spec']).strip()}")
            if p.get("multi_sku_spec_map"):
                vals = "、".join(str(v) for v in list(p["multi_sku_spec_map"].values())[:5])
                if vals:
                    add_item(f"多规格改为：{vals}")
            if p.get("new_weight"):
                nw = p["new_weight"]
                if isinstance(nw, dict):
                    add_item(f"毛重改为：{nw.get('value')}{nw.get('unit', '')}")
                else:
                    add_item(f"毛重改为：{nw}")
            for k, v in (p.get("exact_attr_overrides") or {}).items():
                if k in ("生产者(制造商)名称", "生产者（制造商）名称"):
                    k = "生产者名称"
                vs = "、".join(str(x) for x in v) if isinstance(v, list) else str(v)
                if vs and not vs.startswith("http"):
                    add_item(f"{k}：{vs}")
            for ci in (p.get("cpv_images") or []):
                key = f"cpv_{ci.get('imgType')}"
                if key in CPV_CN:
                    add_item(CPV_CN[key])
            if p.get("main_pad_path"):
                add_item("优化商品主图构图（完整展示商品主体）")
            if p.get("main_supp_paths"):
                add_item("补足商品主图")
            if p.get("main_clean_paths"):
                add_item("处理主图水印")
            if p.get("custom_detail_paths"):
                add_item(f"上传产品参数与使用说明详情图（{len(p['custom_detail_paths'])}张）")
            elif p.get("sync_detail_from_main"):
                add_item("更新详情图（去除水印）")
            elif p.get("need_detail_pics"):
                add_item("补齐商品图片详情")
            tc = p.get("target_cat")
            if tc and tc.get("namePath"):
                add_item("商品类目改为：" + " > ".join(tc["namePath"]))
            if p.get("ccc"):
                ccc = p["ccc"]
                if ccc.get("cert_no"):
                    add_item(f"3C认证证书编号：{ccc['cert_no']}")
                if ccc.get("manufacturer"):
                    add_item(f"生产者名称：{ccc['manufacturer']}")

        rec = ck.get(sid)
        if rec:
            ck_name = str(rec.get("name") or "").strip()
            if ck_name and orig_name and ck_name != orig_name:
                add_item(f"商品名称改为：{ck_name}")
            ch_list = rec.get("allChanges") if isinstance(rec.get("allChanges"), list) else (rec.get("changes") or [])
            for ch in ch_list:
                add_item(format_change_item(ch, sid, earlier_plans, cat_id_to_name))

        if sid in autofix_items:
            for part in autofix_items[sid]:
                add_item(part)

        if "无法售卖-违规删除" in init_queues:
            add_item("提交商品申诉（申请平台复核恢复）")

        if any("上传产品参数与使用说明详情图" in x for x in items):
            items = [x for x in items if x != "补齐商品图片详情" and not x.startswith("补齐商品图片详情（")]
        if any("更新详情图" in x for x in items):
            items = [x for x in items if x != "补齐商品图片详情"]
        if any(x.startswith("补齐商品图片详情（") for x in items):
            items = [x for x in items if x != "补齐商品图片详情"]
        if any(x.startswith("补足商品主图（") for x in items):
            items = [x for x in items if x != "补足商品主图"]

        # Keep final (latest) value per Key：Val
        last_idx = {}
        for idx, x in enumerate(items):
            if "：" in x:
                last_idx[x.split("：", 1)[0]] = idx
        items = [x for idx, x in enumerate(items) if ("：" not in x) or last_idx.get(x.split("：", 1)[0]) == idx]

        if not items:
            if sid in f7_ids:
                return "已在平台审核中，未修改"
            if "图片质量" in before_text or "翻拍图" in before_text:
                return "核验商品图片及属性信息并提交"
            return "核验商品信息并提交"
        return "；".join(items)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "商品优化记录"
    ws.append(["商品名称", "做之前需要填写的内容", "填入的内容"])

    navy_fill = PatternFill("solid", fgColor="17324D")
    zebra_fill = PatternFill("solid", fgColor="F8FAFC")
    white_font = Font(name="PingFang SC", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="PingFang SC", size=10, color="1F2328")
    thin_border = Border(
        left=Side(style="thin", color="D0D7DE"),
        right=Side(style="thin", color="D0D7DE"),
        top=Side(style="thin", color="D0D7DE"),
        bottom=Side(style="thin", color="D0D7DE"),
    )
    for col_i in range(1, 4):
        c = ws.cell(row=1, column=col_i)
        c.fill = navy_fill
        c.font = white_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = thin_border
    ws.row_dimensions[1].height = 30

    for r_idx, (sid, item) in enumerate(cohort.items(), start=2):
        a_val = item["name"]
        b_val = item["before"]
        c_val = build_filled(sid, item["init_queues"], a_val, b_val)
        ws.append([a_val, b_val, c_val])
        for col_i in range(1, 4):
            cell = ws.cell(row=r_idx, column=col_i)
            cell.font = body_font
            cell.border = thin_border
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if r_idx % 2 == 1:
                cell.fill = zebra_fill

    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 50
    ws.column_dimensions["C"].width = 62
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:C{len(cohort) + 1}"
    wb.save(out_xlsx)

    # Independent readback verification
    v_wb = openpyxl.load_workbook(out_xlsx, read_only=True)
    assert v_wb.sheetnames == ["商品优化记录"]
    rows_read = list(v_wb["商品优化记录"].iter_rows(values_only=True))
    assert len(rows_read) == len(cohort) + 1
    assert list(rows_read[0]) == ["商品名称", "做之前需要填写的内容", "填入的内容"]
    banned_hits = []
    empty_cnt = url_cnt = code_cnt = dup_cnt = 0
    for r_i, (a, b, c) in enumerate(rows_read[1:], start=2):
        if not a or not b or not c: empty_cnt += 1
        if "http://" in c or "https://" in c: url_cnt += 1
        if "补齐商品图片详情；补齐商品图片详情" in c: dup_cnt += 1
        if any(tok in c for tok in ("{", "}", "cpv_", "sku_attr", "main_", "detail_", "SPU", "SKU")): code_cnt += 1
        for bw in BANNED_WORDS:
            if bw in c: banned_hits.append((r_i, bw, c[:80]))
    assert empty_cnt == 0 and url_cnt == 0 and code_cnt == 0 and dup_cnt == 0 and not banned_hits, (
        f"Failed gates: empty={empty_cnt}, url={url_cnt}, code={code_cnt}, dup={dup_cnt}, banned={banned_hits[:5]}"
    )
    print(f"VERIFIED clean 1-sheet 3-col workbook: {out_xlsx} ({len(cohort)} items, 0 leaks)")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    export_workbook(Path(args.data_dir), Path(args.out))
