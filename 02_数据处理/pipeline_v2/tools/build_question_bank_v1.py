"""
tools/build_question_bank_v1.py
===================================
按 2026-07-13 最终确定的架构（扁平题库为唯一存储真源；单题内部结构化；
树形结构只是可切换的展示视图；全局量表管 code/score_ratio，题目只管
description/judgement_points）把 `paper_v0.json` 重构成
`question_bank_v1.json`。

跟 paper_v0.json 的字段级对应关系：
    stem                          -> content.source_text（改名，含义不变）
    origin                        -> origin.origin_type（改名）
    supplementary_mapping.source_document -> origin.source_document_id
                                      （439 主框架题固定填 GBT43439_2023）
    domain_id/subdomain_id/level  -> framework{...}，新增 assignment_type
                                      （primary->native, supplementary->mapped）
    quality_status/quality_issues -> 原样保留在题目对象上（不下沉，这是
                                      题目本身的属性，不是"是否正式收录"）
    inclusion_status/formal_use_eligibility -> formal_inclusion{...}（改名+
                                      合并成一个子对象，语义不变）
    option_descriptions           -> 结构不变，仍然可能是 null（未生成）；
                                      3 道演示题从 question_content_sample_v1.json
                                      真实生成结果里填入，其余 531 题保持
                                      null，不编造

新增、paper_v0.json 里没有的字段（这次会话新确定的）：
    content.parsed_requirement_text / content.question_text
        —— 除 3 道演示题外全部 null，没有批量跑 LLM 生成
    applicability_policy —— 结构占位，值先给保守默认（不允许"不适用"），
        真正的规则由业务方定，这次不替用户拍板
    evidence_profile —— 结构占位，值为 null（沿用现有 evidence_hint，
        还没做成结构化维度）

用法：`python tools/build_question_bank_v1.py`
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"
MASTER_DOC = "GBT43439_2023"

_MATURITY_LEVEL_NAMES = {1: "一级", 2: "二级", 3: "三级", 4: "四级", 5: "五级"}

_QUESTION_ROLES = {
    "scored_question": "计分题——独立占用能力子域权重份额",
    "evidence_check": "证据检查点——挂在某条主要求下，不独立占用权重份额（这次没有题实际标成这个，item_role 全部先给 scored_question，是否要拆需要用户按第57轮讨论的政策决定再改）",
    "context_question": "背景/适用性题——不计分，仅用于判断适用范围",
}

_QUALITY_STATUSES = {"ok": "无已知质量问题", "needs_review": "已知复合题/解析问题，需要人工复核"}
_FORMAL_USE_STATUSES = {
    "allowed": "已通过质量闸门，正式计分",
    "pending_review": "暂不计分，等人工确认后转 allowed",
    "blocked": "低置信度映射，硬阻断，不进入正式结果",
}


def _load_content_samples() -> dict[str, dict]:
    path = OUTPUT_ALL / "question_content_sample_v1.json"
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {
        qid: entry["generated"]
        for qid, entry in raw.items()
        if not entry.get("parse_failed") and entry.get("generated")
    }


def _build_framework_catalog(paper: dict) -> dict:
    domains: dict[str, str] = {}
    subdomains: dict[str, dict] = {}
    for q in paper["questions"]:
        domains[q["domain_id"]] = q["domain_name"]
        subdomains[q["subdomain_id"]] = {
            "subdomain_id": q["subdomain_id"],
            "subdomain_name": q["subdomain_name"],
            "domain_id": q["domain_id"],
        }
    return {
        "domains": [{"domain_id": k, "domain_name": v} for k, v in domains.items()],
        "subdomains": list(subdomains.values()),
        "maturity_levels": [
            {"level": lvl, "level_name": name} for lvl, name in _MATURITY_LEVEL_NAMES.items()
        ],
    }


def _build_question(q: dict, content_samples: dict[str, dict]) -> dict:
    is_supplementary = q["origin"] == "supplementary"
    source_document_id = (
        q["supplementary_mapping"]["source_document"] if is_supplementary else MASTER_DOC
    )

    sample = content_samples.get(q["question_id"])

    return {
        "question_id": q["question_id"],
        "question_version": 1,
        "status": "approved",
        "sequence": q["sequence"],
        "question_type": q["question_type"],

        "framework": {
            "domain_id": q["domain_id"],
            "domain_name": q["domain_name"],
            "subdomain_id": q["subdomain_id"],
            "subdomain_name": q["subdomain_name"],
            "maturity_level": q["maturity_level"],
            "maturity_level_name": _MATURITY_LEVEL_NAMES[q["maturity_level"]],
            "assignment_type": "mapped" if is_supplementary else "native",
        },

        "origin": {
            "origin_type": q["origin"],
            "source_document_id": source_document_id,
        },

        "content": {
            "source_text": q["source"]["source_text"],
            "parsed_requirement_text": sample["parsed_requirement_text"] if sample else None,
            "question_text": sample["question_text"] if sample else None,
        },

        "assessment_scale_id": q["assessment_scale_id"],
        "option_descriptions": sample["option_descriptions"] if sample else q["option_descriptions"],

        "source": {
            "standard_code": q["source"]["standard_code"],
            "chapter": q["source"]["chapter"],
            "requirement_code": q["source"]["requirement_code"],
            "source_ref": q["source"]["source_ref"],
        },

        "quality_status": q["quality_status"],
        "quality_issues": q["quality_issues"],

        "formal_inclusion": {
            "inclusion_status": q["inclusion_status"],
            "formal_use_eligibility": q["formal_use_eligibility"],
        },

        "applicability_policy": {
            "allow_not_applicable": False,
            "note": "占位，默认不允许标不适用；具体规则待业务方决定（见2026-07-13讨论C类政策项）。",
        },

        "evidence_profile": {
            "evidence_hint": q["evidence_hint"],
            "structured_dimensions": None,
            "note": "结构化证据维度未做，先保留旧的 evidence_hint 字符串提示。",
        },

        "supplementary_mapping": q["supplementary_mapping"],
        "unresolved": q["unresolved"],
        "unresolved_ref": q["unresolved_ref"],
        "tags": q["tags"],
    }


def build() -> dict:
    paper = json.loads((OUTPUT_ALL / "paper_v0.json").read_text(encoding="utf-8"))
    content_samples = _load_content_samples()

    questions_out = [_build_question(q, content_samples) for q in paper["questions"]]

    return {
        "meta": {
            "artifact_type": "question_bank",
            "version": "v1",
            "master_framework_document": MASTER_DOC,
            "generated_at": datetime.date.today().isoformat(),
            "source_paper": "output_all/paper_v0.json",
            "content_samples_applied": sorted(content_samples.keys()),
            "note": (
                "扁平数组是唯一存储真源，树形视图（按域/按等级）由展示层按需从这份"
                "数据生成，不在这里预先嵌套。code/score_ratio 由 assessment_scales "
                "统一管理，题目只能覆盖 description/judgement_points，不能覆盖分值"
                "口径。content.parsed_requirement_text/question_text 和 "
                f"option_descriptions 目前只有 {len(content_samples)} 道题是真实"
                "LLM生成的质量样例，其余题目保持 null，不是遗漏，是没有批量生成。"
            ),
        },
        "dictionaries": {
            "assessment_scales": {
                "SATISFACTION_SCALE_V1": [
                    {"code": "FULLY_MET", "label": "全部满足", "score_ratio": 1.0},
                    {"code": "MOSTLY_MET", "label": "大部分满足", "score_ratio": 0.8},
                    {"code": "PARTIALLY_MET", "label": "部分满足", "score_ratio": 0.5},
                    {"code": "NOT_MET", "label": "不满足", "score_ratio": 0.0},
                ]
            },
            "question_roles": _QUESTION_ROLES,
            "quality_statuses": _QUALITY_STATUSES,
            "formal_use_statuses": _FORMAL_USE_STATUSES,
        },
        "framework_catalog": _build_framework_catalog(paper),
        "questions": questions_out,
    }


def main() -> None:
    bank = build()
    out_path = OUTPUT_ALL / "question_bank_v1.json"
    out_path.write_text(json.dumps(bank, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {out_path}")
    print(f"questions: {len(bank['questions'])}")
    print(f"content samples applied: {bank['meta']['content_samples_applied']}")


if __name__ == "__main__":
    main()
