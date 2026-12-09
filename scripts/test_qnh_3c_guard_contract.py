"""Anti-regression tests for the 3C non-required credit-code / manufacturer-name guard across Python planner, contract validator, and skill docs."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
os.environ.setdefault("QNH_RUN_DIR", str(ROOT))

import build_channel_contract_v2_plans as planner
import validate_channel_contracts as validator


def make_attr(attr_id: str, name: str, is_required: int, value: str = "") -> dict:
    return {
        "attrId": attr_id,
        "attrName": name,
        "attrValueType": "3",
        "isRequired": is_required,
        "customValue": [{"attrValueId": None, "attrValue": value}] if value else [],
    }


def main() -> None:
    detail_3c = {
        "mtSpecialPictureList": [
            {"pictureType": 4, "pictureTitle": "3C证书", "pictureUrl": ["https://example.com/3c.jpg"], "deleted": False}
        ],
        "spuChannelInfoList": [
            {
                "channelId": 100,
                "categoryProperties": [
                    make_attr("1", "3C认证证书编号", 1, "2024230907005279"),
                    make_attr("2", "生产厂家名称", 2, ""),
                    make_attr("3", "生产者（制造商）的统一社会信用代码", 2, ""),
                    make_attr("4", "生产者（制造商）名称", 1, "示例电子有限公司"),
                    make_attr("5", "生产厂家地址", 2, "中国境内"),
                ],
            },
            {
                "channelId": 200,
                "categoryProperties": [
                    make_attr("11", "生产企业", 2, ""),
                ],
            },
        ],
    }

    # 1. Planner guard checks
    assert planner.has_3c_cert_qualification(detail_3c) is True
    assert planner.should_skip_for_3c_consistency_guard(make_attr("2", "生产厂家名称", 2), detail_3c) is True
    assert planner.should_skip_for_3c_consistency_guard(make_attr("3", "生产者（制造商）的统一社会信用代码", 2), detail_3c) is True
    assert planner.should_skip_for_3c_consistency_guard(make_attr("11", "生产企业", 2), detail_3c) is True
    assert planner.should_skip_for_3c_consistency_guard(make_attr("4", "生产者（制造商）名称", 1), detail_3c) is False
    assert planner.should_skip_for_3c_consistency_guard(make_attr("5", "生产厂家地址", 2), detail_3c) is False
    assert planner.should_skip_for_3c_consistency_guard(make_attr("6", "生产企业卫生许可证号", 2), detail_3c) is False

    # Unconditional non-required credit code block even on non-3C detail
    detail_non_3c = {
        "mtSpecialPictureList": [{"pictureType": 5, "pictureTitle": "配料图", "deleted": False}],
        "spuChannelInfoList": [{"channelId": 200, "categoryProperties": [make_attr("20", "生产厂家名称", 2)]}],
    }
    assert planner.has_3c_cert_qualification(detail_non_3c) is False
    assert planner.should_skip_for_3c_consistency_guard(make_attr("20", "生产厂家名称", 2), detail_non_3c) is False
    assert planner.should_skip_for_3c_consistency_guard(make_attr("21", "统一社会信用代码", 2), detail_non_3c) is True

    # 2. Validator recognizes intentionally blank 3C non-required fields as valid
    ok_mfr, reason_mfr = validator.contract_status(make_attr("2", "生产厂家名称", 2, ""), detail_3c)
    assert ok_mfr is True and reason_mfr == "intentionally_blank_3c_guard"
    ok_credit, reason_credit = validator.contract_status(make_attr("3", "生产者（制造商）的统一社会信用代码", 2, ""), detail_3c)
    assert ok_credit is True and reason_credit == "intentionally_blank_3c_guard"
    ok_req, reason_req = validator.contract_status(make_attr("4", "生产者（制造商）名称", 1, ""), detail_3c)
    assert ok_req is False and reason_req == "blank"
    ok_non3c_mfr, reason_non3c_mfr = validator.contract_status(make_attr("20", "生产厂家名称", 2, ""), detail_non_3c)
    assert ok_non3c_mfr is False and reason_non3c_mfr == "blank"

    # 3. Anti-regression documentation checks across L0 / L1 / L2 / L3 skill entrypoints
    required_doc_checks = [
        ("SKILL.md", ["3C", "统一社会信用代码", "生产厂家名称", "无效"]),
        ("GEMINI.md", ["3C", "统一社会信用代码", "生产厂家名称"]),
        ("references/platforms/qnh.md", ["铁律九", "3C", "统一社会信用代码", "无效更新"]),
        ("references/tasks/channel-attributes.md", ["3C", "统一社会信用代码", "生产厂家名称"]),
        ("references/channel-attribute-contract-v2.md", ["3C", "统一社会信用代码", "生产厂家名称", "无效更新"]),
        ("references/error-playbook.md", ["3C 一致性驳回", "信用代码不匹配"]),
    ]
    for rel_path, keywords in required_doc_checks:
        content = (ROOT / rel_path).read_text(encoding="utf-8")
        for kw in keywords:
            assert kw in content, f"Missing mandatory 3C red-line keyword {kw!r} in {rel_path}"

    print("test_qnh_3c_guard_contract.py: ALL PASSED")


if __name__ == "__main__":
    main()
