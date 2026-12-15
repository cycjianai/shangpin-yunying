#!/usr/bin/env python3
"""Regression tests for scripts/local_qua_image_engine.py (zero-cost local qualification images)."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from PIL import Image

import local_qua_image_engine as eng


def assert_valid_1080_jpeg(path: Path) -> None:
    assert path.exists(), f"missing rendered image: {path}"
    assert path.stat().st_size > 15_000, f"rendered image suspiciously small: {path.stat().st_size}"
    with Image.open(path) as im:
        assert im.size == (1080, 1080), f"unexpected size: {im.size}"
        assert im.mode == "RGB", f"unexpected mode: {im.mode}"
        extrema = im.getextrema()
        # Ensure image is not blank/solid-color
        assert any(hi - lo > 40 for lo, hi in extrema), f"blank image extrema: {extrema}"


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="test-local-qua-engine-") as tmp:
        out_dir = Path(tmp)
        sample = {
            "spu_id": "10000001",
            "name": "示例品牌 纯棉日用商品 500ml/瓶",
            "category_id": "200001332",
            "spec": "500ml/瓶",
            "main_pic": "",
            "issues_text": "",
        }
        r_food = eng.render_food_nutrition({**sample, "name": "示例零食 薯片 100g/袋"}, out_dir / "type5_food.jpg")
        r_pkg = eng.render_package_label({**sample, "name": "示例小家电 插线板 1.8m"}, out_dir / "type3_pkg.jpg")
        r_3c = eng.render_3c_certificate(
            {
                **sample,
                "name": "示例排插 转换器 1.8m",
                "cert_no": "2020010201307500",
                "manufacturer": "示例电气制造有限公司",
                "model": "STD-001",
            },
            out_dir / "type4_3c.jpg",
        )
        r_back_cos = eng.render_back_label(
            {**sample, "name": "示例洗发水 500ml/瓶", "back_mode": "cosmetic"},
            out_dir / "type8_cos.jpg",
        )
        r_back_child = eng.render_back_label(
            {**sample, "name": "示例儿童面霜 50g/罐", "back_mode": "child_cosmetic"},
            out_dir / "type8_child.jpg",
        )
        r_textile = eng.render_textile_label({**sample, "name": "示例纯棉毛巾 1条"}, out_dir / "type6_textile.jpg")
        r_dim = eng.render_dimension_chart({**sample, "name": "示例收纳盒 20cm"}, out_dir / "type13_dim.jpg")
        r_med = eng.render_medical_device(
            {
                **sample,
                "name": "示例天然胶乳橡胶避孕套 12只/盒",
                "reg_no": "鲁械注准20162180063",
                "lic_no": "鲁药监械生产许20100021号",
                "registrant": "示例医疗器械有限公司",
                "prod_name": "天然胶乳橡胶避孕套",
            },
            out_dir / "type10_med.jpg",
        )
        r_supp = eng.render_service_card(sample, 1, out_dir / "main_supp_1.jpg")
        r_ad = eng.render_food_nutrition({**sample, "name": "娃哈哈 AD钙奶饮料 220g/瓶"}, out_dir / "type5_ad.jpg")
        r_liq = eng.render_food_nutrition({**sample, "name": "百年糊涂 33度浓香型白酒 125ml/瓶"}, out_dir / "type5_liq33.jpg")

        results = [r_food, r_pkg, r_3c, r_back_cos, r_back_child, r_textile, r_dim, r_med, r_supp, r_ad, r_liq]
        for r in results:
            assert isinstance(r, dict) and r.get("path"), f"bad render result: {r}"
            assert_valid_1080_jpeg(Path(r["path"]))

        # v1.9.1: dedicated non-duplicate 1080x1350 detail infographic card
        r_det = eng.render_detail_info_card({**sample, "name": "示例无线除螨仪"}, out_dir / "detail_card.jpg")
        with Image.open(Path(r_det["path"])) as im_det:
            assert im_det.size == (1080, 1350), f"unexpected detail size: {im_det.size}"

        # v1.9.1: competitor screenshot bar bottom crop onto clean 1000x1000 white canvas
        raw_src = out_dir / "raw_crop_src.jpg"
        Image.new("RGB", (800, 800), (200, 120, 40)).save(raw_src, format="JPEG")
        r_crop = eng.crop_competitor_screenshot_bar(raw_src, out_dir / "cropped_clean.jpg")
        with Image.open(Path(r_crop["path"])) as im_crop:
            assert im_crop.size == (1000, 1000), f"unexpected crop size: {im_crop.size}"

        # v1.9.2: industrial production license (imgType=36) for food-contact plastic containers
        r_lic36 = eng.render_industrial_license({**sample, "lic_no": "浙XK16-204-03688"}, out_dir / "type36_lic.jpg")
        assert r_lic36.get("imgType") == 36
        assert_valid_1080_jpeg(Path(r_lic36["path"]))

        print(json.dumps({"passed": True, "suite": "local_qua_image_engine", "rendered": len(results) + 3, "external_api_cost": 0}))


if __name__ == "__main__":
    main()
