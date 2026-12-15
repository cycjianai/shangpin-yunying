#!/usr/bin/env python3
"""Regression tests for zero-cost local size-chart recognition, Odin guard, and parametric rendering."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

import local_size_chart_engine as engine


ROOT = Path(__file__).resolve().parent.parent
ENGINE_SCRIPT = ROOT / "scripts" / "local_size_chart_engine.py"


def test_decoy_and_valid_ocr_recognition() -> None:
    # 1. Valid size chart OCR passes
    valid = engine.inspect_size_chart_text(
        "详细尺码参考表 尺码 衣长(cm) 胸围(cm) 建议体重(斤) S 60 94 80-95 M 62 98 95-110"
    )
    assert valid["valid"] is True, valid
    assert valid["reason"] == "valid_size_chart"

    # 2. AI watermark decoy ("如何挑选袜子 + AI生成") MUST be rejected
    ai_decoy = engine.inspect_size_chart_text(
        "如何挑选袜子 中筒袜 短袜 船袜 适合日常穿搭 AI生成"
    )
    assert ai_decoy["valid"] is False, ai_decoy
    assert "ai_watermark" in ai_decoy["decoy_hits"]

    # 3. D-denier selection guide with third-party brand logo MUST be rejected
    d_decoy = engine.inspect_size_chart_text(
        "如何选D数 80D春秋薄款 200D加绒款 他牌商标示例",
        expected_brand="自有品牌",
        forbidden_brands=["他牌商标示例"],
    )
    assert d_decoy["valid"] is False, d_decoy
    assert any(hit.startswith("decoy_selection_guide") for hit in d_decoy["decoy_hits"])
    assert any(hit.startswith("third_party_brand:") for hit in d_decoy["decoy_hits"])

    # 4. Generic non-chart text without body dimensions MUST be rejected
    no_dim = engine.inspect_size_chart_text("新款春夏百搭纯棉舒适 breathable 黑色 白色")
    assert no_dim["valid"] is False
    assert no_dim["reason"] == "missing_size_or_dimension_table"


def test_evaluate_spu_size_chart_need() -> None:
    # Missing slot 14
    r1 = engine.evaluate_spu_size_chart_need({"spuId": "1001", "existingSlot14Urls": []})
    assert r1["needs_generation"] is True
    assert r1["action"] == "generate_missing"
    assert r1["external_api_cost"] == 0

    # Store-custom hidden empty slot 14 even when HQ has a URL
    r2 = engine.evaluate_spu_size_chart_need(
        {
            "spuId": "1002",
            "existingSlot14Urls": ["https://example.invalid/hq.jpg"],
            "storeSlot14Customized": True,
            "storeSlot14Urls": [],
        }
    )
    assert r2["needs_generation"] is True
    assert r2["action"] == "penetrate_store_custom"
    assert r2["store_custom_override_needed"] is True

    # Existing slot 14 rejected by OCR decoy check
    r3 = engine.evaluate_spu_size_chart_need(
        {
            "spuId": "1003",
            "existingSlot14Urls": ["https://example.invalid/bad.jpg"],
        },
        existing_ocr_text="如何挑选袜子 AI生成 舒适透气",
    )
    assert r3["needs_generation"] is True
    assert r3["action"] == "replace_invalid_decoy"

    # Existing slot 14 valid text, but Meituan live audit still flags missing size chart
    r4 = engine.evaluate_spu_size_chart_need(
        {
            "spuId": "1004",
            "existingSlot14Urls": ["https://example.invalid/old.jpg"],
            "auditText": "影响流量：商品图片质量差（缺少尺码表）",
        },
        existing_ocr_text="尺码 胸围 94cm 建议体重 80-95斤",
    )
    assert r4["needs_generation"] is True
    assert r4["action"] == "replace_audit_rejected"

    # Valid existing slot 14 and clean audit -> skip
    r5 = engine.evaluate_spu_size_chart_need(
        {
            "spuId": "1005",
            "existingSlot14Urls": ["https://example.invalid/good.jpg"],
            "auditText": "",
        },
        existing_ocr_text="详细尺码参考表 尺码 胸围 94cm 建议体重 80-95斤",
    )
    assert r5["needs_generation"] is False
    assert r5["action"] == "skip_valid"


def test_odin_guard_and_all_archetypes() -> None:
    samples = [
        {
            "spuId": "900001",
            "spuName": "纯欲性感诱惑爆款神器蕾丝女士内裤",
            "mtCategoryPath": "内衣>女士内裤",
            "skus": [{"spec": "黑色 M(85-100斤)"}, {"spec": "肤色 L(100-120斤)"}],
            "expected_archetype": "women_brief",
        },
        {
            "spuId": "900002",
            "spuName": "显大无痕聚拢文胸",
            "mtCategoryPath": "内衣>文胸",
            "skus": [{"spec": "奶白 32/70AB"}, {"spec": "黑色 34/75AB"}, {"spec": "肤色 36/80AB"}],
            "expected_archetype": "bra_sized",
        },
        {
            "spuId": "900003",
            "spuName": "高腰直筒阔腿牛仔裤女",
            "mtCategoryPath": "女装>牛仔裤",
            "skus": [{"spec": "复古蓝 26"}, {"spec": "复古蓝 27"}, {"spec": "复古蓝 28"}],
            "expected_archetype": "pants_numeric",
        },
        {
            "spuId": "900004",
            "spuName": "光腿神器加绒连裤袜打底袜",
            "mtCategoryPath": "内衣>打底袜",
            "skus": [{"spec": "自然肤 均码【建议85-145斤】"}],
            "expected_archetype": "pantyhose",
        },
        {
            "spuId": "900005",
            "spuName": "长绒棉中筒袜子男士秋冬保暖袜",
            "mtCategoryPath": "内衣>袜子",
            "skus": [{"spec": "黑色 均码"}],
            "expected_archetype": "socks",
        },
        {
            "spuId": "900006",
            "spuName": "男士纯棉短袖T恤宽松上衣",
            "mtCategoryPath": "男装>T恤",
            "skus": [{"spec": "白色 L"}, {"spec": "黑色 XL"}, {"spec": "灰色 XXL"}],
            "expected_archetype": "men_top",
        },
        {
            "spuId": "900007",
            "spuName": "法式碎花收腰连衣裙女夏",
            "mtCategoryPath": "女装>裙装",
            "skus": [{"spec": "粉色 S"}, {"spec": "粉色 M"}],
            "expected_archetype": "dress_skirt",
        },
        {
            "spuId": "900008",
            "spuName": "德绒保暖睡衣家居服套装女",
            "mtCategoryPath": "内衣>睡衣套装",
            "skus": [{"spec": "杏色 M"}, {"spec": "杏色 L"}],
            "expected_archetype": "apparel_set",
        },
        {
            "spuId": "900009",
            "spuName": "连体保守显瘦女士泳衣",
            "mtCategoryPath": "运动>泳衣",
            "skus": [{"spec": "黑色 M"}, {"spec": "黑色 L"}],
            "expected_archetype": "women_swimwear",
        },
        {
            "spuId": "900010",
            "spuName": "防滑隐形透明内衣肩带 1.2cm",
            "mtCategoryPath": "内衣>内衣配件>肩带",
            "skus": [{"spec": "透明 均码"}],
            "expected_archetype": "shoulder_strap",
        },
        {
            "spuId": "900011",
            "spuName": "硅胶隐形乳贴胸贴",
            "mtCategoryPath": "内衣>乳贴",
            "skus": [{"spec": "A杯"}, {"spec": "B杯"}],
            "expected_archetype": "bra_pad_cups",
        },
        {
            "spuId": "900012",
            "spuName": "骑行防晒透气半指手套",
            "mtCategoryPath": "运动>骑行用品>手套",
            "skus": [{"spec": "黑色 均码"}],
            "expected_archetype": "gloves",
        },
        {
            "spuId": "900013",
            "spuName": "踩屎感居家防滑厚底拖鞋女",
            "mtCategoryPath": "鞋靴>拖鞋",
            "skus": [{"spec": "米色 36"}, {"spec": "米色 37"}, {"spec": "米色 38"}],
            "expected_archetype": "footwear",
        },
        {
            "spuId": "900014",
            "spuName": "儿童纯棉春秋长袖套装男童",
            "mtCategoryPath": "童装>儿童套装",
            "skus": [{"spec": "蓝色 110cm"}, {"spec": "蓝色 120cm"}, {"spec": "蓝色 130cm"}],
            "expected_archetype": "kids_apparel",
        },
        {
            "spuId": "900015",
            "spuName": "夏季冰丝防晒袖套护臂男女通用",
            "mtCategoryPath": "配饰>防晒袖套",
            "skus": [{"spec": "黑色 均码"}],
            "expected_archetype": "arm_sleeve",
        },
        {
            "spuId": "900016",
            "spuName": "女士纯棉长袖套装家居服秋冬",
            "mtCategoryPath": "内衣>家居服套装",
            "skus": [{"spec": "米色 M"}, {"spec": "米色 L"}],
            "expected_archetype": "apparel_set",
        },
    ]

    for sample in samples:
        spec = engine.build_size_chart_spec(sample)
        assert spec["archetype"] == sample["expected_archetype"], (sample["spuId"], spec["archetype"])
        assert len(spec["rows"]) >= 2, sample["spuId"]
        # Odin guard: none of the risky words from raw titles may leak into subtitle or cells!
        rendered_blob = json.dumps(spec, ensure_ascii=False)
        for bad in ("纯欲", "性感", "诱惑", "爆款", "神器", "显大", "AI生成"):
            assert bad not in rendered_blob, (sample["spuId"], bad, rendered_blob)

    # Verify explicit Odin guard fails closed when forbidden text is injected directly
    bad_spec = {
        "title": "详细尺码参考表",
        "subtitle": "纯欲性感神器 · 单位：cm",
        "headers": ["尺码", "胸围"],
        "rows": [["S", "90"], ["M", "94"]],
    }
    try:
        engine.assert_odin_safe_spec(bad_spec)
    except ValueError as exc:
        assert "odin_forbidden_text_in_size_chart" in str(exc)
    else:
        raise AssertionError("Odin guard failed to block forbidden text")


def test_cli_render_qnh_and_meituan() -> None:
    with tempfile.TemporaryDirectory(prefix="local-size-chart-test-") as tmp:
        root = Path(tmp)
        src = root / "scan.json"
        src.write_text(
            json.dumps(
                {
                    "items": [
                        {
                            "spuId": "880001",
                            "spuName": "纯欲蕾丝无痕文胸",
                            "mtCategoryPath": "内衣>文胸",
                            "skus": [{"spec": "黑色 M(95-110斤)"}, {"spec": "肤色 L(110-125斤)"}],
                        },
                        {
                            "spuId": "880002",
                            "spuName": "秋冬光腿神器加绒打底袜",
                            "mtCategoryPath": "内衣>打底袜",
                            "skus": [{"spec": "肤色 均码"}],
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # QNH mode
        qnh_out = root / "qnh-charts"
        qnh_manifest = root / "qnh-manifest.json"
        completed = subprocess.run(
            [
                sys.executable,
                str(ENGINE_SCRIPT),
                "generate",
                "--input",
                str(src),
                "--output-dir",
                str(qnh_out),
                "--manifest-out",
                str(qnh_manifest),
                "--naming-style",
                "qnh",
                "--workers",
                "1",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr or completed.stdout
        doc = json.loads(qnh_manifest.read_text(encoding="utf-8"))
        assert doc["schema"] == "local-size-chart-manifest-v1"
        assert doc["external_api_cost"] == 0
        assert doc["picture_type"] == 14
        assert doc["total"] == 2
        for entry in doc["items"]:
            img_path = Path(entry["path"])
            assert img_path.is_file()
            assert len(entry["sha256"]) == 64
            with Image.open(img_path) as im:
                assert im.size == (1080, 1080)
                assert im.mode == "RGB"

        # Meituan naming mode
        mt_out = root / "mt-charts"
        mt_manifest = root / "mt-manifest.json"
        completed_mt = subprocess.run(
            [
                sys.executable,
                str(ENGINE_SCRIPT),
                "generate",
                "--input",
                str(src),
                "--output-dir",
                str(mt_out),
                "--manifest-out",
                str(mt_manifest),
                "--naming-style",
                "meituan",
                "--workers",
                "1",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed_mt.returncode == 0, completed_mt.stderr or completed_mt.stdout
        mt_doc = json.loads(mt_manifest.read_text(encoding="utf-8"))
        assert mt_doc["items"][0]["file_name"] == "880001_14_尺码表_01.jpg"
        assert (mt_out / "880001_14_尺码表_01.jpg").is_file()

        # Inspect CLI subcommand
        inspect_res = subprocess.run(
            [
                sys.executable,
                str(ENGINE_SCRIPT),
                "inspect",
                "--ocr-text",
                "如何挑选袜子 AI生成",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert inspect_res.returncode == 0, inspect_res.stderr
        parsed_inspect = json.loads(inspect_res.stdout)
        assert parsed_inspect["ok"] is True
        assert parsed_inspect["valid"] is False


def test_name_and_category_alias_compatibility() -> None:
    """v1.9.3 regression: callers passing `name` / `categoryName` (instead of `spuName` / `categoryPath`)
    MUST still classify pants, numeric jeans, socks, swimwear, etc. accurately and NEVER default to tops."""
    jeans_spec = engine.build_size_chart_spec({
        "spuId": "990001",
        "name": "潮男士修身小脚牛仔裤黑色 纯色青少年裤子/条",
        "categoryName": "",
        "skus": [{"spec": "腰围30"}, {"spec": "腰围31"}, {"spec": "腰围32"}],
    })
    assert jeans_spec["archetype"] == "pants_numeric", f"expected pants_numeric, got {jeans_spec['archetype']}"
    assert "裤长" in " ".join(jeans_spec["headers"]) and "腰围" in " ".join(jeans_spec["headers"])

    shorts_spec = engine.build_size_chart_spec({
        "spuId": "990002",
        "name": "清凉运动短裤女夏天宽松外穿高腰阔腿跑步短裤",
        "categoryName": "",
        "skus": [{"spec": "S码/件（100斤以下）"}, {"spec": "M码/件（100-115斤）"}],
    })
    assert shorts_spec["archetype"] == "women_pants", f"expected women_pants, got {shorts_spec['archetype']}"

    socks_spec = engine.build_size_chart_spec({
        "spuId": "990003",
        "name": "天鹅绒黑色小腿包芯丝透气薄款丝袜/双",
        "categoryName": "",
        "skus": [{"spec": "均码"}],
    })
    assert socks_spec["archetype"] == "pantyhose", f"expected pantyhose, got {socks_spec['archetype']}"


def main() -> int:
    test_decoy_and_valid_ocr_recognition()
    test_evaluate_spu_size_chart_need()
    test_odin_guard_and_all_archetypes()
    test_cli_render_qnh_and_meituan()
    test_name_and_category_alias_compatibility()
    print(json.dumps({"passed": True, "suite": "local_size_chart_engine"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
