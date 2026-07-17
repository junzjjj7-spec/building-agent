"""
tools/render_final_question_view_v1.py
==========================================
把 `question_bank_v1.json`（内容+选项）和 `paper_instance_v1.json`
（这次试卷实例里该题的分值）按 question_id 拼成一份"企业最终看到的单题
视图"——验证 Line A（题库+组卷）这条链路真的能拼出完整、可用的单题
JSON，不是只有分散在两个文件里的碎片。

只做拼接，不做任何内容生成或分值计算——两边数据都是已经落盘的真实产物，
这里只读不改。

用法：`python tools/render_final_question_view_v1.py [question_id]`
不给参数时默认渲染 ORG-01-L1-001（唯一一道内容+分值都是真实产出、且已由
用户手写示例校对过风格的题目）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"

DEFAULT_QUESTION_ID = "ORG-01-L1-001"


def render(question_id: str) -> dict:
    bank = json.loads((OUTPUT_ALL / "question_bank_v1.json").read_text(encoding="utf-8"))
    instance = json.loads((OUTPUT_ALL / "paper_instance_v1.json").read_text(encoding="utf-8"))

    question = next((q for q in bank["questions"] if q["question_id"] == question_id), None)
    if question is None:
        raise ValueError(f"question_id not found in question_bank_v1.json: {question_id}")

    item = next((i for i in instance["question_items"] if i["question_id"] == question_id), None)
    if item is None:
        raise ValueError(
            f"question_id not in this paper_instance's question_items (可能被质量闸门挡在正式试卷外): {question_id}"
        )

    scale = bank["dictionaries"]["assessment_scales"][question["assessment_scale_id"]]
    option_desc = question["option_descriptions"] or {}

    options = []
    for opt in scale:
        code = opt["code"]
        desc = option_desc.get(code)
        options.append({
            "code": code,
            "label": opt["label"],
            "score_ratio": opt["score_ratio"],
            "description": desc["description"] if desc else None,
            "judgement_points": desc["judgement_points"] if desc else None,
        })

    return {
        "question_id": question_id,
        "framework": question["framework"],
        "content": question["content"],
        "options": options,
        "max_score_this_instance": item["max_score"],
        "quality_status": question["quality_status"],
        "formal_use_eligibility": question["formal_inclusion"]["formal_use_eligibility"],
        "instance_id": instance["instance_id"],
    }


def main() -> None:
    question_id = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_QUESTION_ID
    view = render(question_id)
    print(json.dumps(view, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
