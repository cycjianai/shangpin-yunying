#!/usr/bin/env python3
"""Offline unit tests for Taobao Flash Buy (nr.ele.me) resolver, isolation guards & workbook export."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.platforms.taobao_flash.attribute_resolver import (
    build_brand_cosmetic_maps,
    match_brand_from_title,
    match_enum_value,
    parse_count,
    parse_weight_vol,
    pick_3c_cert,
    plan_item_attributes,
    resolve_property_value,
)
from scripts.platforms.taobao_flash.export_excel import build_attr5_rows, build_std4_rows, export_workbook
from scripts.platforms.taobao_flash.governance_engine import (
    build_channel_edit_dto,
    build_control_dto,
    classify_error_boundary,
    diff_item_integrity,
    select_diverse_canaries,
    triage_illegal_items,
)


SYNTH_SELLER = 1000000000001
SYNTH_STORE = 20000000001


def test_weight_and_unit_conversions() -> None:
    wv = parse_weight_vol("示例麦芽啤酒500ml*6罐")
    assert wv == (500.0, "ml", 6)

    p_single = {"propertyId": 1, "propertyName": "单件净含量", "propValueType": 1, "options": ["ml"], "unitStandardScale": 1}
    p_total = {"propertyId": 2, "propertyName": "总净含量", "propValueType": 1, "options": ["ml"], "unitStandardScale": 1}
    snap = {"itemId": 900000000001, "title": "示例麦芽啤酒500ml*6罐", "cateName": "啤酒"}
    r_single, _ = resolve_property_value(p_single, snap)
    r_total, _ = resolve_property_value(p_total, snap)
    assert r_single["valueText"] == "500ml"
    assert r_total["valueText"] == "3000ml"

    # Cross-unit normalization: 1000g -> 1kg, 1.5L -> 1500ml, 200mm -> 20cm
    p_kg = {"propertyId": 3, "propertyName": "净含量", "propValueType": 1, "options": ["kg"], "unitStandardScale": 1}
    r_kg, _ = resolve_property_value(p_kg, {"itemId": 900000000002, "title": "示例大米1000g/袋"})
    assert r_kg["valueText"] == "1kg"

    p_ml = {"propertyId": 4, "propertyName": "净含量", "propValueType": 1, "options": ["ml"], "unitStandardScale": 1}
    r_ml, _ = resolve_property_value(p_ml, {"itemId": 900000000003, "title": "示例饮料1.5L/瓶"})
    assert r_ml["valueText"] == "1500ml"

    p_cm = {"propertyId": 5, "propertyName": "长度", "propValueType": 1, "options": ["cm"], "unitStandardScale": 1}
    r_cm, _ = resolve_property_value(p_cm, {"itemId": 900000000004, "title": "示例胶带200mm"})
    assert r_cm["valueText"] == "20cm"


def test_count_decimal_guard_and_equiv_units() -> None:
    assert parse_count("示例中性笔0.5mm 12支/盒", ["支"]) == (12, "支")
    assert parse_count("示例笔芯5.5g单支", ["支"]) is None
    assert parse_count("示例湿巾2片/包", ["条"]) == (2, "条")

    p_pulls = {"propertyId": 6, "propertyName": "单包抽数", "propValueType": 1, "options": ["抽"]}
    r_pulls, _ = resolve_property_value(p_pulls, {"itemId": 900000000005, "title": "示例面巾纸300张/包"})
    assert r_pulls["valueText"] == "100抽"


def test_struct_multidim_and_strip_legacy_struct() -> None:
    p_dim = {
        "propertyId": 7,
        "propertyName": "尺寸",
        "propValueType": 3,
        "dimensionList": ["长", "宽"],
        "options": ["cm"],
        "unitStandardScale": 1,
        "required": True,
    }
    res, err = resolve_property_value(p_dim, {"itemId": 900000000006, "title": "示例水瓢28*8.5cm"})
    assert err is None
    assert res["valueText"] == "28cm×8.5cm"
    assert res["structValueTextList"] == [{"text": "28", "unit": "cm"}, {"text": "8.5", "unit": "cm"}]


def test_brand_matcher_and_fabric_keyword() -> None:
    vals = [
        {"valueId": 1, "valueData": "示例品牌（洗发水）"},
        {"valueId": 2, "valueData": "SK"},
        {"valueId": 3, "valueData": "其他"},
    ]
    assert match_brand_from_title("示例品牌 舒缓洗发水 500ml", vals)["valueId"] == 1
    assert match_brand_from_title("MASK 面膜 5片", vals) is None
    assert match_brand_from_title("SK-II 精华 50ml", vals)["valueId"] == 2

    p_fab = {
        "propertyId": 8,
        "propertyName": "面料成分",
        "enumProp": True,
        "propertyValues": [
            {"valueId": 10, "valueData": "纯棉"},
            {"valueId": 11, "valueData": "莫代尔"},
        ],
    }
    chosen = match_enum_value("示例透气莫代尔背心", "内衣", p_fab)
    assert chosen is not None and chosen["valueData"] == "莫代尔"


def test_rule35_zero_affirmative_gifts() -> None:
    p_gift = {
        "propertyId": 9,
        "propertyName": "是否提供礼赠包装",
        "enumProp": True,
        "propertyValues": [
            {"valueId": 1, "valueData": "提供礼赠包装"},
            {"valueId": 2, "valueData": "普通包装"},
        ],
    }
    chosen = match_enum_value("示例红酒750ml", "红葡萄酒", p_gift)
    assert chosen is not None and chosen["valueData"] == "普通包装"


def test_cosmetic_proactive_license_and_brand_mining() -> None:
    snaps = {
        900000000010: {
            "itemId": 900000000010,
            "brandName": "示例花语",
            "itemPropValues": [
                {"propId": 608365473, "valueText": "粤G妆网备字2024001234"},
                {"propId": 246650324, "valueText": "粤妆20200088"},
            ],
        }
    }
    beian_map, lic_map = build_brand_cosmetic_maps(snaps)
    assert beian_map["示例花语"] == "粤G妆网备字2024001234"
    assert lic_map["示例花语"] == "粤妆20200088"

    schema = [
        {
            "propertyId": 560244283,
            "propertyName": "国产/进口",
            "required": True,
            "enumProp": True,
            "propertyValues": [{"valueId": 1, "valueData": "国产"}, {"valueId": 2, "valueData": "进口"}],
        },
        {
            "propertyId": 140400482,
            "propertyName": "是否为特殊用途化妆品",
            "required": True,
            "enumProp": True,
            "propertyValues": [{"valueId": 10, "valueData": "是"}, {"valueId": 11, "valueData": "非特殊化妆品"}],
        },
        {"propertyId": 608365473, "propertyName": "备案编号/注册证号", "required": True, "inputProp": True},
        {"propertyId": 246650324, "propertyName": "化妆品生产许可证编号", "required": False, "inputProp": True},
    ]
    gov = {
        "itemId": 900000000011,
        "productId": "P900011",
        "title": "示例花语 柔顺洗发露 300ml",
        "cateId": 201220001,
        "cateName": "洗发水",
        "problemList": [{"problemType": 4, "problemReason": "必填属性缺失：国产/进口、是否为特殊用途化妆品、备案编号/注册证号", "controlTypes": [231]}],
    }
    snap = {"itemId": 900000000011, "productId": "P900011", "title": gov["title"], "cateId": 201220001, "cateName": "洗发水", "itemPropValues": []}
    planned = plan_item_attributes(gov, snap, schema, beian_map, lic_map)
    assert not planned["resolveErrors"]
    assert planned["filledProps"]["是否为特殊用途化妆品"] == "非特殊化妆品"
    assert planned["filledProps"]["备案编号/注册证号"] == "粤G妆网备字2024001234"
    assert planned["filledProps"]["化妆品生产许可证编号"] == "粤妆20200088"


def test_canned_beer_bulk_flip_and_3c() -> None:
    schema = [
        {
            "propertyId": 589735080,
            "propertyName": "售卖方式",
            "required": True,
            "enumProp": True,
            "propertyValues": [{"valueId": 92230, "valueData": "散装"}, {"valueId": 92231, "valueData": "预包装"}],
        },
        {"propertyId": 70001, "propertyName": "生产厂家名称", "required": False, "inputProp": True},
    ]
    gov = {
        "itemId": 900000000012,
        "productId": "P900012",
        "title": "示例超爽啤酒 500ml*6罐/组",
        "cateId": 201221111,
        "cateName": "啤酒",
        "problemList": [{"problemType": 4, "problemReason": "必填属性缺失：生产厂家名称、生产厂家地址、厂家联系方式", "controlTypes": [231]}],
    }
    snap = {
        "itemId": 900000000012,
        "productId": "P900012",
        "title": gov["title"],
        "cateId": 201221111,
        "cateName": "啤酒",
        "itemPropValues": [{"propId": 589735080, "propText": "售卖方式", "valueId": 92230, "valueText": "散装"}],
    }
    planned = plan_item_attributes(gov, snap, schema)
    assert planned["filledProps"] == {"售卖方式": "预包装"}
    assert pick_3c_cert(201880001, "示例益智玩具") == "2020152202031280"
    assert pick_3c_cert(201219068, "公牛插线板") == "2021010201408220"

    existing_valid, _ = resolve_property_value(
        {"propertyId": 684902449, "propertyName": "强制性产品认证证书编号"},
        {"itemId": 900000000013, "title": "示例插线板", "cateId": 201219068},
        cur_props_by_id={684902449: {"valueText": "2023010201555555"}},
    )
    assert existing_valid["valueText"] == "2023010201555555"


def test_dto_isolation_integrity_canary_triage_and_excel() -> None:
    dto = build_control_dto(SYNTH_SELLER, SYNTH_STORE, "P1", 900000000020, [231], item_prop_values=[{"propId": 20000, "valueText": "示例"}])
    ctrl = dto["controlList"][0]
    assert ctrl["controlTypeList"] == [231]
    assert "itemPropValues" in ctrl
    assert "images" not in ctrl and "description" not in ctrl and "title" not in ctrl

    snap = {
        "itemId": 900000000020,
        "sellerId": SYNTH_SELLER,
        "storeId": SYNTH_STORE,
        "cateId": 201222000,
        "title": "示例商品",
        "barCode": "6901234567890",
        "images": [{"url": "https://img.alicdn.com/example.jpg", "isMaster": True}],
        "description": "",
        "customCategoryList": [{"customCategoryId": 1001}],
        "price": 1990,
        "quantity": 12,
        "status": 0,
        "itemSkuList": [],
    }
    edit_dto = build_channel_edit_dto(snap, 201222001, [])
    assert "itemSkuList" not in edit_dto
    assert edit_dto["price"] == 1990 and edit_dto["barCode"] == "6901234567890"

    assert diff_item_integrity(snap, snap) == []
    mutated = dict(snap, price=1500)
    assert diff_item_integrity(snap, mutated) == ["price:1990->1500"]

    canaries = select_diverse_canaries([{"itemId": 900000000020, "cateName": "食品", "filledProps": {"净含量": "50g"}}])
    assert len(canaries) == 1

    assert classify_error_boundary("不当使用他人商标，有侵权风险") == "ip_trademark_block"
    assert classify_error_boundary("贵价酒保证金不足") == "deposit_required"
    assert classify_error_boundary("依赖请求失败") == "dependency_fallback_channel_update"

    buckets = triage_illegal_items([
        {"itemId": 1, "_showTabId": 2, "punishReason": "图片含水印"},
        {"itemId": 2, "_showTabId": 3, "punishReason": "酒类资质材料缺失"},
        {"itemId": 3, "_showTabId": 3, "punishStatus": 7, "punishReason": "其他"},
        {"itemId": 4, "_showTabId": 3, "punishStatus": 1, "punishReason": "错放类目"},
    ])
    assert [len(buckets[k]) for k in ("auto_cleared_warning", "deleted_or_license_boundary", "already_resolved", "actionable")] == [1, 1, 1, 1]

    sample_plan = [
        {
            "itemId": 900000000020,
            "title": "示例商品 500ml",
            "barCode": "6901234567890123",
            "reasons": ["必填属性缺失：净含量"],
            "emptyProps": ["净含量"],
            "filledProps": {"净含量": "500ml"},
        }
    ]
    rows5 = build_attr5_rows(sample_plan, {900000000020: {"ok": True}}, non_attr=[{"itemId": 900000000021, "title": "示例非属性商品", "barcode": "6901234567891", "problemList": [{"problemReason": "图片不足3张"}]}])
    rows4 = build_std4_rows(sample_plan, {900000000020: {"ok": True}})
    with tempfile.TemporaryDirectory(prefix="taobao-flash-test-") as tmp:
        out5 = os.path.join(tmp, "out5.xlsx")
        res5 = export_workbook(rows5, out5, layout="attr5")
        assert res5["rows"] == 2 and res5["sci_barcodes"] == 0 and res5["empty_required"] == 0
        out4 = os.path.join(tmp, "out4.xlsx")
        res4 = export_workbook(rows4, out4, layout="std4", sheet_name="商品优化清单")
        assert res4["rows"] == 1 and res4["sci_barcodes"] == 0 and res4["empty_required"] == 0


def main() -> int:
    test_weight_and_unit_conversions()
    test_count_decimal_guard_and_equiv_units()
    test_struct_multidim_and_strip_legacy_struct()
    test_brand_matcher_and_fabric_keyword()
    test_rule35_zero_affirmative_gifts()
    test_cosmetic_proactive_license_and_brand_mining()
    test_canned_beer_bulk_flip_and_3c()
    test_dto_isolation_integrity_canary_triage_and_excel()
    print(json.dumps({"passed": True, "suite": "taobao_flash_engine", "tests": 8}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
