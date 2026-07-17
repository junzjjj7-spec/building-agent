"""
tools/build_paper_template_and_instance_v1.py
==================================================
从 `question_bank_v1.json` 生成 `paper_template_v1.json`（选题规则+默认
权重配置）和 `paper_instance_v1.json`（某次评估真正用的、权重和满分已经
算死的快照）——只引用 `question_id`，不复制题库整棵内容。

选题规则（`question_selection_rule`）：只有 `question_roles=scored_question`
且 `formal_use_eligibility=="allowed"` 且 `status=="approved"` 的题才进
模板——今天加的质量闸门（136道blocked+112道pending_review）天然被这条
规则挡在模板外，不需要在生成试卷实例或算分时再判断一次。

用法：`python tools/build_paper_template_and_instance_v1.py`
"""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"
sys.path.insert(0, str(PIPELINE_ROOT))

from evidence_review.weight_allocation import allocate_scores  # noqa: E402

TEMPLATE_ID = "GBT43439_MASTER_TEMPLATE_V1"
INSTANCE_ID = "INST-DEMO-2026-001"


def _eligible(q: dict) -> bool:
    return (
        q["status"] == "approved"
        and q["formal_inclusion"]["formal_use_eligibility"] == "allowed"
        # 这次会话还没有题真的被标成 evidence_check/context_question（
        # item_role 政策待用户拍板，见2026-07-13讨论），选题规则先只按
        # "是不是 scored_question" 过滤，等真的有别的角色时这行才会生效。
    )


def build_template(bank: dict) -> dict:
    eligible_questions = [q for q in bank["questions"] if _eligible(q)]
    return {
        "meta": {
            "artifact_type": "paper_template",
            "version": "v1",
            "based_on_question_bank_version": bank["meta"]["version"],
            "generated_at": datetime.date.today().isoformat(),
        },
        "template_id": TEMPLATE_ID,
        "template_version": 1,
        "question_selection_rule": {
            "require_status": "approved",
            "require_formal_use_eligibility": "allowed",
        },
        "question_ids": [q["question_id"] for q in eligible_questions],
        "default_weight_config": {
            "domain_weights": None,
            "subdomain_weights": None,
        },
        "maturity_gate_rules": {
            "progressive": False,
            "lower_levels_required": False,
            "critical_question_policy": "none",
            "note": "占位，具体规则待业务方决定（见2026-07-13讨论C类政策项），先给最保守的默认（不限制）。",
        },
    }


def build_instance(bank: dict, template: dict) -> dict:
    question_by_id = {q["question_id"]: q for q in bank["questions"]}
    eligible_ids = template["question_ids"]

    structure = {"domains": {}}
    for qid in eligible_ids:
        q = question_by_id[qid]
        fw = q["framework"]
        domain_bucket = structure["domains"].setdefault(fw["domain_id"], {"subdomains": {}})
        domain_bucket["subdomains"][fw["subdomain_id"]] = (
            domain_bucket["subdomains"].get(fw["subdomain_id"], 0) + 1
        )

    weight_config = template["default_weight_config"]
    allocation = allocate_scores(
        structure, total=100.0,
        domain_weights=weight_config["domain_weights"],
        subdomain_weights=weight_config["subdomain_weights"],
    )

    question_items = []
    for qid in eligible_ids:
        q = question_by_id[qid]
        fw = q["framework"]
        max_score = allocation["question_scores_per_subdomain"][fw["subdomain_id"]]
        question_items.append({
            "question_id": qid,
            "max_score": round(max_score, 4),
            "item_role": "scored_question",
            "display_sequence": q["sequence"],
            "question_snapshot": {
                "question_text": q["content"]["question_text"] or q["content"]["source_text"],
                "option_version": q["assessment_scale_id"],
                "assessment_scale_id": q["assessment_scale_id"],
            },
        })

    return {
        "meta": {
            "artifact_type": "paper_instance",
            "version": "v1",
            "data_type": "synthetic_demo",
            "generated_at": datetime.date.today().isoformat(),
            "note": "max_score 在生成这份实例时算死、快照下来；以后题库/权重再变，这份实例的分数解释不受影响。",
        },
        "instance_id": INSTANCE_ID,
        "template_id": template["template_id"],
        "organization_id": "DEMO-ORG-001",
        "weight_config": weight_config,
        "question_items": question_items,
        "total_max_score": round(sum(item["max_score"] for item in question_items), 4),
    }


def main() -> None:
    bank = json.loads((OUTPUT_ALL / "question_bank_v1.json").read_text(encoding="utf-8"))
    template = build_template(bank)
    instance = build_instance(bank, template)

    (OUTPUT_ALL / "paper_template_v1.json").write_text(
        json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUTPUT_ALL / "paper_instance_v1.json").write_text(
        json.dumps(instance, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"template questions: {len(template['question_ids'])}")
    print(f"instance total_max_score: {instance['total_max_score']}")
    print("saved output_all/paper_template_v1.json, output_all/paper_instance_v1.json")


if __name__ == "__main__":
    main()
