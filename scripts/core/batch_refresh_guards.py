#!/usr/bin/env python3
"""Deterministic guards for batch title/main-image refresh, Meituan direct category-attribute backfill,
cross-batch secondary deduplication, and atomic Excel workbook verification (v1.9.9).
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any, Iterable


WEAK_HOOKS = frozenset({
    "品质好物",
    "优选好物",
    "精选好物",
    "日常必备",
    "居家必备",
    "实用好物",
    "热销推荐",
    "店长推荐",
    "爆款推荐",
    "好物推荐",
    "品质之选",
    "精选推荐",
})

# Homonym-safe stationery matcher:
# - 蜡笔(?!小新): prevents anime collab car stickers/dolls from matching crayon
# - 铅笔(?!裙|裤): prevents pencil skirts/pants from matching wooden pencil
# - 橡皮(?!筋|绳|圈|树|管|手套): prevents hair ties / rubber gloves from matching eraser
# - 信封(?!包): prevents envelope handbags from matching paper envelopes
# - qualified 替芯: prevents mop refills / razor refills from matching pen refills
STATIONERY_NOUN_RE = re.compile(
    r"(?:中性笔|圆珠笔|走珠笔|宝珠笔|签字笔|钢笔|荧光笔|白板笔|记号笔|水彩笔|马克笔|自动铅笔|"
    r"铅笔(?!裙|裤)|蜡笔(?!小新)|油画棒|橡皮(?!筋|绳|圈|树|管|手套)|修正带|涂改液|尺子|三角尺|量角器|圆规|"
    r"笔记本|练习本|作业本|软抄本|硬抄本|便利贴|便签纸|复印纸|打印纸|草稿纸|活页本|活页纸|"
    r"文件夹|资料册|档案袋|档案盒|风琴包|文件袋|笔袋|文具盒|笔筒|书立|订书机|订书针|回形针|长尾夹|工字钉|图钉|"
    r"固体胶|胶棒|液体胶|墨水|墨囊|印泥|印台|信封(?!包)|奖状|字帖|画本|素描纸|"
    r"(?:中性笔|圆珠笔|钢笔|水笔|走珠笔|宝珠笔|签字笔|荧光笔|白板笔|记号笔|铅笔|笔)替芯)"
)

STATIONERY_CATEGORY_RE = re.compile(r"(?:文具|办公用品|书写工具|本册纸品|学生用品|财会用品|画具画材)")

REGULATED_NO_HOOK_RE = re.compile(
    r"(?:医疗器械|医用|体温计|血压计|血糖仪|雾化器|助听器|轮椅|拐杖|康复护具|创可贴|碘伏|酒精棉|"
    r"避孕套|安全套|验孕|早孕|槟榔|香烟|烟草|电子烟|雪茄|婴幼儿配方|一段奶粉|二段奶粉|三段奶粉|1段奶粉|2段奶粉|3段奶粉)"
)

FRESH_BULK_RE = re.compile(r"(?:散装称重|鲜活现杀|活鱼|活虾|现切果切)")

LEADING_HOOK_RE = re.compile(r"^\s*【([^【】]+)】\s*(.*)$")

# Masks glued model tokens like H2套装, VDS10升级柄, A4文件夹, 3M胶带, 5V2A before spec extraction
GLUED_MODEL_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{1,6}\d{1,4}(?=[套升件支个包盒袋片只双副把卷粒米克瓦伏安A-Za-z])")

POWERED_ITEM_RE = re.compile(
    r"(?:电动|充电|锂电|插电|电钻|电锤|电锯|角磨机|热熔胶枪|电烙铁|吹风机|电风扇|热水壶|电水壶|"
    r"养生壶|台灯|夜灯|排插|插座|插线板|转换器|数据线|充电器|充电宝|移动电源|鼠标|键盘|耳机|音箱|电池)"
)

POWER_ONLY_ATTR_RE = re.compile(r"^(?:供电方式|电源类型|额定功率|额定电压|是否变频|电源线长|电池容量)$")
CART_ITEM_RE = re.compile(r"(?:推车|拉车|买菜车|营地车|平板车|搬运车|拖车|行李车)")
CART_ONLY_ATTR_RE = re.compile(r"^(?:车板材质|车轮材质|最大承重|车轮数量)$")

PROTECTED_3C_OR_LEGAL_ATTR_RE = re.compile(
    r"(?:统一社会信用代码|3C认证证书编号|CCC认证编号|生产许可证编号|卫生许可证号|"
    r"医疗器械注册证号|医疗器械备案号|化妆品备案编号|批准文号|生产厂家名称|生产者.*名称|生产企业名称|生产日期)"
)

NON_REFILLABLE_PEN_RE = re.compile(r"(?:巨能写|直液式|一次性)")


def classify_title_hook_mode(title: str, category_name: str = "") -> dict[str, Any]:
    """Automatically route general retail items to leading 【2-5字核心卖点】 hooks while exempting
    stationery/office, regulated medical/tobacco/betel-nut/infant-formula, and bulk fresh produce.
    """
    raw_title = (title or "").strip()
    raw_cat = (category_name or "").strip()
    merged = f"{raw_cat} {raw_title}"

    if REGULATED_NO_HOOK_RE.search(merged):
        return {"use_hook": False, "reason": "regulated_category_exempt"}
    if FRESH_BULK_RE.search(merged):
        return {"use_hook": False, "reason": "fresh_bulk_exempt"}
    if STATIONERY_CATEGORY_RE.search(raw_cat) or STATIONERY_NOUN_RE.search(raw_title):
        return {"use_hook": False, "reason": "stationery_standard_format"}
    return {"use_hook": True, "reason": "general_retail_auto_hook"}


def normalize_leading_hook_spacing(title: str) -> str:
    """Collapse any stray spaces after a leading 【...】 hook and prevent accidental whitespace drift."""
    raw = (title or "").strip()
    match = LEADING_HOOK_RE.match(raw)
    if not match:
        return raw
    hook, rest = match.group(1).strip(), match.group(2).strip()
    return f"【{hook}】{rest}"


def validate_and_normalize_hook_title(
    title: str,
    used_hooks: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Validate leading 【2-5字核心卖点】 hook quality: length, weak-hook ban, digit ban, no double brackets,
    and store-level recent hook deduplication.
    """
    normalized = normalize_leading_hook_spacing(title)
    errors: list[str] = []
    match = LEADING_HOOK_RE.match(normalized)
    if not match:
        return {
            "ok": False,
            "normalized_title": normalized,
            "hook": None,
            "errors": ["missing_leading_hook"],
        }

    hook, rest = match.group(1), match.group(2)
    if rest.startswith("【"):
        errors.append("double_leading_hook")
    if not (2 <= len(hook) <= 5):
        errors.append("hook_length_out_of_range")
    if hook in WEAK_HOOKS:
        errors.append("weak_generic_hook")
    if re.search(r"\d", hook):
        errors.append("unverified_digit_in_hook")
    if used_hooks is not None and hook in set(used_hooks):
        errors.append("duplicate_store_hook")

    return {
        "ok": not errors,
        "normalized_title": normalized,
        "hook": hook,
        "errors": errors,
    }


def strip_glued_model_tokens(text: str) -> str:
    """Mask glued alphanumeric model prefixes (e.g. H2套装, VDS10升级柄, A4文件夹) so downstream quantity/volume
    extractors never misread model numbers as '2套', '10升', or '4件'.
    """
    return GLUED_MODEL_TOKEN_RE.sub(" ", text or "")


def resolve_category_unit_badge(title: str, category_name: str = "") -> str:
    """Return category-accurate single-item unit badge instead of defaulting everything to '1个'."""
    merged = f"{category_name or ''} {title or ''}"
    if re.search(r"(?:套装|组合装|套尺|套盒)", merged):
        return "1套"
    if re.search(r"(?:眼镜|老花镜|墨镜|太阳镜|泳镜|护目镜|耳塞|对联|扑克|羽毛球拍)", merged):
        return "1副"
    if re.search(r"(?:拖鞋|凉鞋|运动鞋|板鞋|帆布鞋|皮鞋|靴|袜|手套|护膝|护腕|袖套|鞋垫|筷子)", merged):
        return "1双"
    if re.search(r"(?:剪刀|美工刀|菜刀|水果刀|雨伞|晴雨伞|太阳伞|螺丝刀|扳手|钳子|锤子|卷尺|扫把|拖把|刷子|梳子|扇子)", merged):
        return "1把"
    if re.search(r"(?:胶带|双面胶|美纹纸|保鲜膜|垃圾袋.*卷|卷纸|卫生纸.*卷|铝箔纸)", merged):
        return "1卷"
    if re.search(r"(?:纽扣电池|CR2032|CR2025|CR2016)", merged, flags=re.IGNORECASE):
        return "1粒"
    if STATIONERY_NOUN_RE.search(merged) and re.search(r"笔", merged):
        return "1支"
    return "1个"


def build_positive_only_image_repair_prompt(
    target_headline: str,
    structure_locks: Iterable[str] | None = None,
) -> str:
    """Construct a positive-only repair prompt stating ONLY the exact target text and physical locks,
    never mentioning prior misspellings or wrong structures.
    """
    locks = [item.strip() for item in (structure_locks or []) if item and item.strip()]
    parts = [
        "严格以上传的参考商品实拍图为准，1:1还原商品真实外观结构、材质与配色。",
        f"画面主标题清晰准确印简体中文“{target_headline.strip()}”，字体笔画端正无变形。",
    ]
    parts.extend(locks)
    return " ".join(parts)


def audit_repair_prompt_no_negative_echo(prompt: str, wrong_strings: Iterable[str]) -> list[str]:
    """Return any forbidden prior wrong/misspelled tokens accidentally echoed inside a repair prompt."""
    text = prompt or ""
    leaked: list[str] = []
    for token in wrong_strings:
        cleaned = (token or "").strip()
        if cleaned and cleaned in text:
            leaked.append(cleaned)
    return leaked


def should_skip_meituan_backfill_attr(
    attr_name: str,
    is_required: bool,
    title: str = "",
    category_name: str = "",
    has_3c_context: bool = False,
) -> tuple[bool, str]:
    """Guard non-required Meituan category attributes against:
    1) Iron Law 3: 3C / unified social credit code / license / manufacturer / production date consistency traps;
    2) Shared-category irrelevant subtype attributes (e.g. '供电方式=插电式' on manual hand tools).
    """
    name = (attr_name or "").strip()
    if is_required:
        return (False, "required_attr")

    if PROTECTED_3C_OR_LEGAL_ATTR_RE.search(name):
        reason = "protected_3c_consistency_guard" if has_3c_context else "protected_legal_or_manufacturer_guard"
        return (True, reason)

    merged = f"{category_name or ''} {title or ''}"
    if POWER_ONLY_ATTR_RE.search(name) and not POWERED_ITEM_RE.search(merged):
        return (True, "irrelevant_power_attr_on_non_powered_item")

    if CART_ONLY_ATTR_RE.search(name) and not CART_ITEM_RE.search(merged):
        return (True, "irrelevant_cart_attr_on_non_cart_item")

    return (False, "eligible")


def infer_pen_refillable(title: str) -> str | None:
    """Deterministically map direct-liquid / high-capacity / disposable pens to '不可换芯'."""
    if NON_REFILLABLE_PEN_RE.search(title or ""):
        return "不可换芯"
    return None


def classify_meituan_direct_save_blocker(
    detail_snapshot: dict[str, Any],
    prevalidate_error: str = "",
) -> str | None:
    """Identify objective store-side blockers so automation never falsifies barcodes or misreports
    audit-rejected locked SPUs as persisted.
    """
    sell_status = detail_snapshot.get("sellStatus", detail_snapshot.get("sell_status"))
    audit_status = detail_snapshot.get("auditStatus", detail_snapshot.get("audit_status"))
    audit_state = detail_snapshot.get("auditState", detail_snapshot.get("audit_state"))
    if (sell_status == 1 and audit_status == 3) or audit_state == 5:
        return "blocked_audit_rejected_lock"

    err = (prevalidate_error or "").strip()
    if err and re.search(r"(?:条形码|条码|upc)", err, flags=re.IGNORECASE):
        return "blocked_preexisting_barcode"
    return None


def _norm_token(value: Any) -> str:
    text = str(value or "").strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    return text


def deduplicate_cross_batch_items(
    candidates: Iterable[dict[str, Any]],
    processed_records: Iterable[dict[str, Any]] = (),
) -> dict[str, list[dict[str, Any]]]:
    """Deduplicate multi-filter store items (售卖中 + 部分售罄 + 已下架) against prior batches using:
    1) Primary `spu_id` match;
    2) Secondary `(barcode, sku_code)` match (catches deleted-and-recreated SPUs with new SPU IDs).
    """
    seen_spus: set[str] = set()
    seen_barcode_sku: set[tuple[str, str]] = set()

    for rec in processed_records:
        spu = _norm_token(rec.get("spu_id") or rec.get("spuId"))
        barcode = _norm_token(rec.get("barcode") or rec.get("upc"))
        sku_code = _norm_token(rec.get("sku_code") or rec.get("skuCode") or rec.get("store_code"))
        if spu:
            seen_spus.add(spu)
        if barcode and sku_code:
            seen_barcode_sku.add((barcode, sku_code))

    batch_spus: set[str] = set()
    batch_barcode_sku: set[tuple[str, str]] = set()
    kept: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []

    for item in candidates:
        spu = _norm_token(item.get("spu_id") or item.get("spuId"))
        barcode = _norm_token(item.get("barcode") or item.get("upc"))
        sku_code = _norm_token(item.get("sku_code") or item.get("skuCode") or item.get("store_code"))

        reason: str | None = None
        if spu and spu in seen_spus:
            reason = "prior_batch_spu_id"
        elif barcode and sku_code and (barcode, sku_code) in seen_barcode_sku:
            reason = "prior_batch_barcode_and_sku_code"
        elif spu and spu in batch_spus:
            reason = "current_batch_spu_id"
        elif barcode and sku_code and (barcode, sku_code) in batch_barcode_sku:
            reason = "current_batch_barcode_and_sku_code"

        if reason:
            duplicates.append({**item, "dedup_reason": reason})
            continue

        if spu:
            batch_spus.add(spu)
        if barcode and sku_code:
            batch_barcode_sku.add((barcode, sku_code))
        kept.append(item)

    return {"kept": kept, "duplicates": duplicates}


def atomic_verify_xlsx_zip(path: str | Path) -> bool:
    """Verify an .xlsx file is a non-corrupt ZIP package containing standard OOXML workbook parts."""
    target = Path(path)
    if not target.is_file() or target.stat().st_size == 0:
        return False
    if not zipfile.is_zipfile(target):
        return False
    try:
        with zipfile.ZipFile(target, "r") as zf:
            if zf.testzip() is not None:
                return False
            names = set(zf.namelist())
            return "[Content_Types].xml" in names and "xl/workbook.xml" in names
    except (zipfile.BadZipFile, OSError):
        return False
