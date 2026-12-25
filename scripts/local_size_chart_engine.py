#!/usr/bin/env python3
"""
【业务说明书：跨平台尺码表（pictureType=14）零成本本地精准识别与参数化生成引擎】
核心职责：
1. 精准识别（inspect）：自动识别审核报“缺少尺码表”、槽位为空、门店自定义隐藏空槽，以及已有尺码表是否为
   无效伪图（如“如何挑选袜子/如何选D数/成分配比/AI生成水印/他牌商标”或缺少真实尺码与身体维度参数）。
2. 本地零成本参数化生成（generate）：按 17 大服饰鞋靴配饰品类与真实 SKU 规格（码段/体重/罩杯/数字腰围/鞋码/
   童装身高/均码双档）本地渲染 1080×1080 纯白底高清表格 JPEG，0 外部付费生图 API 消耗。
3. 奥丁 OCR 敏感词硬防线：严禁将原商品营销/敏感词写入副标题，全部渲染文字先过敏感词门禁再落盘，并输出
   SHA-256 校验与可直接对接牵牛花 / 美团直连回传的标准化清单。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageStat
except ImportError:  # pragma: no cover - graceful degradation for inspect-only environments
    Image = None  # type: ignore[assignment]
    ImageDraw = None  # type: ignore[assignment]
    ImageFont = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]
    ImageStat = None  # type: ignore[assignment]


SCRIPTS_DIR = Path(__file__).resolve().parent
VISION_OCR_SWIFT = SCRIPTS_DIR / "vision_ocr.swift"

CANVAS_SIZE = (1080, 1080)
MIN_VALID_IMAGE_SIDE = 400
MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024

SIZE_ORDER = ["XXS", "XS", "S", "M", "L", "XL", "2XL", "3XL", "4XL", "5XL"]
SIZE_RANK = {size: index for index, size in enumerate(SIZE_ORDER)}

# Platform abnormal signals that indicate a missing or rejected size chart.
MISSING_SIZE_CHART_AUDIT_TOKENS = (
    "缺少尺码表",
    "【尺码表】缺失",
    "尺码表缺失",
    "无尺码表",
    "尺码表不清晰",
    "尺码表不符",
    "请补充尺码表",
    "补充尺码表",
)

# OCR tokens verifying an existing image is a genuine size chart table.
VALID_SIZE_TOKEN_RE = re.compile(
    r"(?:尺码|码数|均码|身高|体重|建议体重|(?<![a-z])(?:xxs|xs|s|m|l|xl|2xl|xxl|3xl|4xl)(?![a-z])|"
    r"(?<!\d)(?:2[5-9]|3[0-9]|4[0-6])码|(?:65|70|75|80|85|90|95)[a-f]|(?:80|90|100|110|120|130|140|150|160)cm)",
    re.IGNORECASE,
)
VALID_DIMENSION_TOKEN_RE = re.compile(
    r"(?:胸围|衣长|肩宽|袖长|腰围|臀围|裤长|裙长|大腿围|鞋码|脚长|掌宽|掌围|头围|腿围|罩杯|下胸围|上胸围|外径|直径|肩带宽度|内长|帽深|臂围)",
    re.IGNORECASE,
)
VALID_UNIT_OR_RANGE_RE = re.compile(
    r"(?:\d{2,3}\s*[-~—到/]\s*\d{2,3}|cm|厘米|斤|kg|码)",
    re.IGNORECASE,
)

# Decoy / watermark / non-size-chart patterns caught in real Meituan audit rejections.
DECOY_OR_WATERMARK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ai_watermark", re.compile(r"ai\s*生成|ai\s*绘制|aigc|即梦\s*ai|豆包\s*ai|可灵\s*ai", re.IGNORECASE)),
    ("decoy_selection_guide", re.compile(r"如何挑选|挑选攻略|选袜攻略|如何选\s*d\s*数|d\s*数对照|厚度对照", re.IGNORECASE)),
    ("decoy_generic_placeholder", re.compile(r"售后说明|联系客服|正品保障|假一赔十|发货说明", re.IGNORECASE)),
    ("decoy_material_ratio_only", re.compile(r"成分配比|洗涤保养说明", re.IGNORECASE)),
]

# Odin image-OCR safety guard: never render marketing, sensual, absolute, or medical claim words.
ODIN_FORBIDDEN_IMAGE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("sensual_marketing", re.compile(r"纯欲|性感|诱惑|情趣|挑逗|露骨|私密诱惑|魅惑|欲女|爆乳|显大|聚拢神器", re.IGNORECASE)),
    ("absolute_ad_law", re.compile(r"全网第[一1]|销量第[一1]|顶级|最[强佳好高优]|绝对|100%有效|神器", re.IGNORECASE)),
    ("medical_claim", re.compile(r"根治|疗效|治疗|消炎|杀菌率|药用", re.IGNORECASE)),
    ("ai_watermark", re.compile(r"ai\s*生成|aigc|watermark", re.IGNORECASE)),
]

# Cross-platform CJK font candidate list: (path, bold_index, regular_index)
FONT_CANDIDATES: list[tuple[str, int, int]] = [
    # macOS
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2, 0),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 0, 0),
    ("/System/Library/Fonts/STHeiti Light.ttc", 0, 0),
    ("/System/Library/Fonts/Supplemental/Songti.ttc", 0, 0),
    ("/Library/Fonts/Arial Unicode.ttf", 0, 0),
    # Linux (Ubuntu / Debian / CentOS / Alpine)
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0, 0),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0, 0),
    ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 0, 0),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0, 0),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0, 0),
    ("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf", 0, 0),
    # Windows
    ("C:/Windows/Fonts/msyhbd.ttc", 0, 0),
    ("C:/Windows/Fonts/msyh.ttc", 0, 0),
    ("C:/Windows/Fonts/simhei.ttf", 0, 0),
]

_FONT_CACHE: dict[tuple[str, int, bool], Any] = {}
_RESOLVED_FONTS: tuple[tuple[str, int], tuple[str, int]] | None = None

# Standard sizing lookup tables
WOMEN_TOP: dict[str, tuple[str, ...]] = {
    "XS": ("58", "90", "40", "55", "150-158", "70-85"),
    "S": ("60", "94", "42", "57", "155-162", "80-95"),
    "M": ("62", "98", "44", "58", "158-166", "95-110"),
    "L": ("64", "102", "46", "59", "162-170", "110-125"),
    "XL": ("66", "106", "48", "60", "165-173", "125-140"),
    "2XL": ("68", "110", "50", "61", "168-176", "140-155"),
    "3XL": ("70", "114", "52", "62", "170-178", "155-175"),
    "4XL": ("72", "118", "54", "63", "172-180", "175-195"),
}
MEN_TOP: dict[str, tuple[str, ...]] = {
    "S": ("66", "100", "44", "21", "160-168", "95-115"),
    "M": ("68", "104", "46", "22", "165-173", "110-130"),
    "L": ("70", "108", "48", "23", "170-178", "125-145"),
    "XL": ("72", "112", "50", "24", "173-182", "140-160"),
    "2XL": ("74", "116", "52", "25", "176-185", "155-175"),
    "3XL": ("76", "120", "54", "26", "178-188", "170-195"),
    "4XL": ("78", "124", "56", "27", "180-190", "190-215"),
    "5XL": ("80", "128", "58", "28", "182-192", "210-235"),
}
WOMEN_DRESS: dict[str, tuple[str, ...]] = {
    "XS": ("80", "80", "62", "86", "150-158", "70-85"),
    "S": ("82", "84", "66", "90", "155-162", "80-95"),
    "M": ("84", "88", "70", "94", "158-166", "95-110"),
    "L": ("86", "92", "74", "98", "162-170", "110-125"),
    "XL": ("88", "96", "78", "102", "165-173", "125-140"),
    "2XL": ("90", "100", "82", "106", "168-176", "140-155"),
    "3XL": ("92", "104", "86", "110", "170-178", "155-175"),
}
WOMEN_SET: dict[str, tuple[str, ...]] = {
    "XS": ("58", "90", "90", "58-78", "92", "70-85"),
    "S": ("60", "94", "92", "60-82", "96", "80-95"),
    "M": ("62", "98", "94", "62-86", "100", "95-110"),
    "L": ("64", "102", "96", "66-90", "104", "110-125"),
    "XL": ("66", "106", "98", "70-94", "108", "125-140"),
    "2XL": ("68", "110", "100", "74-98", "112", "140-155"),
    "3XL": ("70", "114", "102", "78-102", "116", "155-175"),
    "4XL": ("72", "118", "104", "82-106", "120", "175-195"),
    "5XL": ("74", "122", "106", "86-110", "124", "195-215"),
}
WOMEN_PANTS: dict[str, tuple[str, ...]] = {
    "XS": ("96", "60", "90", "54", "70-85"),
    "S": ("98", "64", "94", "56", "80-95"),
    "M": ("99", "68", "98", "58", "95-110"),
    "L": ("100", "72", "102", "60", "110-125"),
    "XL": ("101", "76", "106", "62", "125-140"),
    "2XL": ("102", "80", "110", "64", "140-155"),
    "3XL": ("103", "84", "114", "66", "155-175"),
    "4XL": ("104", "88", "118", "68", "175-195"),
    "5XL": ("105", "92", "122", "70", "195-215"),
}
MEN_PANTS: dict[str, tuple[str, ...]] = {
    "S": ("98", "72", "96", "56", "95-115"),
    "M": ("100", "76", "100", "58", "110-130"),
    "L": ("102", "80", "104", "60", "125-145"),
    "XL": ("104", "84", "108", "62", "140-160"),
    "2XL": ("106", "88", "112", "64", "155-175"),
    "3XL": ("108", "92", "116", "66", "170-195"),
    "4XL": ("110", "96", "120", "68", "190-215"),
    "5XL": ("112", "100", "124", "70", "210-235"),
}
WOMEN_BRA: dict[str, tuple[str, ...]] = {
    "XS": ("30 / 65AB", "63-67", "73-79", "70-85"),
    "S": ("32 / 70AB", "68-72", "78-84", "80-95"),
    "M": ("34 / 75AB", "73-77", "83-89", "95-110"),
    "L": ("36 / 80AB", "78-82", "88-94", "110-125"),
    "XL": ("38 / 85BC", "83-87", "93-101", "125-140"),
    "2XL": ("40 / 90BC", "88-92", "98-106", "140-155"),
    "3XL": ("42 / 95CD", "93-97", "105-114", "155-175"),
}
WOMEN_SWIM: dict[str, tuple[str, ...]] = {
    "S": ("150-160", "80-92", "70AB-75A", "60-66", "84-90"),
    "M": ("155-165", "88-100", "70ABC-75AB", "64-72", "88-94"),
    "L": ("160-168", "100-115", "75ABC-80AB", "70-78", "92-98"),
    "XL": ("163-173", "115-130", "80ABC-85BC", "76-84", "96-104"),
    "2XL": ("165-176", "130-145", "85BC-90CD", "82-90", "102-110"),
    "3XL": ("168-178", "145-165", "90CD-95CD", "88-96", "108-116"),
}
WOMEN_BRIEF: dict[str, tuple[str, ...]] = {
    "S": ("58-66", "80-88", "75-90"),
    "M": ("64-72", "86-94", "85-105"),
    "L": ("70-78", "92-100", "100-120"),
    "XL": ("76-84", "98-106", "115-135"),
    "2XL": ("82-92", "104-114", "130-155"),
    "3XL": ("90-100", "112-122", "150-175"),
}
MEN_BRIEF: dict[str, tuple[str, ...]] = {
    "M": ("70-78", "88-96", "100-120"),
    "L": ("76-84", "94-102", "115-135"),
    "XL": ("82-90", "100-108", "130-155"),
    "2XL": ("88-96", "106-114", "150-175"),
    "3XL": ("94-104", "112-122", "170-195"),
    "4XL": ("102-112", "120-130", "190-215"),
}
NUM_PANTS: dict[int, tuple[str, ...]] = {
    25: ("96", "62", "88", "53", "75-85"),
    26: ("97", "65", "91", "54", "82-92"),
    27: ("98", "68", "94", "55", "90-100"),
    28: ("99", "71", "97", "56", "98-108"),
    29: ("100", "74", "100", "58", "106-116"),
    30: ("101", "77", "103", "59", "115-128"),
    31: ("102", "80", "106", "60", "125-138"),
    32: ("103", "83", "109", "62", "135-150"),
    33: ("104", "86", "112", "63", "148-162"),
    34: ("105", "89", "115", "65", "160-175"),
    36: ("106", "94", "120", "67", "175-195"),
    38: ("107", "99", "125", "69", "190-210"),
}
EU_SHOES: dict[int, tuple[str, str]] = {
    35: ("22.5", "22.0-22.5"),
    36: ("23.0", "22.5-23.0"),
    37: ("23.5", "23.0-23.5"),
    38: ("24.0", "23.5-24.0"),
    39: ("24.5", "24.0-24.5"),
    40: ("25.0", "24.5-25.0"),
    41: ("25.5", "25.0-25.5"),
    42: ("26.0", "25.5-26.0"),
    43: ("26.5", "26.0-26.5"),
    44: ("27.0", "26.5-27.0"),
    45: ("27.5", "27.0-27.5"),
    46: ("28.0", "27.5-28.0"),
}
KIDS_HEIGHT: dict[int, tuple[str, ...]] = {
    80: ("73-80", "16-20", "35", "54", "45"),
    90: ("80-90", "20-25", "38", "58", "50"),
    100: ("90-100", "25-30", "41", "62", "55"),
    110: ("100-110", "30-36", "44", "66", "61"),
    120: ("110-120", "36-44", "47", "70", "67"),
    130: ("120-130", "44-52", "51", "74", "73"),
    140: ("130-140", "52-62", "55", "78", "79"),
    150: ("140-150", "62-74", "59", "84", "85"),
    160: ("150-160", "74-88", "63", "90", "91"),
}

COLOR_WORDS = (
    "黑色", "白色", "灰色", "粉色", "蓝色", "红色", "杏色", "卡其", "棕色", "咖色",
    "绿色", "紫色", "黄色", "米色", "燕麦", "肤色", "深灰", "浅灰", "藏青", "酒红",
    "奶白", "焦糖", "复古蓝", "牛仔蓝",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def norm_size_token(token: str) -> str:
    value = token.upper().strip()
    aliases = {"XXL": "2XL", "XXXL": "3XL", "XXXXL": "4XL", "XXXXXL": "5XL"}
    return aliases.get(value, value)


# ---------------------------------------------------------------------------
# 1. Precise Recognition & Existing Size-Chart Quality Inspection
# ---------------------------------------------------------------------------


def ocr_local_image(image_path: Path) -> str:
    """Run local zero-cost OCR (macOS Vision first, tesseract fallback)."""
    resolved = image_path.resolve()
    if platform.system() == "Darwin" and VISION_OCR_SWIFT.is_file() and shutil.which("swift"):
        try:
            proc = subprocess.run(
                ["swift", str(VISION_OCR_SWIFT), str(resolved)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                record = json.loads(proc.stdout.strip().splitlines()[0])
                if not record.get("error"):
                    return " ".join(
                        str(obs.get("text") or "").strip()
                        for obs in record.get("observations") or []
                        if str(obs.get("text") or "").strip()
                    )
        except Exception:
            pass

    if shutil.which("tesseract"):
        try:
            proc = subprocess.run(
                ["tesseract", str(resolved), "stdout", "-l", "chi_sim+eng", "--psm", "6"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            )
            if proc.returncode == 0:
                return proc.stdout.strip()
        except Exception:
            pass
    return ""


def inspect_size_chart_text(
    ocr_text: str,
    *,
    expected_brand: str = "",
    forbidden_brands: list[str] | None = None,
) -> dict[str, Any]:
    """Validate whether OCR text from an existing slot-14 image is a real, compliant size chart."""
    compact = re.sub(r"\s+", " ", str(ocr_text or "")).strip()
    collapsed = re.sub(r"\s+", "", compact)
    has_size = bool(VALID_SIZE_TOKEN_RE.search(collapsed))
    has_dim = bool(VALID_DIMENSION_TOKEN_RE.search(collapsed))
    has_unit = bool(VALID_UNIT_OR_RANGE_RE.search(collapsed))

    decoy_hits: list[str] = []
    for label, pattern in DECOY_OR_WATERMARK_PATTERNS:
        if pattern.search(compact) or pattern.search(collapsed):
            decoy_hits.append(label)

    # Check third-party brand conflict if explicit brand list provided
    exp_brand_norm = re.sub(r"\s+", "", expected_brand).lower()
    for other in forbidden_brands or []:
        other_norm = re.sub(r"\s+", "", other).lower()
        if other_norm and other_norm != exp_brand_norm and other_norm in collapsed.lower():
            decoy_hits.append(f"third_party_brand:{other}")

    # Valid size chart must have size + dimension + unit/range AND no AI watermark / decoy guide
    hard_rejects = [hit for hit in decoy_hits if hit.startswith(("ai_watermark", "decoy_selection_guide", "third_party_brand"))]
    if hard_rejects:
        return {
            "valid": False,
            "reason": "decoy_or_watermark_detected",
            "has_size_tokens": has_size,
            "has_dimension_tokens": has_dim,
            "has_unit_or_range": has_unit,
            "decoy_hits": decoy_hits,
        }
    if not (has_size and has_dim and has_unit):
        return {
            "valid": False,
            "reason": "missing_size_or_dimension_table",
            "has_size_tokens": has_size,
            "has_dimension_tokens": has_dim,
            "has_unit_or_range": has_unit,
            "decoy_hits": decoy_hits,
        }
    if decoy_hits and len(collapsed) < 40:
        return {
            "valid": False,
            "reason": "insufficient_table_content_with_decoy",
            "has_size_tokens": has_size,
            "has_dimension_tokens": has_dim,
            "has_unit_or_range": has_unit,
            "decoy_hits": decoy_hits,
        }
    return {
        "valid": True,
        "reason": "valid_size_chart",
        "has_size_tokens": has_size,
        "has_dimension_tokens": has_dim,
        "has_unit_or_range": has_unit,
        "decoy_hits": decoy_hits,
    }


def inspect_image_file(
    image_path: Path,
    *,
    ocr_text: str | None = None,
    expected_brand: str = "",
    forbidden_brands: list[str] | None = None,
) -> dict[str, Any]:
    """Inspect a local image file for resolution, non-blankness, and size-chart OCR validity."""
    if not image_path.is_file():
        return {"valid": False, "reason": "image_file_missing"}
    width = height = 0
    if Image is not None:
        try:
            with Image.open(image_path) as src:
                img = ImageOps.exif_transpose(src).convert("RGB")
                width, height = img.size
                stat = ImageStat.Stat(img.convert("L"))
                stddev = float(stat.stddev[0])
        except Exception as exc:
            return {"valid": False, "reason": f"image_decode_failed:{type(exc).__name__}"}
        if min(width, height) < MIN_VALID_IMAGE_SIDE:
            return {
                "valid": False,
                "reason": "image_resolution_too_low",
                "width": width,
                "height": height,
            }
        if stddev < 3.0:
            return {
                "valid": False,
                "reason": "image_blank_or_solid",
                "width": width,
                "height": height,
            }
    extracted = ocr_text if ocr_text is not None else ocr_local_image(image_path)
    text_verdict = inspect_size_chart_text(
        extracted,
        expected_brand=expected_brand,
        forbidden_brands=forbidden_brands,
    )
    return {
        **text_verdict,
        "width": width,
        "height": height,
        "ocr_char_count": len(extracted.strip()),
    }


def audit_mentions_missing_size_chart(audit_text: str) -> bool:
    text = str(audit_text or "")
    return any(token in text for token in MISSING_SIZE_CHART_AUDIT_TOKENS)


def evaluate_spu_size_chart_need(
    item: dict[str, Any],
    *,
    existing_ocr_text: str | None = None,
    forbidden_brands: list[str] | None = None,
) -> dict[str, Any]:
    """
    Decide whether one SPU needs local parametric size-chart generation & writeback.

    Accepts normalized fields from QNH or Meituan scans:
      - spuId / spu_id
      - auditText / abnormalTexts (list[str] or str)
      - existingSlot14Urls (list[str])
      - storeSlot14Customized (bool)
      - storeSlot14Urls (list[str])
      - brand (str)
    """
    raw_audit = item.get("auditText") or item.get("audit_text") or ""
    if isinstance(item.get("abnormalTexts"), list):
        raw_audit = " | ".join([str(raw_audit), *(str(x) for x in item["abnormalTexts"])])
    audit_missing = audit_mentions_missing_size_chart(raw_audit)

    slot_urls = [str(u).strip() for u in (item.get("existingSlot14Urls") or []) if str(u).strip()]
    store_custom = bool(item.get("storeSlot14Customized"))
    store_urls = [str(u).strip() for u in (item.get("storeSlot14Urls") or []) if str(u).strip()]

    if not slot_urls:
        return {
            "needs_generation": True,
            "action": "generate_missing",
            "reason": "slot14_empty_or_absent",
            "replace_existing": True,
            "store_custom_override_needed": store_custom,
            "recommended_engine": "local_parametric",
            "external_api_cost": 0,
        }

    # Existing slot 14 has URL(s): check store-custom emptiness, platform audit rejection, and OCR validity.
    if store_custom and not store_urls:
        return {
            "needs_generation": True,
            "action": "penetrate_store_custom",
            "reason": "store_custom_slot14_empty",
            "replace_existing": True,
            "store_custom_override_needed": True,
            "recommended_engine": "local_parametric",
            "external_api_cost": 0,
        }

    if existing_ocr_text is not None:
        ocr_verdict = inspect_size_chart_text(
            existing_ocr_text,
            expected_brand=str(item.get("brand") or ""),
            forbidden_brands=forbidden_brands,
        )
        if not ocr_verdict["valid"]:
            return {
                "needs_generation": True,
                "action": "replace_invalid_decoy",
                "reason": ocr_verdict["reason"],
                "decoy_hits": ocr_verdict.get("decoy_hits") or [],
                "replace_existing": True,
                "store_custom_override_needed": store_custom,
                "recommended_engine": "local_parametric",
                "external_api_cost": 0,
            }

    if audit_missing:
        return {
            "needs_generation": True,
            "action": "replace_audit_rejected",
            "reason": "platform_audit_rejected_existing_slot14",
            "replace_existing": True,
            "store_custom_override_needed": store_custom,
            "recommended_engine": "local_parametric",
            "external_api_cost": 0,
        }

    return {
        "needs_generation": False,
        "action": "skip_valid",
        "reason": "existing_slot14_valid_and_no_audit_error",
        "replace_existing": False,
        "store_custom_override_needed": False,
        "recommended_engine": "none",
        "external_api_cost": 0,
    }


# ---------------------------------------------------------------------------
# 2. SKU Spec Parsing & Odin-Safe Neutral Subtitle Sanitization
# ---------------------------------------------------------------------------


def parse_skus(spu_name: str, skus: list[dict[str, Any]] | None) -> dict[str, Any]:
    specs = [
        str(s.get("spec") or s.get("specName") or s.get("name") or "").strip()
        for s in (skus or [])
        if isinstance(s, dict)
    ]
    size_weights: dict[str, str | None] = {}
    size_cups: dict[str, str] = {}
    num_sizes: set[int] = set()
    shoe_sizes: set[int] = set()
    kids_heights: set[int] = set()
    cup_letters: set[str] = set()
    colors: list[str] = []
    has_free = False
    free_weight: str | None = None

    size_re = re.compile(
        r"(?<![A-Za-z])(XXS|XS|S|M|L|XL|2XL|XXL|3XL|XXXL|4XL|XXXXL|5XL|XXXXXL)(?![A-Za-z])",
        re.IGNORECASE,
    )
    weight_re = re.compile(r"(?:建议|适合)?\s*(\d{2,3})\s*[-~—到]\s*(\d{2,3})\s*斤?")
    under_wt_re = re.compile(r"(\d{2,3})\s*斤?(?:以内|内|以下)")
    cup_re = re.compile(
        r"((?:3[0-9]|4[0-2])[/／](?:65|70|75|80|85|90|95)?[A-F]+|(?:65|70|75|80|85|90|95)[A-F]+)",
        re.IGNORECASE,
    )
    num_re = re.compile(r"(?:^|[^\d])(2[5-9]|3[0-8])(?:码|$|[^\d])")
    shoe_re = re.compile(r"(?:^|[^\d])(3[5-9]|4[0-6])(?:码|$|[^\d])")
    kids_re = re.compile(r"(?:^|[^\d])(80|90|100|110|120|130|140|150|160)(?:cm|码|$|[^\d])", re.IGNORECASE)

    for raw_sp in specs:
        sp = raw_sp.replace("\u2179", "X").replace("\u2169", "X").replace("×", "x")
        for cw in COLOR_WORDS:
            if cw in sp and cw not in colors:
                colors.append(cw)

        if "均码" in sp:
            has_free = True
            wm = weight_re.search(sp)
            if wm:
                lo, hi = int(wm.group(1)), int(wm.group(2))
                if 50 <= lo < hi <= 260:
                    free_weight = f"{lo}-{hi}"

        sm = size_re.search(sp)
        if sm:
            sz = norm_size_token(sm.group(1))
            if sz in SIZE_RANK:
                wm = weight_re.search(sp)
                um = under_wt_re.search(sp)
                if wm:
                    lo, hi = int(wm.group(1)), int(wm.group(2))
                    if 50 <= lo < hi <= 260:
                        size_weights[sz] = f"{lo}-{hi}"
                elif um:
                    hi = int(um.group(1))
                    if 70 <= hi <= 150:
                        size_weights[sz] = f"{max(65, hi - 15)}-{hi}"
                else:
                    size_weights.setdefault(sz, None)
                cm = cup_re.search(sp)
                if cm:
                    size_cups[sz] = cm.group(1).upper().replace("／", "/")

        cm2 = cup_re.search(sp)
        if cm2 and not sm:
            cstr = cm2.group(1).upper().replace("／", "/")
            if "32" in cstr or "70" in cstr:
                size_weights.setdefault("S", None)
                size_cups["S"] = cstr
            elif "34" in cstr or "75" in cstr:
                size_weights.setdefault("M", None)
                size_cups["M"] = cstr
            elif "36" in cstr or "80" in cstr:
                size_weights.setdefault("L", None)
                size_cups["L"] = cstr
            elif "38" in cstr or "85" in cstr:
                size_weights.setdefault("XL", None)
                size_cups["XL"] = cstr
            elif "40" in cstr or "90" in cstr:
                size_weights.setdefault("2XL", None)
                size_cups["2XL"] = cstr
            elif "42" in cstr or "95" in cstr:
                size_weights.setdefault("3XL", None)
                size_cups["3XL"] = cstr

        if re.fullmatch(r"[A-D]杯?|[A-D]码?", sp.strip(), re.IGNORECASE):
            cup_letters.add(sp.strip()[0].upper())

        sp_lower = sp.lower()
        if not sm and "cm" not in sp_lower and "g" not in sp_lower and "斤" not in sp:
            for nm in num_re.finditer(sp):
                val = int(nm.group(1))
                if val in NUM_PANTS and "d" not in sp_lower:
                    num_sizes.add(val)
            for shm in shoe_re.finditer(sp):
                val = int(shm.group(1))
                if val in EU_SHOES:
                    shoe_sizes.add(val)

        for km in kids_re.finditer(sp):
            val = int(km.group(1))
            if val in KIDS_HEIGHT:
                kids_heights.add(val)

    # Fallback check title when SKU specs carry no size tokens
    if not size_weights and not num_sizes and not shoe_sizes and not kids_heights and not has_free:
        if "均码" in spu_name:
            has_free = True
        else:
            tm = size_re.search(spu_name)
            if tm:
                sz = norm_size_token(tm.group(1))
                if sz in SIZE_RANK:
                    wm = weight_re.search(spu_name)
                    size_weights[sz] = (
                        f"{wm.group(1)}-{wm.group(2)}"
                        if (wm and 50 <= int(wm.group(1)) < int(wm.group(2)) <= 260)
                        else None
                    )

    sorted_sizes = sorted(size_weights.keys(), key=lambda s: SIZE_RANK.get(s, 99))
    return {
        "sizes": sorted_sizes,
        "size_weights": size_weights,
        "size_cups": size_cups,
        "num_sizes": sorted(num_sizes),
        "shoe_sizes": sorted(shoe_sizes),
        "kids_heights": sorted(kids_heights),
        "cup_letters": sorted(cup_letters),
        "has_free": has_free,
        "free_weight": free_weight,
        "colors": colors[:5],
    }


def _is_arm_sleeve(name: str, cat_path: str) -> bool:
    if any(k in cat_path for k in ("袖套", "手袖", "冰袖")):
        return True
    if any(k in name for k in ("手袖", "冰袖")):
        return True
    # Avoid matching "长袖套装" / "短袖套装" / "无袖套装" where "袖套" spans two words!
    return bool(re.search(r"袖套(?!装)", name))


def sanitize_neutral_category_label(spu_name: str, cat_path: str) -> str:
    """Derive a clean, Odin-safe neutral category label (never copies raw marketing title)."""
    leaf = (cat_path or "").split(">")[-1].strip()
    name = spu_name or ""

    if _is_arm_sleeve(name, cat_path):
        return "防晒 / 装饰袖套"

    override_rules = (
        (("肩带",), ("肩带",), "内衣肩带 / 隐形肩带"),
        (("乳贴", "胸贴"), ("乳贴", "胸贴"), "隐形胸贴 / 乳贴"),
        (("插片", "胸垫"), ("胸垫", "插片"), "内衣胸垫 / 插片"),
        (("护膝",), ("护膝",), "运动加压护膝"),
        (("面罩",), ("面罩",), "防晒护脸面罩"),
        (("手套",), ("手套",), "骑行 / 运动手套"),
        (("打底袜", "丝袜", "美腿袜"), ("连裤袜", "打底袜", "丝袜", "光腿"), "连裤打底袜 / 丝袜"),
        (("袜子", "一次性袜子"), ("袜",), "中筒 / 短筒袜子"),
        (("腰封", "腰夹"), ("束腰", "收腹带", "护腰"), "塑身收腹腰封"),
        (("拖鞋", "凉鞋", "棉拖", "运动鞋", "休闲鞋", "鞋靴"), ("拖鞋", "棉拖", "凉鞋", "运动鞋", "帆布鞋", "板鞋", "皮鞋", "雪地靴"), "鞋靴通用款"),
        (("童装", "儿童"), ("童装", "儿童", "男童", "女童"), "儿童服饰"),
    )
    for cat_keys, name_keys, neutral in override_rules:
        if any(k in cat_path for k in cat_keys) or any(k in name for k in name_keys):
            # Preserve neutral leaf if it's already specific & safe for shoes/kids
            if neutral in ("鞋靴通用款", "儿童服饰") and leaf and not find_odin_violations(leaf):
                return leaf
            return neutral

    if leaf and not find_odin_violations(leaf):
        return leaf
    return "服饰商品"


def find_odin_violations(text: str) -> list[str]:
    hits: list[str] = []
    for label, pattern in ODIN_FORBIDDEN_IMAGE_PATTERNS:
        if pattern.search(text or ""):
            hits.append(label)
    return hits


def assert_odin_safe_spec(spec: dict[str, Any]) -> None:
    """Fail-closed guard: block any chart spec containing Odin-risky text or <2 rows."""
    rows = spec.get("rows") or []
    if len(rows) < 2:
        raise ValueError(f"size_chart_too_few_rows:{len(rows)}")
    texts = [
        str(spec.get("title") or ""),
        str(spec.get("subtitle") or ""),
        str(spec.get("extra_note") or ""),
        *(str(h) for h in spec.get("headers") or []),
        *(str(cell) for row in rows for cell in row),
    ]
    joined = "\n".join(texts)
    violations = find_odin_violations(joined)
    if violations:
        raise ValueError(f"odin_forbidden_text_in_size_chart:{','.join(sorted(set(violations)))}")


def ensure_at_least_two_sizes(sizes: list[str], table_dict: dict[str, Any], is_men: bool) -> list[str]:
    valid = [s for s in sizes if s in table_dict]
    if len(valid) >= 2:
        return valid[:6]
    if len(valid) == 1:
        s0 = valid[0]
        all_keys = [k for k in SIZE_ORDER if k in table_dict]
        idx = all_keys.index(s0)
        lo = max(0, idx - 1)
        hi = min(len(all_keys), lo + 3)
        lo = max(0, hi - 3)
        return all_keys[lo:hi]
    return ["L", "XL", "2XL", "3XL"] if is_men else ["S", "M", "L", "XL"]


# ---------------------------------------------------------------------------
# 3. Category-Aware Parametric Spec Builder (17 Archetypes)
# ---------------------------------------------------------------------------


def build_size_chart_spec(item: dict[str, Any]) -> dict[str, Any]:
    """Build a structured, Odin-safe size-chart specification tailored to category & SKU specs."""
    name = str(item.get("spuName") or item.get("spu_name") or item.get("title") or item.get("name") or "")
    cat = str(item.get("mtCategoryPath") or item.get("categoryPath") or item.get("categoryName") or item.get("category_name") or item.get("category") or "")
    leaf = cat.split(">")[-1].strip() if cat else "服饰"
    skus = item.get("skus") or []
    parsed = parse_skus(name, skus)
    short = sanitize_neutral_category_label(name, cat)
    is_men = "男装" in cat or "男士" in cat or ("男" in name and "女" not in name)
    color_note = f"在售颜色：{' / '.join(parsed['colors'])}" if parsed["colors"] else ""
    spec_blob = name + " " + " ".join(str(s.get("spec") or s.get("specName") or "") for s in skus if isinstance(s, dict))

    # 1. Shoulder straps
    if "肩带" in cat or ("肩带" in name and any(k in name for k in ("透明", "隐形", "肩链", "防滑"))):
        w_m = re.search(r"(\d+(?:\.\d+)?)\s*cm", spec_blob, re.IGNORECASE)
        w_val = f"{w_m.group(1)} cm" if w_m else "1.0-1.5 cm"
        spec = {
            "archetype": "shoulder_strap",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm",
            "headers": ["尺码 / 款式", "肩带宽度", "可调长度\n(cm)", "适用肩型"],
            "rows": [
                ["均码\n(标准调节)", w_val, "22-40", "常规通用"],
                ["均码\n(加长调节)", w_val, "28-45", "常规 / 偏宽"],
            ],
            "col_weights": [1.3, 1.0, 1.0, 1.0],
            "extra_note": color_note or "卡扣通用设计，支持自由调节松紧长度",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 2. Nipple pasties / bra pads
    if any(k in cat for k in ("乳贴", "插片", "胸垫")) or any(k in name for k in ("乳贴", "胸贴", "胸垫", "插片")):
        d_m = re.search(r"(\d+(?:\.\d+)?)\s*cm", spec_blob, re.IGNORECASE)
        if parsed["cup_letters"]:
            cup_rows = []
            cup_map = {
                "A": ("8.0", "1.5-2.0", "65A-75A"),
                "B": ("8.5", "1.2-1.8", "70B-80B"),
                "C": ("9.0", "0.8-1.5", "75C-85C"),
                "D": ("9.5", "0.6-1.2", "80D-90D"),
            }
            for c in parsed["cup_letters"]:
                d, th, rng = cup_map.get(c, ("8.5", "1.2", "70B-80B"))
                cup_rows.append([f"{c} 杯", d, th, rng])
            if len(cup_rows) == 1:
                cup_rows.append(["通用参考", "8.5", "1.0-1.5", "70A-85C"])
            spec = {
                "archetype": "bra_pad_cups",
                "title": "详细尺码参考表",
                "subtitle": f"{short} · 单位：cm",
                "headers": ["尺码 / 罩杯", "外径尺寸\n(cm)", "中心厚度\n(cm)", "适用罩杯"],
                "rows": cup_rows,
                "col_weights": [1.2, 1.0, 1.0, 1.1],
                "extra_note": color_note or "贴合边缘渐薄设计，按日常文胸罩杯选码",
            }
            assert_odin_safe_spec(spec)
            return spec
        diam = d_m.group(1) if d_m else "7.5-8.0"
        spec = {
            "archetype": "bra_pad_free",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm",
            "headers": ["尺码", "单枚直径\n(cm)", "中心厚度\n(cm)", "适用罩杯"],
            "rows": [
                ["均码\n(小中胸参考)", diam, "0.4-0.8", "65A-75C"],
                ["均码\n(丰满胸参考)", diam, "0.4-0.8", "80B-85D"],
            ],
            "col_weights": [1.35, 1.0, 1.0, 1.05],
            "extra_note": color_note or "亲肤轻薄贴合款，常规成人罩杯通用",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 3. Waist trainer / shapewear belt
    if any(k in cat for k in ("腰封", "腰夹")) or any(k in name for k in ("束腰", "收腹带", "护腰带")):
        szs = ensure_at_least_two_sizes(parsed["sizes"], WOMEN_BRIEF, False)
        w_map = {
            "XS": ("55-62", "24", "70-85"),
            "S": ("60-68", "25", "80-98"),
            "M": ("66-76", "25", "95-115"),
            "L": ("74-84", "26", "112-132"),
            "XL": ("82-92", "26", "130-150"),
            "2XL": ("90-100", "27", "148-170"),
        }
        wt_rows = []
        for s in szs:
            waist, h_val, wt_def = w_map.get(s, ("66-76", "25", "95-115"))
            wt_rows.append([s, waist, h_val, parsed["size_weights"].get(s) or wt_def])
        spec = {
            "archetype": "waist_trainer",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm / 斤",
            "headers": ["尺码", "适用腰围\n(cm)", "腰封高度\n(cm)", "建议体重\n(斤)"],
            "rows": wt_rows,
            "col_weights": [0.9, 1.1, 1.0, 1.1],
            "extra_note": color_note or "多排扣/魔术贴可调节，建议以自然腰围为主要依据",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 4. Knee pads / protective gear
    if "护膝" in name or "护膝" in cat:
        kmap = {"M": ("35-42", "28", "85-115"), "L": ("42-48", "29", "115-145"), "XL": ("48-55", "30", "145-180")}
        szs = ensure_at_least_two_sizes(parsed["sizes"], kmap, False)
        spec = {
            "archetype": "knee_pad",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm / 斤",
            "headers": ["尺码", "适用腿围\n(cm)", "护膝长度\n(cm)", "建议体重\n(斤)"],
            "rows": [
                [s, kmap[s][0], kmap[s][1], parsed["size_weights"].get(s) or kmap[s][2]]
                for s in szs
                if s in kmap
            ],
            "col_weights": [0.9, 1.1, 1.0, 1.1],
            "extra_note": "腿围量法：膝盖骨上方 10cm 处大腿一圈周长",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 5. Hats / face masks / headbands
    if any(k in name for k in ("面罩", "发带", "头带")) or "帽子" in cat or "帽" in leaf:
        if "面罩" in name:
            spec = {
                "archetype": "face_mask",
                "title": "详细尺码参考表",
                "subtitle": f"{short} · 单位：cm",
                "headers": ["尺码", "适用头围\n(cm)", "面罩高度\n(cm)", "面罩宽度\n(cm)"],
                "rows": [
                    ["均码\n(标准脸型)", "52-57", "13-15", "22-24"],
                    ["均码\n(偏宽脸型)", "57-61", "14-16", "24-26"],
                ],
                "col_weights": [1.3, 1.0, 1.0, 1.0],
                "extra_note": color_note or "耳带支持自由调节松紧，贴合男女常规成人脸型",
            }
        else:
            spec = {
                "archetype": "hat_headwear",
                "title": "详细尺码参考表",
                "subtitle": f"{short} · 单位：cm",
                "headers": ["尺码", "适用头围\n(cm)", "参考帽深\n(cm)", "适用人群"],
                "rows": [
                    ["均码\n(标准头围)", "54-58", "18-21", "成人常规"],
                    ["均码\n(高弹可调)", "58-61", "19-22", "成人偏大"],
                ],
                "col_weights": [1.3, 1.05, 1.0, 1.0],
                "extra_note": color_note or "常规成人均码版型，头围量法：眉骨上方水平绕头一圈",
            }
        assert_odin_safe_spec(spec)
        return spec

    # 6. Gloves / wrist sleeves
    is_sleeve = _is_arm_sleeve(name, cat)
    if is_sleeve or any(k in cat for k in ("手套", "骑行用品")) or "手套" in name:
        if is_sleeve:
            spec = {
                "archetype": "arm_sleeve",
                "title": "详细尺码参考表",
                "subtitle": f"{short} · 单位：cm",
                "headers": ["尺码", "手腕围度\n(cm)", "臂围适用\n(cm)", "单只长度\n(cm)"],
                "rows": [
                    ["均码\n(偏细手腕)", "13-16", "18-23", "15-20"],
                    ["均码\n(常规手腕)", "16-19", "23-28", "18-24"],
                ],
                "col_weights": [1.3, 1.0, 1.0, 1.0],
                "extra_note": color_note or "弹性松紧口设计，舒适贴合不滑落",
            }
        else:
            spec = {
                "archetype": "gloves",
                "title": "详细尺码参考表",
                "subtitle": f"{short} · 单位：cm",
                "headers": ["尺码", "适用掌宽\n(cm)", "适用掌围\n(cm)", "手套全长\n(cm)"],
                "rows": [
                    ["均码\n(女士参考)", "7.0-8.2", "17-19.5", "15-23"],
                    ["均码\n(男士参考)", "8.2-9.5", "19.5-22", "16-25"],
                ],
                "col_weights": [1.3, 1.0, 1.0, 1.0],
                "extra_note": color_note or "掌宽量法：不含大拇指的手掌最宽处，男女常规手型通用",
            }
        assert_odin_safe_spec(spec)
        return spec

    # 7. Pantyhose / leggings / stockings (with maternity belly-support variant)
    if any(k in cat for k in ("打底袜", "丝袜", "美腿袜")) or any(
        k in name for k in ("连裤袜", "打底袜", "丝袜", "光腿", "过膝袜", "白丝", "黑丝")
    ):
        is_maternity = any(k in name or k in cat for k in ("孕妇", "托腹", "孕期"))
        fw = parsed["free_weight"] or ("90-150" if is_maternity else "80-140")
        waist_header = "适用腹围\n(cm)" if is_maternity else "适用腰围\n(cm)"
        rows = (
            [
                ["均码\n(孕早中期)", "152-168", "85-120", "75-110", "85-105"],
                ["均码\n(孕中晚期)", "158-175", "115-150" if fw == "90-150" else fw, "95-135", "95-118"],
            ]
            if is_maternity
            else [
                ["均码\n(常规体型)", "150-165", "80-115", "58-78", "80-96"],
                ["均码\n(高弹包容)", "163-175", "110-140" if fw == "80-140" else fw, "74-92", "92-110"],
            ]
        )
        spec = {
            "archetype": "maternity_pantyhose" if is_maternity else "pantyhose",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm / 斤",
            "headers": ["尺码", "适用身高\n(cm)", "适用体重\n(斤)", waist_header, "适用臀围\n(cm)"],
            "rows": rows,
            "col_weights": [1.3, 1.0, 1.0, 1.0, 1.0],
            "extra_note": color_note or f"高弹亲肤织造，适用体重范围 {fw} 斤，贴合不掉档",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 8. Socks
    if any(k in cat for k in ("袜子", "一次性袜子")) or "袜" in name:
        is_women_sock = ("女" in name and "男" not in name) or "堆堆袜" in name or "小腿套" in name
        if is_women_sock:
            rows = [
                ["均码\n(常规脚型)", "35-38 码", "22.5-24.0", "15-22"],
                ["均码\n(偏大脚型)", "38-40 码", "24.0-25.0", "15-22"],
            ]
        elif is_men:
            rows = [
                ["均码\n(常规脚型)", "39-42 码", "24.5-26.0", "16-20"],
                ["均码\n(偏大脚型)", "42-44 码", "26.0-27.0", "16-20"],
            ]
        else:
            rows = [
                ["均码\n(女士适用)", "35-40 码", "22.5-25.0", "15-20"],
                ["均码\n(男士适用)", "39-43 码", "24.5-26.5", "16-20"],
            ]
        spec = {
            "archetype": "socks",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：码 / cm",
            "headers": ["尺码", "适用鞋码", "适用脚长\n(cm)", "袜筒参考\n(cm)"],
            "rows": rows,
            "col_weights": [1.3, 1.05, 1.05, 1.0],
            "extra_note": color_note or "高弹罗口舒适贴合不勒脚，按日常运动鞋码选购即可",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 9. Shoes / slippers / footwear
    if any(k in cat for k in ("鞋靴", "拖鞋", "凉鞋", "运动鞋", "男鞋", "女鞋")) or any(
        k in name for k in ("拖鞋", "棉拖", "凉鞋", "运动鞋", "帆布鞋", "板鞋", "皮鞋", "雪地靴", "洞洞鞋")
    ):
        if len(parsed["shoe_sizes"]) >= 2:
            sh_list = parsed["shoe_sizes"][:6]
        elif is_men:
            sh_list = [40, 41, 42, 43, 44]
        else:
            sh_list = [36, 37, 38, 39, 40]
        rows = [[f"{sz} 码", EU_SHOES[sz][0], EU_SHOES[sz][1], "标准鞋码"] for sz in sh_list if sz in EU_SHOES]
        spec = {
            "archetype": "footwear",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：码 / cm",
            "headers": ["尺码 (EU)", "参考内长\n(cm)", "适用脚长\n(cm)", "版型建议"],
            "rows": rows,
            "col_weights": [1.0, 1.0, 1.1, 1.0],
            "extra_note": color_note or "脚背偏高或脚型偏宽建议选大一码",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 10. Kids apparel
    if any(k in cat for k in ("童装", "儿童")) or any(k in name for k in ("童装", "儿童", "男童", "女童")):
        kh_list = parsed["kids_heights"][:6] if len(parsed["kids_heights"]) >= 2 else [100, 110, 120, 130, 140]
        rows = [
            [f"{h} 码", KIDS_HEIGHT[h][0], KIDS_HEIGHT[h][1], KIDS_HEIGHT[h][2], KIDS_HEIGHT[h][3], KIDS_HEIGHT[h][4]]
            for h in kh_list
            if h in KIDS_HEIGHT
        ]
        spec = {
            "archetype": "kids_apparel",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm / 斤",
            "headers": ["尺码", "参考身高\n(cm)", "建议体重\n(斤)", "衣长\n(cm)", "胸围\n(cm)", "裤长\n(cm)"],
            "rows": rows,
            "col_weights": [0.95, 1.05, 1.05, 0.85, 0.85, 0.85],
            "extra_note": color_note or "儿童成长较快，偏胖体型建议按身高选大一码",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 11. Swimwear
    if "泳衣" in cat or "游泳" in cat or "泳" in name:
        if is_men or "泳裤" in name:
            szs = ensure_at_least_two_sizes(parsed["sizes"], MEN_PANTS, True)
            s_rows = []
            for s in szs:
                _, waist, hip, _, wt_def = MEN_PANTS[s]
                wt = parsed["size_weights"].get(s) or wt_def
                ht = MEN_TOP.get(s, ("", "", "", "", "168-180", ""))[4]
                s_rows.append([s, ht, waist, hip, wt])
            spec = {
                "archetype": "men_swimwear",
                "title": "详细尺码参考表",
                "subtitle": f"{short} · 单位：cm / 斤",
                "headers": ["尺码", "适用身高\n(cm)", "适用腰围\n(cm)", "适用臀围\n(cm)", "建议体重\n(斤)"],
                "rows": s_rows,
                "col_weights": [0.9, 1.05, 1.0, 1.0, 1.15],
                "extra_note": color_note or "高弹速干面料，喜欢宽松可按体重区间选大一码",
            }
        else:
            szs = ensure_at_least_two_sizes(parsed["sizes"], WOMEN_SWIM, False)
            s_rows = []
            for s in szs:
                ht, wt_def, cup, waist, hip = WOMEN_SWIM[s]
                s_rows.append([s, ht, parsed["size_weights"].get(s) or wt_def, cup, waist, hip])
            spec = {
                "archetype": "women_swimwear",
                "title": "详细尺码参考表",
                "subtitle": f"{short} · 单位：cm / 斤",
                "headers": ["尺码", "适用身高\n(cm)", "建议体重\n(斤)", "适用罩杯", "腰围\n(cm)", "臀围\n(cm)"],
                "rows": s_rows,
                "col_weights": [0.8, 1.05, 1.05, 1.15, 0.9, 0.9],
                "extra_note": color_note or "泳衣为修身弹性面料，建议结合身高体重与罩杯综合选码",
            }
        assert_odin_safe_spec(spec)
        return spec

    # 12. Bras / Lingerie sets / Sports bra
    if any(k in cat for k in ("文胸", "内衣套装", "运动内衣", "抹胸")) or any(
        k in name for k in ("文胸", "胸罩", "运动内衣", "抹胸")
    ):
        if parsed["has_free"] and not parsed["sizes"]:
            fw = parsed["free_weight"] or "80-130"
            spec = {
                "archetype": "bra_free",
                "title": "详细尺码参考表",
                "subtitle": f"{short} · 单位：cm / 斤",
                "headers": ["尺码", "适用罩杯", "下胸围\n(cm)", "上胸围\n(cm)", "建议体重\n(斤)"],
                "rows": [
                    ["均码\n(适配 S-M)", "70A-75C", "68-77", "78-88", "80-105"],
                    ["均码\n(适配 L-XL)", "80A-85C", "78-87", "88-98", "105-130" if fw == "80-130" else fw],
                ],
                "col_weights": [1.35, 1.05, 1.0, 1.0, 1.05],
                "extra_note": color_note or "高弹无钢圈包容设计，贴合承托舒适不勒",
            }
        else:
            szs = ensure_at_least_two_sizes(parsed["sizes"], WOMEN_BRA, False)
            b_rows = []
            for s in szs:
                cup_def, under_b, upper_b, wt_def = WOMEN_BRA[s]
                b_rows.append([
                    s,
                    parsed["size_cups"].get(s) or cup_def,
                    under_b,
                    upper_b,
                    parsed["size_weights"].get(s) or wt_def,
                ])
            spec = {
                "archetype": "bra_sized",
                "title": "详细尺码参考表",
                "subtitle": f"{short} · 单位：cm / 斤",
                "headers": ["尺码", "对应码数 / 罩杯", "下胸围\n(cm)", "上胸围\n(cm)", "建议体重\n(斤)"],
                "rows": b_rows,
                "col_weights": [0.85, 1.35, 1.0, 1.0, 1.1],
                "extra_note": color_note or "建议优先参考实际下胸围与日常罩杯选购",
            }
        assert_odin_safe_spec(spec)
        return spec

    # 13. Underwear / Briefs / Shapewear
    if any(k in cat for k in ("内裤", "塑身衣")) or any(k in name for k in ("内裤", "平角裤", "三角裤", "安全裤")):
        ref_tbl = MEN_BRIEF if is_men else WOMEN_BRIEF
        if parsed["has_free"] and not parsed["sizes"]:
            rows = [
                [
                    "均码\n(偏瘦/常规)",
                    "60-74" if not is_men else "72-84",
                    "82-96" if not is_men else "90-104",
                    "80-105" if not is_men else "110-140",
                ],
                [
                    "均码\n(常规/丰满)",
                    "72-86" if not is_men else "84-98",
                    "94-108" if not is_men else "102-116",
                    "105-130" if not is_men else "135-165",
                ],
            ]
        else:
            szs = ensure_at_least_two_sizes(parsed["sizes"], ref_tbl, is_men)
            rows = [
                [s, ref_tbl[s][0], ref_tbl[s][1], parsed["size_weights"].get(s) or ref_tbl[s][2]]
                for s in szs
            ]
        spec = {
            "archetype": "men_brief" if is_men else "women_brief",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm / 斤",
            "headers": ["尺码", "适用腰围\n(cm)", "适用臀围\n(cm)", "建议体重\n(斤)"],
            "rows": rows,
            "col_weights": [1.1, 1.05, 1.05, 1.15],
            "extra_note": color_note or "高弹亲肤面料，建议按腰围与臀围综合选码",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 14. Pants / Jeans / Shorts / Leggings / Yoga pants (exclude multi-piece sets so sets get tops+pants columns)
    is_multi_piece_set = any(k in name for k in ("套装", "两件套", "三件套", "睡衣套装"))
    if not is_multi_piece_set and (
        any(k in cat for k in ("牛仔裤", "裤装", "休闲裤", "睡裤", "家居裤", "西服裤", "冲锋衣裤", "瑜伽", "打底裤"))
        or any(
            k in name
            for k in (
                "牛仔裤", "休闲裤", "西装裤", "阔腿裤", "鲨鱼裤", "打底裤", "九分裤", "七分裤",
                "五分裤", "瑜伽裤", "运动裤", "卫裤", "工装裤", "束脚裤", "直筒裤",
                "糯米裤", "冲锋裤", "短裤", "热裤", "长裤", "铅笔裤",
            )
        )
    ):
        if len(parsed["num_sizes"]) >= 2:
            p_rows = [[f"{n} 码", *NUM_PANTS[n]] for n in parsed["num_sizes"][:6]]
            spec = {
                "archetype": "pants_numeric",
                "title": "详细尺码参考表",
                "subtitle": f"{short} · 单位：cm / 斤",
                "headers": ["尺码", "裤长\n(cm)", "腰围\n(cm)", "臀围\n(cm)", "大腿围\n(cm)", "建议体重\n(斤)"],
                "rows": p_rows,
                "col_weights": [0.95, 0.9, 0.9, 0.9, 1.0, 1.2],
                "extra_note": color_note or "建议优先参考腰围与臀围数据挑选合身码数",
            }
            assert_odin_safe_spec(spec)
            return spec
        ref_tbl = MEN_PANTS if is_men else WOMEN_PANTS
        if parsed["has_free"] and not parsed["sizes"]:
            fw = parsed["free_weight"] or "80-130"
            rows = [
                ["均码\n(适配 S-M)", "97", "60-72", "92-98", "56", "80-105"],
                ["均码\n(适配 L-XL)", "99", "70-84", "98-108", "60", "105-130" if fw == "80-130" else fw],
            ]
        else:
            szs = ensure_at_least_two_sizes(parsed["sizes"], ref_tbl, is_men)
            rows = [
                [s, ref_tbl[s][0], ref_tbl[s][1], ref_tbl[s][2], ref_tbl[s][3], parsed["size_weights"].get(s) or ref_tbl[s][4]]
                for s in szs
            ]
        spec = {
            "archetype": "men_pants" if is_men else "women_pants",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm / 斤",
            "headers": ["尺码", "裤长\n(cm)", "腰围\n(cm)", "臀围\n(cm)", "大腿围\n(cm)", "建议体重\n(斤)"],
            "rows": rows,
            "col_weights": [0.95, 0.9, 0.9, 0.9, 1.0, 1.2],
            "extra_note": color_note or "建议优先参考腰围、臀围与体重区间选购",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 15. Dresses / Skirts / Nightgowns
    if any(k in cat for k in ("裙装", "睡裙", "礼服")) or any(
        k in name for k in ("连衣裙", "半身裙", "短裙", "长裙", "睡裙", "蓬蓬裙", "包臀裙")
    ):
        if parsed["has_free"] and not parsed["sizes"]:
            fw = parsed["free_weight"] or "80-125"
            rows = [
                ["均码\n(适配 S-M)", "83", "84-90", "64-72", "88-96", "80-105"],
                ["均码\n(适配 M-L)", "85", "90-96", "72-80", "94-104", "105-125" if fw == "80-125" else fw],
            ]
        else:
            szs = ensure_at_least_two_sizes(parsed["sizes"], WOMEN_DRESS, False)
            rows = [
                [
                    s,
                    WOMEN_DRESS[s][0],
                    WOMEN_DRESS[s][1],
                    WOMEN_DRESS[s][2],
                    WOMEN_DRESS[s][3],
                    parsed["size_weights"].get(s) or WOMEN_DRESS[s][5],
                ]
                for s in szs
            ]
        spec = {
            "archetype": "dress_skirt",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm / 斤",
            "headers": ["尺码", "裙长\n(cm)", "胸围\n(cm)", "腰围\n(cm)", "臀围\n(cm)", "建议体重\n(斤)"],
            "rows": rows,
            "col_weights": [0.95, 0.9, 0.9, 0.9, 0.9, 1.2],
            "extra_note": color_note or "建议结合胸围、腰围与体重区间选择合身尺码",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 15b. Single-piece Bathrobes / Night-robes (no pants -> no 裤长 column)
    if not is_multi_piece_set and (
        any(k in cat for k in ("浴袍", "睡袍")) or any(k in name for k in ("浴袍", "睡袍", "浴裙"))
    ):
        fw = parsed["free_weight"] or "85-165"
        spec = {
            "archetype": "bathrobe",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm / 斤",
            "headers": ["尺码", "衣长\n(cm)", "胸围\n(cm)", "肩宽\n(cm)", "袖长\n(cm)", "适用身高\n(cm)", "建议体重\n(斤)"],
            "rows": [
                ["均码\n(女士参考)", "108", "116", "48", "50", "155-172", "85-130"],
                ["均码\n(男士参考)", "112", "122", "52", "53", "165-182", "120-165" if fw == "85-165" else fw],
            ],
            "col_weights": [1.15, 0.85, 0.85, 0.85, 0.85, 1.05, 1.15],
            "extra_note": color_note or "宽松系带浴袍版型，男女常规体型通用，自由调节腰带松紧",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 16. Pajamas / Sets / Thermal Sets
    if any(k in cat for k in ("睡衣", "家居服", "套装", "制服", "保暖内衣", "睡袍", "浴袍", "健身服饰")) or any(
        k in name for k in ("两件套", "三件套", "套装", "睡衣", "睡袍")
    ):
        if parsed["has_free"] and not parsed["sizes"]:
            fw = parsed["free_weight"] or "80-125"
            rows = [
                ["均码\n(适配 S-M)", "61", "94-98", "93", "60-76", "96", "80-105"],
                ["均码\n(适配 M-L)", "63", "98-104", "95", "72-88", "102", "105-125" if fw == "80-125" else fw],
            ]
        else:
            szs = ensure_at_least_two_sizes(parsed["sizes"], WOMEN_SET, is_men)
            rows = []
            for s in szs:
                t_len, bust, p_len, waist, hip, wt_def = WOMEN_SET[s]
                if is_men:
                    t_len = str(int(t_len) + 6)
                    bust = str(int(bust) + 8)
                    p_len = str(int(p_len) + 6)
                    wt_def = MEN_TOP.get(s, ("", "", "", "", "", wt_def))[5]
                rows.append([s, t_len, bust, p_len, waist, hip, parsed["size_weights"].get(s) or wt_def])
        spec = {
            "archetype": "apparel_set",
            "title": "详细尺码参考表",
            "subtitle": f"{short} · 单位：cm / 斤",
            "headers": ["尺码", "衣长\n(cm)", "胸围\n(cm)", "裤长\n(cm)", "腰围\n(cm)", "臀围\n(cm)", "建议体重\n(斤)"],
            "rows": rows,
            "col_weights": [0.95, 0.85, 0.85, 0.85, 1.05, 0.85, 1.15],
            "extra_note": color_note or "套装宽松舒适版型，喜欢更宽松可按体重区间选大一码",
        }
        assert_odin_safe_spec(spec)
        return spec

    # 17. Default Tops (T-shirts, shirts, sweaters, jackets, vests, coats)
    ref_tbl = MEN_TOP if is_men else WOMEN_TOP
    if parsed["has_free"] and not parsed["sizes"]:
        fw = parsed["free_weight"] or ("110-165" if is_men else "80-125")
        rows = [
            [
                "均码\n(适配 S-M)" if not is_men else "均码\n(适配 M-L)",
                "60" if not is_men else "69",
                "96" if not is_men else "106",
                "42" if not is_men else "47",
                "57" if not is_men else "23",
                "80-105" if not is_men else "110-140",
            ],
            [
                "均码\n(适配 M-L)" if not is_men else "均码\n(适配 XL-2XL)",
                "63" if not is_men else "73",
                "102" if not is_men else "114",
                "45" if not is_men else "51",
                "59" if not is_men else "25",
                ("105-125" if fw == "80-125" else fw) if not is_men else "140-165",
            ],
        ]
    else:
        szs = ensure_at_least_two_sizes(parsed["sizes"], ref_tbl, is_men)
        rows = [
            [s, ref_tbl[s][0], ref_tbl[s][1], ref_tbl[s][2], ref_tbl[s][3], parsed["size_weights"].get(s) or ref_tbl[s][5]]
            for s in szs
        ]

    spec = {
        "archetype": "men_top" if is_men else "women_top",
        "title": "详细尺码参考表",
        "subtitle": f"{short} · 单位：cm / 斤",
        "headers": ["尺码", "衣长\n(cm)", "胸围\n(cm)", "肩宽\n(cm)", "袖长\n(cm)", "建议体重\n(斤)"],
        "rows": rows,
        "col_weights": [0.95, 0.9, 0.9, 0.9, 0.9, 1.2],
        "extra_note": color_note or "建议结合胸围、衣长与体重区间挑选合适尺码",
    }
    assert_odin_safe_spec(spec)
    return spec


# ---------------------------------------------------------------------------
# 4. Cross-Platform Pillow Renderer (1080×1080 Crisp White-Background JPEG)
# ---------------------------------------------------------------------------


def resolve_cjk_fonts(custom_font_path: str = "") -> tuple[tuple[str, int], tuple[str, int]]:
    global _RESOLVED_FONTS
    if custom_font_path:
        path = str(Path(custom_font_path).expanduser())
        if Path(path).is_file():
            return ((path, 0), (path, 0))
        raise FileNotFoundError(f"custom_font_not_found:{path}")
    if _RESOLVED_FONTS is not None:
        return _RESOLVED_FONTS

    regular: tuple[str, int] | None = None
    bold: tuple[str, int] | None = None
    for candidate_path, bold_idx, reg_idx in FONT_CANDIDATES:
        if Path(candidate_path).is_file():
            if bold is None:
                bold = (candidate_path, bold_idx)
            if regular is None:
                regular = (candidate_path, reg_idx)
            if bold and regular:
                break
    if bold is None or regular is None:
        _RESOLVED_FONTS = (("", 0), ("", 0))
    else:
        _RESOLVED_FONTS = (bold, regular)
    return _RESOLVED_FONTS


def load_font(size: int, bold: bool = False, custom_font_path: str = "") -> Any:
    if ImageFont is None:
        raise RuntimeError("Pillow is required to render size charts: pip install Pillow")
    bold_spec, reg_spec = resolve_cjk_fonts(custom_font_path)
    font_path, font_index = bold_spec if bold else reg_spec
    key = (font_path, size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    if font_path:
        try:
            loaded = ImageFont.truetype(font_path, size=size, index=font_index)
            _FONT_CACHE[key] = loaded
            return loaded
        except Exception:
            try:
                loaded = ImageFont.truetype(font_path, size=size)
                _FONT_CACHE[key] = loaded
                return loaded
            except Exception:
                pass
    loaded = ImageFont.load_default()
    _FONT_CACHE[key] = loaded
    return loaded


def fit_text(
    draw: Any,
    text: str,
    max_width: int,
    start_size: int,
    min_size: int,
    bold: bool = False,
    custom_font_path: str = "",
) -> Any:
    for size in range(start_size, min_size - 1, -2):
        font = load_font(size, bold=bold, custom_font_path=custom_font_path)
        bbox = draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            return font
    return load_font(min_size, bold=bold, custom_font_path=custom_font_path)


def render_size_chart_image(
    spec: dict[str, Any],
    out_path: Path,
    *,
    custom_font_path: str = "",
) -> dict[str, Any]:
    """Render a 1080×1080 crisp white-background JPEG size chart and return SHA-256 receipt."""
    if Image is None or ImageDraw is None:
        raise RuntimeError("Pillow is required to render size charts: pip install Pillow")
    assert_odin_safe_spec(spec)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    width, height = CANVAS_SIZE
    img = Image.new("RGB", (width, height), "#FFFFFF")
    draw = ImageDraw.Draw(img)

    title = str(spec["title"])
    subtitle = str(spec["subtitle"])
    headers = list(spec["headers"])
    rows = list(spec["rows"])
    extra_note = str(spec.get("extra_note") or "")

    margin_x = 52
    table_w = width - margin_x * 2
    ncols = len(headers)
    col_weights = spec.get("col_weights")
    if not col_weights or len(col_weights) != ncols:
        col_weights = [1.0] * ncols
    total_w = sum(col_weights)
    col_widths = [int(round(table_w * w / total_w)) for w in col_weights]
    col_widths[-1] += table_w - sum(col_widths)

    n_rows = len(rows)
    header_h = 84
    if n_rows <= 2:
        row_h = 96
    elif n_rows <= 4:
        row_h = 86
    elif n_rows <= 6:
        row_h = 74
    else:
        row_h = 62
    table_h = header_h + row_h * n_rows

    title_block_h = 158
    extra_h = 68 if extra_note else 0
    footer_h = 72
    total_content_h = title_block_h + table_h + extra_h + footer_h
    top_y = max(48, (height - total_content_h) // 2)

    # Title
    f_title = load_font(54, bold=True, custom_font_path=custom_font_path)
    tb = draw.textbbox((0, 0), title, font=f_title)
    draw.text(((width - (tb[2] - tb[0])) // 2, top_y), title, fill="#111827", font=f_title)

    # Divider accent
    line_w = 110
    draw.rectangle([width // 2 - line_w // 2, top_y + 80, width // 2 + line_w // 2, top_y + 85], fill="#1F2937")

    # Neutral Odin-safe subtitle
    f_sub = fit_text(draw, subtitle, table_w, 26, 18, bold=False, custom_font_path=custom_font_path)
    sb = draw.textbbox((0, 0), subtitle, font=f_sub)
    draw.text(((width - (sb[2] - sb[0])) // 2, top_y + 102), subtitle, fill="#4B5563", font=f_sub)

    # Table grid
    ty = top_y + title_block_h
    x0, y0 = margin_x, ty
    x1, y1 = margin_x + table_w, ty + table_h

    draw.rectangle([x0, y0, x1, y0 + header_h], fill="#F1F5F9")
    for r_i in range(n_rows):
        ry0 = y0 + header_h + r_i * row_h
        if r_i % 2 == 1:
            draw.rectangle([x0, ry0, x1, ry0 + row_h], fill="#F8FAFC")

    draw.line([(x0, y0 + header_h), (x1, y0 + header_h)], fill="#475569", width=2)
    for r_i in range(1, n_rows):
        ry = y0 + header_h + r_i * row_h
        draw.line([(x0, ry), (x1, ry)], fill="#CBD5E1", width=2)

    cx = x0
    for c_i in range(ncols - 1):
        cx += col_widths[c_i]
        draw.line([(cx, y0), (cx, y1)], fill="#CBD5E1", width=2)
    draw.rectangle([x0, y0, x1, y1], outline="#334155", width=3)

    # Header text
    cx = x0
    for c_i, h_text in enumerate(headers):
        cw = col_widths[c_i]
        lines = str(h_text).split("\n")
        if len(lines) == 1:
            f = fit_text(draw, h_text, cw - 14, 26, 16, bold=True, custom_font_path=custom_font_path)
            b = draw.textbbox((0, 0), h_text, font=f)
            draw.text(
                (cx + (cw - (b[2] - b[0])) // 2, y0 + (header_h - (b[3] - b[1])) // 2 - b[1]),
                h_text,
                fill="#0F172A",
                font=f,
            )
        else:
            f1 = fit_text(draw, lines[0], cw - 12, 24, 15, bold=True, custom_font_path=custom_font_path)
            f2 = fit_text(draw, lines[1], cw - 12, 20, 14, bold=False, custom_font_path=custom_font_path)
            b1 = draw.textbbox((0, 0), lines[0], font=f1)
            b2 = draw.textbbox((0, 0), lines[1], font=f2)
            h1, h2 = b1[3] - b1[1], b2[3] - b2[1]
            sy = y0 + (header_h - (h1 + 6 + h2)) // 2
            draw.text((cx + (cw - (b1[2] - b1[0])) // 2, sy - b1[1]), lines[0], fill="#0F172A", font=f1)
            draw.text((cx + (cw - (b2[2] - b2[0])) // 2, sy + h1 + 6 - b2[1]), lines[1], fill="#475569", font=f2)
        cx += cw

    # Data cells
    for r_i, row in enumerate(rows):
        ry0 = y0 + header_h + r_i * row_h
        cx = x0
        for c_i, val in enumerate(row):
            cw = col_widths[c_i]
            is_first = c_i == 0
            lines = str(val).split("\n")
            if len(lines) == 1:
                f = fit_text(
                    draw,
                    lines[0],
                    cw - 14,
                    27 if is_first else 25,
                    15,
                    bold=is_first,
                    custom_font_path=custom_font_path,
                )
                b = draw.textbbox((0, 0), lines[0], font=f)
                draw.text(
                    (cx + (cw - (b[2] - b[0])) // 2, ry0 + (row_h - (b[3] - b[1])) // 2 - b[1]),
                    lines[0],
                    fill="#111827",
                    font=f,
                )
            else:
                f1 = fit_text(draw, lines[0], cw - 12, 23, 15, bold=is_first, custom_font_path=custom_font_path)
                f2 = fit_text(draw, lines[1], cw - 12, 19, 13, bold=False, custom_font_path=custom_font_path)
                b1 = draw.textbbox((0, 0), lines[0], font=f1)
                b2 = draw.textbbox((0, 0), lines[1], font=f2)
                h1, h2 = b1[3] - b1[1], b2[3] - b2[1]
                sy = ry0 + (row_h - (h1 + 6 + h2)) // 2
                draw.text((cx + (cw - (b1[2] - b1[0])) // 2, sy - b1[1]), lines[0], fill="#111827", font=f1)
                draw.text((cx + (cw - (b2[2] - b2[0])) // 2, sy + h1 + 6 - b2[1]), lines[1], fill="#475569", font=f2)
            cx += cw

    # Optional neutral note
    cur_y = y1 + 22
    if extra_note:
        box_h = 48
        draw.rounded_rectangle([x0, cur_y, x1, cur_y + box_h], radius=8, fill="#F8FAFC", outline="#E2E8F0", width=2)
        f_ex = fit_text(draw, extra_note, table_w - 28, 21, 14, bold=False, custom_font_path=custom_font_path)
        eb = draw.textbbox((0, 0), extra_note, font=f_ex)
        draw.text(
            ((width - (eb[2] - eb[0])) // 2, cur_y + (box_h - (eb[3] - eb[1])) // 2 - eb[1]),
            extra_note,
            fill="#334155",
            font=f_ex,
        )
        cur_y += box_h + 20

    # Measurement tolerance footer
    footer = "温馨提示：以上数据为平铺手工测量，因测量方式不同存在 1-3cm 误差属正常范围，仅供参考。"
    f_ft = fit_text(draw, footer, table_w, 21, 14, bold=False, custom_font_path=custom_font_path)
    fb = draw.textbbox((0, 0), footer, font=f_ft)
    draw.text(((width - (fb[2] - fb[0])) // 2, cur_y + 4), footer, fill="#64748B", font=f_ft)

    img.save(out_path, format="JPEG", quality=93, subsampling=0)
    return {
        "path": str(out_path.resolve()),
        "file_name": out_path.name,
        "sha256": sha256_file(out_path),
        "width": width,
        "height": height,
        "bytes": out_path.stat().st_size,
        "archetype": spec.get("archetype", "generic"),
        "row_count": len(rows),
        "subtitle": subtitle,
    }


def _output_filename(spu_id: str, naming_style: str) -> str:
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", str(spu_id))
    if naming_style == "meituan":
        return f"{safe_id}_14_尺码表_01.jpg"
    return f"{safe_id}_sizechart.jpg"


def _render_worker(payload: tuple[dict[str, Any], str, str, str]) -> dict[str, Any]:
    item, out_dir_str, naming_style, custom_font_path = payload
    spu_id = str(item.get("spuId") or item.get("spu_id") or "").strip()
    if not spu_id:
        raise ValueError("manifest_item_missing_spu_id")
    spec = build_size_chart_spec(item)
    out_path = Path(out_dir_str) / _output_filename(spu_id, naming_style)
    receipt = render_size_chart_image(spec, out_path, custom_font_path=custom_font_path)
    return {
        "spuId": spu_id,
        "spuName": str(item.get("spuName") or item.get("spu_name") or item.get("title") or item.get("name") or ""),
        "cat": str(item.get("mtCategoryPath") or item.get("categoryPath") or item.get("categoryName") or item.get("category_name") or item.get("category") or ""),
        "pictureType": 14,
        "pictureTitle": "尺码表",
        "replaceExisting": bool(item.get("replaceExisting", True)),
        "engine": "local_parametric",
        "externalApiCost": 0,
        **receipt,
    }


def generate_batch(
    items: list[dict[str, Any]],
    output_dir: Path,
    *,
    naming_style: str = "qnh",
    workers: int = 4,
    custom_font_path: str = "",
) -> list[dict[str, Any]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    jobs = [(item, str(output_dir), naming_style, custom_font_path) for item in items]
    if workers <= 1 or len(jobs) <= 4:
        return [_render_worker(job) for job in jobs]
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_render_worker, jobs))


def download_temp_image(url: str, cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
    target = cache_dir / f"{key}.img"
    if target.is_file() and target.stat().st_size > 200:
        return target
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = resp.read(MAX_DOWNLOAD_BYTES + 1)
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise ValueError("remote_image_too_large")
    target.write_bytes(data)
    return target


# ---------------------------------------------------------------------------
# 5. CLI Entrypoint (inspect / generate)
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Zero-cost local size-chart recognition & parametric generator (pictureType=14)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_inspect = sub.add_parser("inspect", help="Inspect an existing image file or URL for size-chart validity.")
    p_inspect.add_argument("--image", help="Local image file path")
    p_inspect.add_argument("--url", help="Remote image URL to download and inspect")
    p_inspect.add_argument("--ocr-text", default=None, help="Pre-extracted OCR text (skips running local OCR)")
    p_inspect.add_argument("--expected-brand", default="", help="Current SPU brand name")
    p_inspect.add_argument("--cache-dir", default="", help="Download cache directory when using --url")

    p_gen = sub.add_parser("generate", help="Generate 1080x1080 local parametric size charts from a JSON manifest.")
    p_gen.add_argument("--input", required=True, help="Input JSON file containing items/products list")
    p_gen.add_argument("--output-dir", required=True, help="Directory where rendered JPEG charts are saved")
    p_gen.add_argument("--manifest-out", required=True, help="Output manifest JSON path with SHA-256 receipts")
    p_gen.add_argument("--naming-style", choices=("qnh", "meituan"), default="qnh")
    p_gen.add_argument("--workers", type=int, default=4)
    p_gen.add_argument("--font-path", default="", help="Optional explicit CJK TTF/TTC font path")
    p_gen.add_argument("--limit", type=int, default=0, help="Optional max items to render (0 = all)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "inspect":
        if args.ocr_text is not None and not args.image and not args.url:
            result = inspect_size_chart_text(args.ocr_text, expected_brand=args.expected_brand)
        else:
            if args.url:
                cache = Path(args.cache_dir) if args.cache_dir else Path.cwd() / ".sizechart-inspect-cache"
                img_path = download_temp_image(args.url, cache)
            elif args.image:
                img_path = Path(args.image)
            else:
                raise SystemExit("Either --image, --url, or --ocr-text is required")
            result = inspect_image_file(
                img_path,
                ocr_text=args.ocr_text,
                expected_brand=args.expected_brand,
            )
        print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "generate":
        payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
        raw_items = (
            payload
            if isinstance(payload, list)
            else (payload.get("items") or payload.get("products") or [])
        )
        if args.limit > 0:
            raw_items = raw_items[: args.limit]
        rendered = generate_batch(
            raw_items,
            Path(args.output_dir).resolve(),
            naming_style=args.naming_style,
            workers=max(1, int(args.workers)),
            custom_font_path=args.font_path,
        )
        manifest_path = Path(args.manifest_out).resolve()
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_doc = {
            "schema": "local-size-chart-manifest-v1",
            "picture_type": 14,
            "picture_title": "尺码表",
            "engine": "local_parametric",
            "external_api_cost": 0,
            "naming_style": args.naming_style,
            "total": len(rendered),
            "items": rendered,
        }
        manifest_path.write_text(json.dumps(manifest_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            json.dumps(
                {
                    "ok": True,
                    "total": len(rendered),
                    "external_api_cost": 0,
                    "manifest_out": str(manifest_path),
                },
                ensure_ascii=False,
            )
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
