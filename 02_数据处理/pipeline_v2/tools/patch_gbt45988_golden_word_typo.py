from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


# 根因（本轮诊断，2026-07-04）：GBT45988"4 总体框架"小节 golden 正文里，
# "改进（Action）"一句写的是"采取必要的纠正措施...持续有效支撑业务创新转型"，
# 但原始 PDF（origin.pdf 第10页，"4 总体框架"小节末段）实际写的是
# "采集必要的纠正措施...持续有效支持业务创新转型"——"采取"应为"采集"，
# "支撑"应为"支持"。已用 PDF 页面渲染图核对（不是猜测），pipeline 的
# original_text 与 PDF 原文逐字一致。golden 疑似转写时把两处顺口的近义词
# 替换成了更常见的搭配，但不是原文实际用词。
#
# 补法：只替换这一条 requirement 的 original_text/normalized_text 为
# pipeline 当前文本（已核对与 PDF 一致），记录 issue_type/verification_note，
# 不碰其余字段、不碰 pipeline 代码。

ISSUE_TYPE = "golden_transcription_typo"

FIX_TEXT = (
    "企业应按照“PDCA”过程方法，建立涵盖策划（Plan）、支持、实施与运行（Do）、"
    "评测（Check）、改进（Action）等的数字化能力体系建设过程管理和实现机制，"
    "并按照数字化能力成熟度模型（DLCMM，见附录A），体系性、系统性和创新性推进"
    "数字化能力体系的建设、运行与优化提升，如图1所示。"
    "策划（Plan）：企业应综合研判可持续竞争合作优势、业务场景、价值模式等发展战略"
    "相关关键需求，围绕价值体系的优化、创新和重构，以业务场景为牵引，识别拟打造的"
    "数字化能力（体系），并从能力模型可处理的数据、能力模型内嵌的规则方法、能力模型"
    "可实现的功能、能力模型的学习优化等方面进一步明确相关数字化能力（体系）建设的"
    "具体需求。在此基础上，根据业务场景和相关数字化能力（体系）建设的需求，策划"
    "形成涵盖数据、技术、流程、组织等四要素的数字化能力（体系）建设系统性解决方案。"
    "支持、实施与运行（Do）：企业应围绕数字化能力（体系）建设，系统开展资金投入、"
    "人才保障、设备设施、数据资源、信息安全、人工智能等支持条件建设，统筹实施涵盖"
    "数据、技术、流程、组织四要素的系统性解决方案，打造形成赋能业务创新转型的"
    "数字化能力（体系）。"
    "评测（Check）：企业应建立适宜的评估、诊断和对标体系，对数字化能力（体系）建设、"
    "运行和优化的全过程以及取得的成果成效进行动态跟踪、分析、评价和诊断，识别持续"
    "改进的需求和机会。"
    "改进（Action）：企业应建立实施数字化能力（体系）的持续改进机制，针对评测过程中"
    "发现的不足和改进机会，采集必要的纠正措施、预防措施，不断优化提升数字化能力"
    "（体系），持续有效支持业务创新转型和发展战略实现。"
)

VERIFICATION_NOTE = (
    "golden 转写错误：\"采取\"应为\"采集\"，\"支撑\"应为\"支持\"（PDF 原文第10页"
    "\"4 总体框架\"小节末段\"改进（Action）\"一句，已用页面渲染图核对）。"
)

GOLDEN_ERROR_FIXES: dict[tuple[str, str], dict[str, str]] = {
    ("4 总体框架", "4"): {
        "text": FIX_TEXT,
        "issue_type": ISSUE_TYPE,
        "note": VERIFICATION_NOTE,
    },
}

# 第二类修复：golden 里的字级错字，原文只需就地替换一个子串，不必重写整段
# original_text（保留 golden 自身的编号/格式风格）。
# 根因：GBT45988 "5.2.3.3 业务场景对应的相关数字化转型深度识别" 条款 c) 项，
# golden 写的是"软件件"（无意义的重复字，明显是"软硬件"漏掉"硬"字导致的
# 转写错误），原文（第11页，及本文件多处出现的同一词"软硬件"）确认应为
# "软硬件"。已核对原始 content_list_v2.json 段落原文（不是猜测）。
SUBSTRING_FIXES: dict[tuple[str, str], dict[str, str]] = {
    ("5.2.3.3 业务场景对应的相关数字化转型深度识别", "5.2.3.3"): {
        "find": "软件件",
        "replace": "软硬件",
        "issue_type": ISSUE_TYPE,
        "note": (
            "golden 转写错误：\"软件件\"（无意义重复字）应为\"软硬件\""
            "（原文第11页\"信息系统集成\"条款，及本文件多处出现的同一词均为\"软硬件\"）。"
        ),
    },
}


def _domains(model: dict[str, Any]) -> list[dict[str, Any]]:
    for section in model.get("sections", []):
        data = section.get("raw_data") or section.get("data")
        if isinstance(data, dict) and isinstance(data.get("domains"), list):
            return data["domains"]
    return []


def _apply_substring_fix(requirement: dict[str, Any], fix: dict[str, str]) -> None:
    find, replace = fix["find"], fix["replace"]
    for text_field in ("original_text", "normalized_text"):
        if text_field in requirement and find in str(requirement[text_field]):
            requirement[text_field] = requirement[text_field].replace(find, replace)
    sub_items = requirement.get("sub_items")
    if isinstance(sub_items, list):
        requirement["sub_items"] = [
            item.replace(find, replace) if isinstance(item, str) and find in item else item
            for item in sub_items
        ]
    requirement["issue_type"] = fix["issue_type"]
    requirement["text_quality"] = "pdf_source_paragraph_verified"
    requirement["verification_note"] = fix["note"]


def apply_fixes(golden_path: Path) -> dict[str, Any]:
    model = json.loads(golden_path.read_text(encoding="utf-8-sig"))
    updated: list[str] = []
    seen: set[tuple[str, str]] = set()
    seen_substring: set[tuple[str, str]] = set()

    for domain in _domains(model):
        for subdomain in domain.get("subdomains", []):
            subdomain_name = subdomain.get("name")
            for requirement in subdomain.get("requirements", []):
                clause = requirement.get("clause")
                if clause is None:
                    continue
                key = (subdomain_name, str(clause))
                fix = GOLDEN_ERROR_FIXES.get(key)
                if fix is not None:
                    requirement["original_text"] = fix["text"]
                    if "normalized_text" in requirement:
                        requirement["normalized_text"] = fix["text"]
                    requirement["issue_type"] = fix["issue_type"]
                    requirement["text_quality"] = "pdf_visual_verified"
                    requirement["verification_note"] = fix["note"]
                    updated.append(requirement.get("requirement_id", str(key)))
                    seen.add(key)

                substring_fix = SUBSTRING_FIXES.get(key)
                if substring_fix is not None:
                    _apply_substring_fix(requirement, substring_fix)
                    updated.append(requirement.get("requirement_id", str(key)))
                    seen_substring.add(key)

    missing = sorted(str(key) for key in set(GOLDEN_ERROR_FIXES) - seen)
    missing += sorted(str(key) for key in set(SUBSTRING_FIXES) - seen_substring)
    if missing:
        return {"updated": len(updated), "missing": missing}

    golden_path.write_text(json.dumps(model, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"updated": len(updated), "missing": []}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("golden_path")
    args = parser.parse_args()
    report = apply_fixes(Path(args.golden_path))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not report["missing"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
