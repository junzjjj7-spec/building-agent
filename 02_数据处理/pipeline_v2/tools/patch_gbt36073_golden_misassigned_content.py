from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


# 根因（本轮诊断，2026-07-04，见 memory/项目讨论记录）：
# GBT36073 剩余 13 条 requirement_text 差异逐条核对 raw content_list_v2.json
# 原文段落（不是猜测），发现其中 8 条是 golden 自身的转写错误，pipeline 的
# original_text 与原始 PDF 段落逐字一致，golden 反而错了。三种子问题：
#
# 1. golden_duplicated_sibling_subdomain（2条）：
#    "数据质量需求" key=4/5 的文本与"数据质量检查" key=4/5 完全相同——golden
#    构建时把相邻子域"数据质量检查"的文本误复制进了"数据质量需求"的槽位。
#    原文第34页明确两个子域各自有独立正文，pipeline 分别抽取正确。
#
# 2. golden_misassigned_level（2条）：
#    "数据退役"/"元数据管理" key=4 的文本，在原始 PDF 里实际标题是
#    "第 级 稳健级"（即第3级），不是"第 级 量化管理级"（第4级）——golden
#    把第3级的内容错标成了第4级。（这两个子域的第3级已在更早一轮
#    patch_gbt36073_golden_cross_page_continuation.py 里正确修复，
#    本次是修第4级槽位里残留的重复/错位内容。）
#
# 3. golden_transcription_typo（4条）：单字/单词级转写错误，逐条核对原文页确认：
#    - 数据模型 key=4：golden 丢一个字，"开数据模型质量"应为"开展数据模型质量"（原文第19页）
#    - 资产运营 key=4：golden"可靠"应为"可管"（原文第27页）
#    - 数据战略评估 key=1：golden"成效"应为"成果"（原文第13页）
#    - 价值评估 key=4：golden"跟踪评估"应为"跟踪评价"（原文第25页）
#
# 补法：只替换这 8 条的 original_text/normalized_text 为 pipeline 当前的
# original_text（已核对与原文段落一致，不是重新编写内容），记录
# issue_type/verification_note 供追溯，不触碰其余字段、不碰 pipeline 代码。

_MISASSIGNED_LEVEL = "golden_misassigned_level"
_DUPLICATED_SIBLING = "golden_duplicated_sibling_subdomain"
_TRANSCRIPTION_TYPO = "golden_transcription_typo"

GOLDEN_ERROR_FIXES: dict[tuple[str, str, int], dict[str, str]] = {
    ("数据质量", "数据质量需求", 4): {
        "text": (
            "设定量化指标 监控并持续优化数据质量需求管理过程\n"
            "采用人工智能技术自动开展数据所处信息环境的分析 实现数据质量需求矩阵的自动识别 分析\n"
            "采用人工智能技术 提升数据生存周期各阶段的数据质量需求管理水平 实现数据质量需求闭环管理\n"
            "参与数据质量需求相关国家标准制定 主导行业标准制定"
        ),
        "issue_type": _DUPLICATED_SIBLING,
        "note": (
            "golden 原文与相邻子域\"数据质量检查\"key=4 完全相同（复制粘贴误差）；"
            "原文第34页\"数据质量需求\"章节有独立正文，与\"数据质量检查\"（第34-35页）不同，"
            "pipeline 已按各自标题分别正确抽取。"
        ),
    },
    ("数据质量", "数据质量需求", 5): {
        "text": (
            "参与数据质量需求相关国际标准 主导国家标准的制定\n"
            "在国际和国家层面分享最佳实践 成为行业标杆"
        ),
        "issue_type": _DUPLICATED_SIBLING,
        "note": "golden 原文与相邻子域\"数据质量检查\"key=5 完全相同（复制粘贴误差），原因同上。",
    },
    ("数据生存周期", "数据退役", 4): {
        "text": (
            "设定量化指标 衡量数据退役管理运行有效性和经济性并持续改进\n"
            "设定量化指标 从数据使用频度和数据存储成本等方面衡量数据价值 优化数据退役策略\n"
            "采用人工智能技术自动识别低价值数据 动态生成数据退役需求建议\n"
            "参与数据退役相关国家标准 主导行业标准的制定"
        ),
        "issue_type": _MISASSIGNED_LEVEL,
        "note": (
            "golden 原有 key=4 文本实际出自原文\"第 级 稳健级\"（第3级）标题之下（第46-47页），"
            "真正\"第 级 量化管理级\"（第4级）标题下的内容如本条所示，与 pipeline 一致。"
            "第3级槽位已在 patch_gbt36073_golden_cross_page_continuation.py 中正确写入完整内容。"
        ),
    },
    ("数据架构", "元数据管理", 4): {
        "text": (
            "设定量化指标 定期开展元数据管理工作评价 形成元数据管理工作报告\n"
            "采用人工智能技术 支撑业务元数据补充 符合性异常检测和数据血缘关系追踪等场景 持续提升元数据管理效率\n"
            "参与元数据相关国家标准 主导行业标准的制定"
        ),
        "issue_type": _MISASSIGNED_LEVEL,
        "note": (
            "golden 原有 key=4 文本实际出自原文\"第 级 稳健级\"（第3级）标题之下（第22-23页），"
            "真正\"第 级 量化管理级\"（第4级）标题下的内容如本条所示，与 pipeline 一致。"
            "第3级槽位已在 patch_gbt36073_golden_cross_page_continuation.py 中正确写入完整内容。"
        ),
    },
    ("数据架构", "数据模型", 4): {
        "text": (
            "设定量化指标 定期开展数据模型质量和应用效果评价 形成数据模型评价报告\n"
            "采用人工智能技术开展数据模型的符合性检查 提升模型检查效率\n"
            "及时跟踪和预测组织未来和外部监管的需求变化 持续优化组织级数据模型\n"
            "参与数据模型相关国家标准 主导行业标准的制定"
        ),
        "issue_type": _TRANSCRIPTION_TYPO,
        "note": "golden 漏字：\"开数据模型质量\"应为\"开展数据模型质量\"（原文第19页）。",
    },
    ("数据资产", "资产运营", 4): {
        "text": (
            "设定量化指标 定期开展数据资产运营评价和效益评价 形成数据资产评价报告\n"
            "可信流通系统采用人工智能 隐私计算和区块链等先进技术 实现数据流通的可管 可测量和可追溯\n"
            "参与数据资产运营相关国家标准 主导行业标准的制定"
        ),
        "issue_type": _TRANSCRIPTION_TYPO,
        "note": "golden 转写错误：\"可靠\"应为\"可管\"（原文第27页）。",
    },
    ("数据战略", "数据战略评估", 1): {
        "text": "通过成本收益分析方法 对数据管理项目进行成果效益评估",
        "issue_type": _TRANSCRIPTION_TYPO,
        "note": "golden 转写错误：\"成效\"应为\"成果\"（原文第13页）。",
    },
    ("数据资产", "价值评估", 4): {
        "text": (
            "引入外部机构开展数据资产价值评估 提升数据资产价值评估的合理性 规范性和合规性\n"
            "设定量化指标 跟踪评价数据资产价值评估过程并持续改进\n"
            "设定成本核算量化指标 对数据资产成本台账量化评价 使成本信息可追溯和可管理\n"
            "采用人工智能技术持续提升成本核算的准确性和价值评估的效率\n"
            "参与数据资产价值评估相关国家标准 主导行业标准的制定"
        ),
        "issue_type": _TRANSCRIPTION_TYPO,
        "note": "golden 转写错误：\"跟踪评估\"应为\"跟踪评价\"（原文第25页）。",
    },
}


def _domains(model: dict[str, Any]) -> list[dict[str, Any]]:
    for section in model.get("sections", []):
        data = section.get("raw_data") or section.get("data")
        if isinstance(data, dict) and isinstance(data.get("domains"), list):
            return data["domains"]
    return []


def apply_fixes(golden_path: Path) -> dict[str, Any]:
    model = json.loads(golden_path.read_text(encoding="utf-8-sig"))
    updated: list[str] = []
    seen: set[tuple[str, str, int]] = set()

    for domain in _domains(model):
        domain_name = domain.get("name")
        for subdomain in domain.get("subdomains", []):
            subdomain_name = subdomain.get("name")
            for requirement in subdomain.get("requirements", []):
                level = requirement.get("level")
                if level is None:
                    continue
                key = (domain_name, subdomain_name, int(level))
                fix = GOLDEN_ERROR_FIXES.get(key)
                if fix is None:
                    continue
                requirement["original_text"] = fix["text"]
                if "normalized_text" in requirement:
                    requirement["normalized_text"] = fix["text"]
                requirement["issue_type"] = fix["issue_type"]
                requirement["text_quality"] = "pdf_source_paragraph_verified"
                requirement["verification_note"] = fix["note"]
                updated.append(requirement.get("requirement_id", str(key)))
                seen.add(key)

    missing = sorted(str(key) for key in set(GOLDEN_ERROR_FIXES) - seen)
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
