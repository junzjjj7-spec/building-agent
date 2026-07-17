"""
tools/build_review_records_v0.py
====================================
证据复核架构 v0——基于真实 LLM 分析结果（`llm_analysis_v0.json`）生成人工
复核记录，并用 `evidence_review/weight_allocation.py` 重算最终得分。

演示用的复核策略（`data_type: "synthetic_demo"`，不是真实评审员的真实
判断）：**全部采纳 LLM 建议**（`decision_type = "accept_llm_suggestion"`）。
这是刻意简化——真实场景里评审员会对"完全没证据"（NO_SUPPORT）和"证据
支持但要求更严格"（STRONG/PARTIAL_SUPPORT 但建议降级）这两类采取不同
策略（比如前者更适合"要求补充材料"而不是直接判不满足），这里为了先把
"复核 -> 重新算分"这条链路跑通，统一采纳处理，不代表这是推荐的真实复核
策略——具体复核策略应该是产品/业务决定，不是这次"跑通一版"要解决的问题。

用法：`python tools/build_review_records_v0.py`
"""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"
sys.path.insert(0, str(PIPELINE_ROOT))

from evidence_review.weight_allocation import score_ratio_for_option  # noqa: E402

REVIEWER = {"reviewer_id": "DEMO-REVIEWER-001", "reviewer_name": "评估专家（演示）"}


def build() -> tuple[dict, dict]:
    assessment = json.loads((OUTPUT_ALL / "assessment_v0.json").read_text(encoding="utf-8"))
    llm_analysis = json.loads((OUTPUT_ALL / "llm_analysis_v0.json").read_text(encoding="utf-8"))
    allocation = assessment["_weight_allocation"]

    review_items = llm_analysis["review_queue"]["review_items"]
    reviewed_at = datetime.datetime(2026, 7, 13, 14, 0, 0).astimezone().isoformat()

    review_records = []
    final_by_question: dict[str, dict] = {}
    for i, item in enumerate(review_items, start=1):
        initial_code = item["initial_answer"]["option_code"]
        suggested_code = item["llm_suggestion"]["option_code"]
        record = {
            "review_record_id": f"REVIEW-RECORD-{i:03d}",
            "review_item_id": item["review_item_id"],
            "question_id": item["question_id"],
            "initial_answer": {"option_code": initial_code},
            "llm_suggestion": {
                "option_code": suggested_code,
                "evidence_support_level": item["llm_suggestion"]["evidence_support_level"],
            },
            "review_decision": {
                "decision_type": "accept_llm_suggestion",
                "final_option_code": suggested_code,
                "review_comment": item["review_reason"],
            },
            "reviewer": REVIEWER,
            "reviewed_at": reviewed_at,
        }
        review_records.append(record)
        final_by_question[item["question_id"]] = {
            "final_option_code": suggested_code,
            "review_record_id": record["review_record_id"],
        }

    # 重算最终得分：有复核记录的题用复核后的选项，其余维持初次作答。
    answers_out = []
    domain_totals: dict[str, dict[str, float]] = {}
    for ans in assessment["initial_answers"]:
        qid = ans["question_id"]
        review = final_by_question.get(qid)
        final_code = review["final_option_code"] if review else ans["selected_option_code"]
        final_ratio = score_ratio_for_option(final_code)
        final_score = ans["max_score"] * final_ratio

        answers_out.append({
            "question_id": qid,
            "initial_option_code": ans["selected_option_code"],
            "final_option_code": final_code,
            "max_score": ans["max_score"],
            "initial_score_ratio": ans["score_ratio"],
            "final_score_ratio": final_ratio,
            "initial_score": ans["initial_score"],
            "final_score": round(final_score, 4),
            "score_adjustment": round(final_score - ans["initial_score"], 4),
            "review_status": "reviewed" if review else "not_reviewed",
            "review_record_id": review["review_record_id"] if review else None,
        })

    paper = json.loads((OUTPUT_ALL / "paper_v0.json").read_text(encoding="utf-8"))
    question_domain = {q["question_id"]: (q["domain_id"], q["domain_name"]) for q in paper["questions"]}
    for a in answers_out:
        domain_id, domain_name = question_domain[a["question_id"]]
        bucket = domain_totals.setdefault(domain_id, {"domain_name": domain_name, "initial": 0.0, "final": 0.0, "max": 0.0})
        bucket["initial"] += a["initial_score"]
        bucket["final"] += a["final_score"]
        bucket["max"] += a["max_score"]

    domain_results = [
        {
            "domain_id": domain_id,
            "domain_name": bucket["domain_name"],
            "max_score": round(bucket["max"], 2),
            "initial_score": round(bucket["initial"], 2),
            "final_score": round(bucket["final"], 2),
            "score_rate": round(bucket["final"] / bucket["max"] * 100, 1) if bucket["max"] else 0.0,
        }
        for domain_id, bucket in domain_totals.items()
    ]

    initial_total = round(sum(a["initial_score"] for a in answers_out), 2)
    final_total = round(sum(a["final_score"] for a in answers_out), 2)

    final_result = {
        "meta": {
            "artifact_type": "final_result",
            "version": "v0",
            "data_type": "synthetic_demo",
        },
        "assessment_id": assessment["assessment_id"],
        "result_version": 2,
        "result_status": "final_review_completed",
        "score_summary": {
            "initial_total_score": initial_total,
            "final_total_score": final_total,
            "score_adjustment": round(final_total - initial_total, 2),
        },
        "answers": answers_out,
        "domain_results": domain_results,
        "final_total_score": final_total,
        "maturity_result": _maturity_result(final_total),
    }

    review_records_out = {
        "meta": {
            "artifact_type": "review_records",
            "version": "v0",
            "data_type": "synthetic_demo",
            "note": "演示复核策略：全部采纳 LLM 建议，不代表推荐的真实复核策略。",
        },
        "assessment_id": assessment["assessment_id"],
        "records": review_records,
    }

    return review_records_out, final_result


def _maturity_result(score: float) -> dict:
    brackets = [
        (96, 100, 5, "五级"), (76, 96, 4, "四级"), (56, 76, 3, "三级"),
        (36, 56, 2, "二级"), (16, 36, 1, "一级"),
    ]
    for lo, hi, level, name in brackets:
        if lo <= score < hi or (level == 5 and score >= lo):
            return {"level": level, "name": name, "score_range": f"{lo} <= S < {hi}" if level != 5 else f"{lo} <= S <= 100"}
    return {"level": 0, "name": "未达标", "score_range": "S < 16"}


def main() -> None:
    review_records, final_result = build()
    (OUTPUT_ALL / "review_records_v0.json").write_text(
        json.dumps(review_records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUTPUT_ALL / "final_result_v0.json").write_text(
        json.dumps(final_result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"review records: {len(review_records['records'])}")
    print(f"initial_total={final_result['score_summary']['initial_total_score']} "
          f"final_total={final_result['score_summary']['final_total_score']} "
          f"adjustment={final_result['score_summary']['score_adjustment']}")
    print(f"maturity: {final_result['maturity_result']}")


if __name__ == "__main__":
    main()
