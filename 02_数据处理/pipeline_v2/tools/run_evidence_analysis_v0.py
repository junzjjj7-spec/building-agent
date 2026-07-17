"""
tools/run_evidence_analysis_v0.py
=====================================
证据复核架构 v0——真实调用 LLM 完成"文件内容提取 → 证据片段识别 → 关联
能力域/子域/具体题目 → 判断证据支持程度 → 生成待复核题目清单"这一整段。

只对 `evidence_package_v0.json` 里样例文档主题相关的候选题目（组织建设
子域 ORG-01 全部题目）跑分析——不是对全部 311 题跑，一份文档不可能覆盖
所有能力子域，把不相关的题目也塞进 prompt 只会让模型更容易乱猜、不会
提高准确率，候选范围收窄是故意的，不是偷懒。

真实调一次 DeepSeek，不是手工伪造 LLM 输出——这是这次证据复核链路第一次
真正验证"LLM 关联证据到具体题目"这一步在真实（虽然是示例）文档上到底
输出什么样的结果，包括它会不会判断出"证据只能证明机制建立、证明不了
持续执行"这种需要真实推理能力的判断。

用法：`python tools/run_evidence_analysis_v0.py`
"""

from __future__ import annotations

import datetime
import json
import re
import sys
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PIPELINE_ROOT.parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"
sys.path.insert(0, str(PIPELINE_ROOT))
sys.path.insert(0, str(REPO_ROOT))

import config  # noqa: E402
from utils.llm_client import LLMClient  # noqa: E402

CANDIDATE_SUBDOMAIN_ID = "ORG-01"

_EVIDENCE_SUPPORT_LEVELS = {
    "STRONG_SUPPORT": "强支持",
    "PARTIAL_SUPPORT": "部分支持",
    "WEAK_SUPPORT": "弱支持",
    "NO_SUPPORT": "不支持",
    "CONTRADICTORY": "存在冲突",
}


def _candidate_questions(paper: dict) -> list[dict]:
    return [q for q in paper["questions"] if q["subdomain_id"] == CANDIDATE_SUBDOMAIN_ID]


def _build_prompt(document_text: str, candidates: list[dict], initial_answers: dict[str, dict]) -> tuple[str, str]:
    system = (
        "你是企业数字化转型成熟度评估的证据审核助手。用户会给你一份企业上传的"
        "证明材料全文，以及一批候选评估题目（每题包含题号、题干、当前企业自评"
        "的答案）。你的任务分两步：\n"
        "1. 从证明材料里抽取跟这些候选题目相关的证据片段——每个片段要保留"
        "能定位回原文的引用（这里用段落序号即可，材料没有页码）、引用原文、"
        "一句话摘要。\n"
        "2. 对每个证据片段，判断它跟哪些候选题目相关，给出证据支持程度"
        "（STRONG_SUPPORT/PARTIAL_SUPPORT/WEAK_SUPPORT/NO_SUPPORT/CONTRADICTORY，"
        "五档，跟答题选项是两套完全独立的标准，不要混用），并且结合企业当前"
        "自评答案，判断证据是否足以支持这个自评结果——如果证据只能证明"
        "\"机制/制度已经建立\"，不能证明\"已经持续有效执行\"，这通常不足以支持"
        "\"全部满足\"这种最高档的自评，应该给出更保守的建议档位，并且标记"
        "需要人工复核。\n"
        "如果某道候选题目在材料里完全找不到相关内容，不要为它编造证据。\n"
        "只返回 JSON，不要输出任何其他文字。"
    )
    candidates_payload = [
        {
            "question_id": q["question_id"],
            "stem": q["stem"],
            "current_answer": (initial_answers.get(q["question_id"]) or {}).get("selected_option_code"),
        }
        for q in candidates
    ]
    user = json.dumps(
        {
            "document_text": document_text,
            "candidate_questions": candidates_payload,
            "response_format": {
                "evidence_fragments": [
                    {
                        "fragment_id": "FRAG-001",
                        "paragraph": "段落序号（从1开始数）",
                        "quoted_text": "原文引用",
                        "summary": "一句话摘要",
                    }
                ],
                "evidence_question_mappings": [
                    {
                        "question_id": "对应 candidate_questions 里的 question_id",
                        "related_fragment_ids": ["FRAG-001"],
                        "mapping_reason": "为什么这些证据片段跟这道题相关",
                        "evidence_support_level": "STRONG_SUPPORT | PARTIAL_SUPPORT | WEAK_SUPPORT | NO_SUPPORT | CONTRADICTORY",
                        "suggested_option_code": "FULLY_MET | MOSTLY_MET | PARTIALLY_MET | NOT_MET（如果证据支持维持企业当前自评，就填跟 current_answer 一样的值）",
                        "reason": "给出这个建议档位的具体理由",
                        "requires_human_review": "true | false（建议档位跟 current_answer 不一致，或者证据不足/存在冲突时应为 true）",
                    }
                ],
            },
        },
        ensure_ascii=False,
    )
    return system, user


def _parse_response(raw: str) -> dict | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    if "evidence_fragments" not in data or "evidence_question_mappings" not in data:
        return None
    return data


def run() -> dict:
    paper = json.loads((OUTPUT_ALL / "paper_v0.json").read_text(encoding="utf-8"))
    evidence_package = json.loads((OUTPUT_ALL / "evidence_package_v0.json").read_text(encoding="utf-8"))
    assessment = json.loads((OUTPUT_ALL / "assessment_v0.json").read_text(encoding="utf-8"))

    initial_answers = {a["question_id"]: a for a in assessment["initial_answers"]}
    candidates = _candidate_questions(paper)
    document_text = evidence_package["files"][0]["full_text"]

    client = LLMClient(
        api_key=config.LLM_API_KEY, base_url=config.LLM_BASE_URL, model=config.LLM_MODEL,
    )
    system, user = _build_prompt(document_text, candidates, initial_answers)

    started_at = datetime.datetime.now().astimezone()
    raw = client.call(system, user, expect_json=True)
    completed_at = datetime.datetime.now().astimezone()

    parsed = _parse_response(raw)
    if parsed is None:
        raise RuntimeError(f"LLM 返回解析失败，原始内容：{raw[:500]!r}")

    file_id = evidence_package["files"][0]["file_id"]
    file_name = evidence_package["files"][0]["file_name"]

    fragments_out = []
    for frag in parsed["evidence_fragments"]:
        fragments_out.append({
            "fragment_id": frag.get("fragment_id"),
            "file_id": file_id,
            "file_name": file_name,
            "location": {"paragraph": frag.get("paragraph")},
            "quoted_text": frag.get("quoted_text"),
            "summary": frag.get("summary"),
            "extraction_confidence": None,
        })

    mappings_out = []
    review_items = []
    question_by_id = {q["question_id"]: q for q in candidates}
    for i, mapping in enumerate(parsed["evidence_question_mappings"], start=1):
        question_id = mapping.get("question_id")
        q = question_by_id.get(question_id)
        if q is None:
            continue
        support_level = mapping.get("evidence_support_level")
        suggested_code = mapping.get("suggested_option_code")
        current_answer = initial_answers.get(question_id) or {}
        requires_review = bool(mapping.get("requires_human_review"))

        mapping_id = f"MAP-{i:03d}"
        mappings_out.append({
            "mapping_id": mapping_id,
            "question_id": question_id,
            "domain_id": q["domain_id"],
            "subdomain_id": q["subdomain_id"],
            "related_fragment_ids": mapping.get("related_fragment_ids") or [],
            "mapping_reason": mapping.get("mapping_reason"),
            "evidence_support_level": support_level,
            "evidence_support_label": _EVIDENCE_SUPPORT_LEVELS.get(support_level),
            "llm_judgement": {
                "initial_option_code": current_answer.get("selected_option_code"),
                "suggested_option_code": suggested_code,
                "reason": mapping.get("reason"),
            },
            "requires_human_review": requires_review,
        })

        if requires_review:
            review_items.append({
                "review_item_id": f"REVIEW-ITEM-{len(review_items) + 1:03d}",
                "question_id": question_id,
                "review_reason_code": (
                    "SUGGESTED_OPTION_DIFFERS_FROM_INITIAL"
                    if suggested_code != current_answer.get("selected_option_code")
                    else "EVIDENCE_FLAGGED_FOR_REVIEW"
                ),
                "review_reason": mapping.get("reason"),
                "initial_answer": {
                    "option_code": current_answer.get("selected_option_code"),
                },
                "llm_suggestion": {
                    "option_code": suggested_code,
                    "evidence_support_level": support_level,
                },
                "related_mapping_ids": [mapping_id],
                "review_status": "pending",
            })

    no_evidence_ids = [
        q["question_id"] for q in candidates
        if q["question_id"] not in {m["question_id"] for m in mappings_out}
    ]

    return {
        "analysis_job": {
            "analysis_job_id": "LLM-JOB-DEMO-2026-001",
            "assessment_id": assessment["assessment_id"],
            "evidence_package_id": evidence_package["evidence_package_id"],
            "job_type": "evidence_question_review",
            "status": "completed",
            "candidate_subdomain_id": CANDIDATE_SUBDOMAIN_ID,
            "started_at": started_at.isoformat(),
            "completed_at": completed_at.isoformat(),
        },
        "evidence_fragments": fragments_out,
        "evidence_question_mappings": mappings_out,
        "review_queue": {
            "review_queue_id": "REVIEW-QUEUE-DEMO-001",
            "assessment_id": assessment["assessment_id"],
            "generation_method": "llm_evidence_analysis",
            "summary": {
                "candidate_question_count": len(candidates),
                "mapped_question_count": len(mappings_out),
                "review_required_count": len(review_items),
                "no_evidence_question_count": len(no_evidence_ids),
            },
            "no_evidence_question_ids": no_evidence_ids,
            "review_items": review_items,
        },
        "_raw_llm_response": raw,
    }


def main() -> None:
    result = run()
    out_path = OUTPUT_ALL / "llm_analysis_v0.json"
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = result["review_queue"]["summary"]
    print(f"saved {out_path}")
    print(f"candidates={summary['candidate_question_count']} "
          f"mapped={summary['mapped_question_count']} "
          f"review_required={summary['review_required_count']} "
          f"no_evidence={summary['no_evidence_question_count']}")


if __name__ == "__main__":
    main()
