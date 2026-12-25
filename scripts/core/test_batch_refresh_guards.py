#!/usr/bin/env python3
"""Unit tests for v1.9.9 batch refresh & Meituan direct category-attribute guards."""

from __future__ import annotations

import json
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from batch_refresh_guards import (  # noqa: E402
    atomic_verify_xlsx_zip,
    audit_repair_prompt_no_negative_echo,
    build_positive_only_image_repair_prompt,
    classify_meituan_direct_save_blocker,
    classify_title_hook_mode,
    deduplicate_cross_batch_items,
    infer_pen_refillable,
    normalize_leading_hook_spacing,
    resolve_category_unit_badge,
    should_skip_meituan_backfill_attr,
    strip_glued_model_tokens,
    validate_and_normalize_hook_title,
)


def test_title_hook_routing_and_homonym_guards() -> None:
    # Stationery items -> standard format without leading brackets
    assert classify_title_hook_mode("晨光按动中性笔黑色0.5mm碳素水笔1支")["use_hook"] is False
    assert classify_title_hook_mode("得力12色油画棒儿童美术蜡笔1盒")["use_hook"] is False
    assert classify_title_hook_mode("学生考试2B铅笔涂卡笔10支")["use_hook"] is False
    assert classify_title_hook_mode("4B美术绘图干净少屑橡皮1块")["use_hook"] is False
    assert classify_title_hook_mode("牛皮纸标准邮政信封10个装")["use_hook"] is False
    assert classify_title_hook_mode("晨光按动中性笔替芯0.5mm子弹头黑色")["use_hook"] is False

    # Cross-category homonyms -> MUST NOT misclassify as stationery!
    assert classify_title_hook_mode("汽车防撞贴车门防刮条蜡笔小新卡通装饰2条装")["use_hook"] is True
    assert classify_title_hook_mode("高腰显瘦弹力针织包臀铅笔裙女款")["use_hook"] is True
    assert classify_title_hook_mode("高弹力不伤发黑色扎头发橡皮筋发圈50根")["use_hook"] is True
    assert classify_title_hook_mode("厨房家务洗碗加厚防水乳胶橡皮手套1双")["use_hook"] is True
    assert classify_title_hook_mode("复古链条单肩斜挎菱格信封包女包")["use_hook"] is True
    assert classify_title_hook_mode("免手洗平板拖把替芯超细纤维替换布2片")["use_hook"] is True

    # Regulated medical / tobacco / infant formula -> exempt
    assert classify_title_hook_mode("医用外科无菌敷贴创可贴20片")["use_hook"] is False
    assert classify_title_hook_mode("散装称重红富士苹果")["use_hook"] is False


def test_hook_validation_dedup_and_spacing() -> None:
    assert normalize_leading_hook_spacing("【加厚防滑】   家用浴室静音软底拖鞋") == "【加厚防滑】家用浴室静音软底拖鞋"

    valid = validate_and_normalize_hook_title("【双层锁温】大容量玻璃内胆家用保温热水瓶", used_hooks={"加厚防滑"})
    assert valid["ok"] is True
    assert valid["hook"] == "双层锁温"

    weak = validate_and_normalize_hook_title("【品质好物】大容量玻璃内胆家用保温热水瓶")
    assert weak["ok"] is False and "weak_generic_hook" in weak["errors"]

    with_digit = validate_and_normalize_hook_title("【48h保温】大容量玻璃内胆家用保温热水瓶")
    assert with_digit["ok"] is False and "unverified_digit_in_hook" in with_digit["errors"]

    dup = validate_and_normalize_hook_title("【双层锁温】不锈钢真空保温杯", used_hooks={"双层锁温"})
    assert dup["ok"] is False and "duplicate_store_hook" in dup["errors"]

    dbl = validate_and_normalize_hook_title("【双层锁温】【真空内胆】不锈钢保温杯")
    assert dbl["ok"] is False and "double_leading_hook" in dbl["errors"]


def test_glued_model_token_masking_and_unit_badges() -> None:
    masked = strip_glued_model_tokens("美工刀H2套装含刀片 螺丝刀VDS10升级柄 A4文件夹1个")
    assert "2套" not in masked
    assert "10升" not in masked
    assert "1个" in masked

    assert resolve_category_unit_badge("防蓝光高清老花镜时尚超轻眼镜") == "1副"
    assert resolve_category_unit_badge("回力休闲运动帆布板鞋男款") == "1双"
    assert resolve_category_unit_badge("不锈钢厨房锋利裁缝剪刀") == "1把"
    assert resolve_category_unit_badge("高粘度透明封箱打包胶带") == "1卷"
    assert resolve_category_unit_badge("松下CR2032汽车遥控器纽扣电池") == "1粒"
    assert resolve_category_unit_badge("得力直液式走珠笔0.5mm黑色") == "1支"


def test_positive_only_repair_prompt_guard() -> None:
    prompt = build_positive_only_image_repair_prompt("直液式走珠笔", ["保留透明储墨视窗与拔帽结构，严守单支特写。"])
    assert audit_repair_prompt_no_negative_echo(prompt, ["直液式替芯", "按动笔"]) == []
    bad_prompt = prompt + " 注意不要写成直液式替芯"
    assert audit_repair_prompt_no_negative_echo(bad_prompt, ["直液式替芯"]) == ["直液式替芯"]


def test_meituan_subtype_isolation_and_blockers() -> None:
    # Manual hand tool MUST skip 供电方式; electric drill keeps it eligible
    skip_manual, reason_manual = should_skip_meituan_backfill_attr(
        "供电方式", is_required=False, title="铬钒钢十字一字手动螺丝刀", category_name="五金工具"
    )
    assert skip_manual is True and reason_manual == "irrelevant_power_attr_on_non_powered_item"

    skip_powered, _ = should_skip_meituan_backfill_attr(
        "供电方式", is_required=False, title="家用锂电充电式手电钻", category_name="五金工具"
    )
    assert skip_powered is False

    skip_cart, reason_cart = should_skip_meituan_backfill_attr(
        "车轮材质", is_required=False, title="不锈钢S型厨房挂钩4个装", category_name="家居五金"
    )
    assert skip_cart is True and reason_cart == "irrelevant_cart_attr_on_non_cart_item"

    skip_3c, reason_3c = should_skip_meituan_backfill_attr(
        "生产者（制造商）统一社会信用代码", is_required=False, title="国标新国标多孔插座", has_3c_context=True
    )
    assert skip_3c is True and reason_3c == "protected_3c_consistency_guard"

    assert infer_pen_refillable("小米巨能写中性笔0.5mm黑色") == "不可换芯"
    assert infer_pen_refillable("晨光直液式走珠笔黑色") == "不可换芯"
    assert infer_pen_refillable("得力普通按动中性笔") is None

    assert classify_meituan_direct_save_blocker({"sellStatus": 1, "auditStatus": 3}) == "blocked_audit_rejected_lock"
    assert classify_meituan_direct_save_blocker({"sellStatus": 0, "auditStatus": 1}, "商品条形码格式校验不通过") == "blocked_preexisting_barcode"
    assert classify_meituan_direct_save_blocker({"sellStatus": 0, "auditStatus": 1}, "") is None


def test_cross_batch_dedup_and_atomic_xlsx_zip() -> None:
    prior = [
        {"spu_id": "1001", "barcode": "6900000000011", "sku_code": "SKU-A1"},
        {"spu_id": "1002", "barcode": "6900000000028", "sku_code": "SKU-A2"},
    ]
    candidates = [
        {"spu_id": "1001", "barcode": "6900000000011", "sku_code": "SKU-A1"},  # same SPU as Batch 1
        {"spu_id": "2099", "barcode": "6900000000028", "sku_code": "SKU-A2"},  # recreated SPU with same barcode+sku_code
        {"spu_id": "3001", "barcode": "6900000000035", "sku_code": "SKU-A3"},  # genuine new item
        {"spu_id": "3001", "barcode": "6900000000035", "sku_code": "SKU-A3"},  # duplicate across multi-filter export
    ]
    result = deduplicate_cross_batch_items(candidates, prior)
    assert len(result["kept"]) == 1 and result["kept"][0]["spu_id"] == "3001"
    reasons = [d["dedup_reason"] for d in result["duplicates"]]
    assert reasons == ["prior_batch_spu_id", "prior_batch_barcode_and_sku_code", "current_batch_spu_id"]

    with tempfile.TemporaryDirectory(prefix="xlsx-verify-") as tmp:
        good_xlsx = Path(tmp) / "valid.xlsx"
        with zipfile.ZipFile(good_xlsx, "w") as zf:
            zf.writestr("[Content_Types].xml", "<Types/>")
            zf.writestr("xl/workbook.xml", "<workbook/>")
        assert atomic_verify_xlsx_zip(good_xlsx) is True

        bad_xlsx = Path(tmp) / "corrupt.xlsx"
        bad_xlsx.write_bytes(b"not-a-valid-zip-container")
        assert atomic_verify_xlsx_zip(bad_xlsx) is False


def main() -> int:
    test_title_hook_routing_and_homonym_guards()
    test_hook_validation_dedup_and_spacing()
    test_glued_model_token_masking_and_unit_badges()
    test_positive_only_repair_prompt_guard()
    test_meituan_subtype_isolation_and_blockers()
    test_cross_batch_dedup_and_atomic_xlsx_zip()
    print(json.dumps({"passed": True, "suite": "batch_refresh_guards_v1.9.9", "tests": 6}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
