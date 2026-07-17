"""
tools/assemble_evidence_review_bundle_v0.py
===============================================
证据复核架构 v0 最后一步——把已经各自生成好的 paper/assessment/
evidence_package/llm_analysis/review_records/final_result 组装成用户提出
的顶层大 JSON（第 13 节结构），同时保留拆分文件版本（第 13 节末尾用户自己
建议的"实际系统更适合拆成多个文件/表"）。

依赖（按顺序先跑）：
1. tools/build_paper_v0.py              -> output_all/paper_v0.json
2. tools/build_sample_assessment_v0.py  -> output_all/assessment_v0.json,
                                            output_all/evidence_package_v0.json
3. tools/run_evidence_analysis_v0.py    -> output_all/llm_analysis_v0.json
   （真实调用一次 LLM，不是每次组装都重新调用——这一步比较"贵"，assemble
   脚本只读它的产出，不重新触发分析）
4. tools/build_review_records_v0.py     -> output_all/review_records_v0.json,
                                            output_all/final_result_v0.json

输出：
- output_all/evidence_review_bundle_v0.json（单文件版，第 13 节结构）
- 上面列的 6 个文件本身就是拆分文件版，不需要额外再生成一遍

用法：`python tools/assemble_evidence_review_bundle_v0.py`
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"

_EVIDENCE_SUPPORT_SCALE = [
    {"code": "STRONG_SUPPORT", "label": "强支持", "description": "证据与题目要求直接相关，内容完整、有效且可验证，能够充分支持当前判断。"},
    {"code": "PARTIAL_SUPPORT", "label": "部分支持", "description": "证据能够支持部分要求，但在覆盖范围、执行效果、持续性或完整性方面存在不足。"},
    {"code": "WEAK_SUPPORT", "label": "弱支持", "description": "证据与题目存在一定关联，但不足以直接证明相关要求已经落实。"},
    {"code": "NO_SUPPORT", "label": "不支持", "description": "未发现能够支持当前答案的有效证据。"},
    {"code": "CONTRADICTORY", "label": "存在冲突", "description": "证据内容与当前答案或其他证明材料存在明显冲突。"},
]

_DECISION_TYPES = [
    {"code": "keep_initial_answer", "label": "保留原答案"},
    {"code": "accept_llm_suggestion", "label": "采纳LLM建议"},
    {"code": "manual_adjustment", "label": "人工调整"},
    {"code": "request_more_evidence", "label": "要求补充材料"},
    {"code": "mark_not_applicable", "label": "标记为不适用"},
]


def _load(name: str) -> dict:
    return json.loads((OUTPUT_ALL / name).read_text(encoding="utf-8"))


def main() -> None:
    paper = _load("paper_v0.json")
    assessment = _load("assessment_v0.json")
    evidence_package = _load("evidence_package_v0.json")
    llm_analysis = _load("llm_analysis_v0.json")
    review_records = _load("review_records_v0.json")
    final_result = _load("final_result_v0.json")

    # 组装层面不重复存 assessment 内部的 _weight_allocation 中间产物
    # （调试用，不是对外结构的一部分），也不带 llm_analysis 的
    # _raw_llm_response（原始未解析响应，只在需要排查 LLM 输出问题时有用）。
    assessment_public = {k: v for k, v in assessment.items() if not k.startswith("_")}
    llm_analysis_public = {k: v for k, v in llm_analysis.items() if not k.startswith("_")}

    bundle = {
        "meta": {
            "artifact_type": "evidence_review_bundle",
            "version": "v0",
            "status": "candidate",
            "data_type": "synthetic_demo",
            "generated_at": datetime.date.today().isoformat(),
            "note": (
                "证据复核架构 v0（2026-07-13）：题目本身来自真实 GBT43439 主框架"
                "（paper 部分），assessment/evidence_package/llm_analysis/"
                "human_review/final_result 是合成演示数据（synthetic_demo），"
                "用于验证'集中上传证明材料 -> LLM 关联到具体题目 -> 生成待复核"
                "队列 -> 人工复核 -> 重新计算最终得分'这条链路本身能不能跑通。"
                "llm_analysis 部分是真实调用 LLM 产出的，不是手工编造的。"
            ),
        },
        "reference_data": {
            "evidence_support_scale": _EVIDENCE_SUPPORT_SCALE,
            "review_decision_types": _DECISION_TYPES,
        },
        "paper": paper,
        "assessment": assessment_public,
        "evidence_package": evidence_package,
        "llm_analysis": llm_analysis_public,
        "human_review": {
            "review_records": review_records["records"],
        },
        "final_result": final_result,
    }

    out_path = OUTPUT_ALL / "evidence_review_bundle_v0.json"
    out_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {out_path}")
    print("split files already on disk: paper_v0.json, assessment_v0.json, "
          "evidence_package_v0.json, llm_analysis_v0.json, review_records_v0.json, "
          "final_result_v0.json")


if __name__ == "__main__":
    main()
