"""
tools/build_paper_v0.py
===========================
证据复核架构 v0 的 `paper.json`（题库/试卷）生成脚本——**GBT43439 为基座
框架，其他 4 份文档已挂上的补充题合并进同一份题库**，产出的是可以直接
拿去给企业作答的完整一份试卷 JSON，不是只有 439 自己的那 311 题。

（2026-07-13 架构修正：最初这个脚本只转换了 439 自己的题，用户指出正确
顺序应该是"439 为基座格式，其他文档补充生成题，先合成一份完整大 JSON
试卷，企业答完之后才提交证据、走证据复核这个后序接口"——证据复核是
独立于试卷生成的下一阶段，不是同一条紧挨着的流水线。这一版把补充题
真正合并进来，不再是两份分开的 JSON。）

数据来源：
- 439 主框架题：`output_all/unified_exam_bundle_v0.json` 的
  `master_requirements`（真实 canonical model，133/145 正确率）。
- 补充题：同一份 bundle 里已经挂好 `subdomain_id` 的 `supplementary_
  questions`（v0 规则匹配，见 `tools/build_supplementary_question_
  mapping.py`），但这份数据本身只有 question_ref/question_text，缺
  `source_ref`（原文页码表格定位）和 `evidence_hint`——这两个字段要
  回头从各自文档自己的 `assessment_exam_pack.json` 里按 question_id
  查回来，不能凭空补。

question_id 短码：同一个子域、同一个等级下，439 原生题和补充题共用一套
连续编号（`{子域码}-L{等级}-{序号}`），439 原生题排在前面、补充题排在
后面——同一个槽位下"谁是基座、谁是补充"从题号本身就看得出顺序，但不用
两套不同的编号风格。补充题额外带 `origin: "supplementary"` 和
`supplementary_mapping`（来源文档、匹配置信度）两个字段做区分，439 原生
题这两个字段是 None，一眼能看出这题是不是"借来的"。

不写死 `max_score`——满分按权重在生成具体试卷实例时动态算
（`evidence_review/weight_allocation.py`），题库本身不带这个数字。

用法：`python tools/build_paper_v0.py`
"""

from __future__ import annotations

import datetime
import json
import re
import sys
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"
MASTER_DOC = "GBT43439_2023"

sys.path.insert(0, str(PIPELINE_ROOT))
from evidence_review.weight_allocation import score_ratio_for_option  # noqa: E402

# 域名 -> 短码，按会议纪要框架表原文顺序（跟 unified_exam_bundle_v0.json
# 里域出现的顺序天然一致，这里显式写出来而不是用序号自动生成，避免上游
# 数据顺序万一变了导致短码悄悄漂移却没人发现）。
_DOMAIN_CODE = {
    "组织": "ORG",
    "技术": "TECH",
    "数据": "DATA",
    "资源": "RES",
    "数字化运营": "OPS",
    "数字化生产": "PROD",
    "数字化服务": "SVC",
}

_STANDARD_CODE = {
    "GBT43439_2023": "GB/T 43439-2023",
    "GBT39116_2020": "GB/T 39116-2020",
    "GBT36073_2025": "GB/T 36073-2025",
    "GBT45988_2025": "GB/T 45988-2025",
    "TAIITRE_10004_2023": "T/AIITRE 10004-2023",
}

_ASSESSMENT_SCALE_ID = "SATISFACTION_SCALE_V1"

# 通用默认文案——题目没有自己的 option_descriptions（未润色）时的兜底展示。
# score_ratio 不在这里写死，从 evidence_review/weight_allocation.py 的
# score_ratio_for_option() 现取，避免评分口径和展示口径出现两份、将来改一处
# 忘了改另一处。
_OPTIONS_V1 = [
    {
        "code": "FULLY_MET", "label": "全部满足",
        "description": "该项要求已全面落实，各方面均已建立稳定机制并有效执行。",
        "score_ratio": score_ratio_for_option("FULLY_MET"),
    },
    {
        "code": "MOSTLY_MET", "label": "大部分满足",
        "description": "该项要求已基本落实，主要机制已建立，但在执行深度或覆盖范围上仍有提升空间。",
        "score_ratio": score_ratio_for_option("MOSTLY_MET"),
    },
    {
        "code": "PARTIALLY_MET", "label": "部分满足",
        "description": "该项要求部分落实，仅在有限范围内开展相关工作，尚未形成完整机制。",
        "score_ratio": score_ratio_for_option("PARTIALLY_MET"),
    },
    {
        "code": "NOT_MET", "label": "不满足",
        "description": "该项要求尚未落实，暂无相关机制或实践。",
        "score_ratio": score_ratio_for_option("NOT_MET"),
    },
]

_QUESTION_TEXT_PREFIX = "是否满足以下要求："
_CLAUSE_LETTER_RE = re.compile(r"^REQ_[0-9a-f]+_([a-z])$")
_SUPP_REF_LEVEL_RE = re.compile(r"^L(\d+)-")


def _strip_question_prefix(text: str) -> str:
    return text[len(_QUESTION_TEXT_PREFIX):] if text.startswith(_QUESTION_TEXT_PREFIX) else text


def _walk_questions(node):
    for q in node.get("questions") or []:
        yield q
    for key in ("domains", "children"):
        for child in node.get(key) or []:
            yield from _walk_questions(child)


def _load_exam_pack_question_index(document_id: str) -> dict[str, dict]:
    """question_id（带 a/b/c 后缀）-> {source_refs, evidence_hint}，
    439 和补充文档通用（都是同一套 Stage 8.6 产物结构）。"""
    exam_pack = json.loads(
        (OUTPUT_ALL / document_id / "assessment_exam_pack.json").read_text(encoding="utf-8")
    )
    index: dict[str, dict] = {}
    for level in exam_pack.get("levels") or []:
        for q in _walk_questions(level):
            index[q["question_id"]] = {
                "source_refs": q.get("source_refs"),
                "evidence_hint": q.get("evidence_type"),
            }
    return index


def _load_ref_index(document_id: str) -> dict[str, str]:
    """ref（如 "L1-008"）-> question_id（带后缀），来自 readable 产物自带的
    ref_index，不用自己重新扁平化一遍树。"""
    readable = json.loads(
        (OUTPUT_ALL / document_id / "assessment_exam_pack_readable.json").read_text(encoding="utf-8")
    )
    return readable.get("ref_index") or {}


def _build_native_questions(bundle: dict, master_index: dict[str, dict]) -> list[dict]:
    """439 自己的题（基座框架），按 domain -> subdomain -> level 顺序生成，
    返回时附带每个子域的 per_level_seq 起点信息，供补充题接着编号用。"""
    questions_out: list[dict] = []
    per_subdomain_level_seq: dict[str, dict[int, int]] = {}

    for domain in bundle["domains"]:
        domain_code = _DOMAIN_CODE.get(domain["name"])
        if domain_code is None:
            raise RuntimeError(f"未知能力域，_DOMAIN_CODE 需要补充: {domain['name']!r}")

        for sub_index, sub in enumerate(domain["subdomains"], start=1):
            sub_code = f"{domain_code}-{sub_index:02d}"
            per_level_seq: dict[int, int] = {}

            for req in sub["master_requirements"]:
                level = req["level"]
                matching_qids = sorted(
                    qid for qid in master_index
                    if qid == req["requirement_id"] or qid.startswith(req["requirement_id"] + "_")
                )
                if not matching_qids:
                    continue

                for qid in matching_qids:
                    per_level_seq[level] = per_level_seq.get(level, 0) + 1
                    seq = per_level_seq[level]
                    question_id = f"{sub_code}-L{level}-{seq:03d}"

                    clause_match = _CLAUSE_LETTER_RE.match(qid)
                    requirement_code = clause_match.group(1) if clause_match else None
                    stem = _question_stem_index(MASTER_DOC).get(qid) or req["original_text"]

                    questions_out.append({
                        "question_id": question_id,
                        "sequence": len(questions_out) + 1,
                        "question_type": "maturity_scale",
                        "origin": "primary",
                        "domain_id": domain_code,
                        "domain_name": domain["name"],
                        "subdomain_id": sub_code,
                        "subdomain_name": sub["subdomain_name"],
                        "maturity_level": level,
                        "stem": stem,
                        "assessment_scale_id": _ASSESSMENT_SCALE_ID,
                        "option_descriptions": None,
                        "source": {
                            "standard_code": _STANDARD_CODE[MASTER_DOC],
                            "chapter": None,
                            "requirement_code": requirement_code,
                            "source_text": stem,
                            "source_ref": req.get("source_ref"),
                        },
                        "evidence_review_config": {
                            "allow_evidence_mapping": True,
                            "review_when_evidence_conflicts": True,
                            "review_when_evidence_insufficient": True,
                            "review_when_llm_suggests_change": True,
                        },
                        "evidence_hint": master_index.get(qid, {}).get("evidence_hint"),
                        "unresolved": req.get("unresolved", False),
                        "unresolved_ref": req.get("unresolved_ref"),
                        "supplementary_mapping": None,
                        "tags": [domain["name"], sub["subdomain_name"], f"{level}级成熟度"],
                    })

            per_subdomain_level_seq[sub_code] = per_level_seq

    return questions_out, per_subdomain_level_seq


_QUESTION_STEM_CACHE: dict[str, dict[str, str]] = {}


def _question_stem_index(document_id: str) -> dict[str, str]:
    """question_id（带 a/b/c 后缀）-> 题干原文，比 requirement 整条
    original_text 更精确（是 Stage 8.6 已经按 a/b/c 拆好的原文片段），
    带缓存避免每道题都重新扁平化一遍整棵树。"""
    if document_id not in _QUESTION_STEM_CACHE:
        exam_pack = json.loads(
            (OUTPUT_ALL / document_id / "assessment_exam_pack.json").read_text(encoding="utf-8")
        )
        flat = {}
        for level in exam_pack.get("levels") or []:
            for q in _walk_questions(level):
                flat[q["question_id"]] = _strip_question_prefix(q.get("question_text", ""))
        _QUESTION_STEM_CACHE[document_id] = flat
    return _QUESTION_STEM_CACHE[document_id]


def _append_supplementary_questions(
    questions_out: list[dict],
    bundle: dict,
    per_subdomain_level_seq: dict[str, dict[int, int]],
) -> None:
    ref_index_cache: dict[str, dict[str, str]] = {}
    meta_index_cache: dict[str, dict[str, dict]] = {}

    for domain in bundle["domains"]:
        domain_code = _DOMAIN_CODE[domain["name"]]
        for sub_index, sub in enumerate(domain["subdomains"], start=1):
            sub_code = f"{domain_code}-{sub_index:02d}"
            per_level_seq = per_subdomain_level_seq.setdefault(sub_code, {})

            for supp in sub["supplementary_questions"]:
                source_doc = supp["source_document"]
                if source_doc not in ref_index_cache:
                    ref_index_cache[source_doc] = _load_ref_index(source_doc)
                    meta_index_cache[source_doc] = _load_exam_pack_question_index(source_doc)

                level_match = _SUPP_REF_LEVEL_RE.match(supp["question_ref"])
                if not level_match:
                    continue  # 没有 L{n}- 前缀的（目前没有这种情况，防御性跳过）
                level = int(level_match.group(1))

                qid = ref_index_cache[source_doc].get(supp["question_ref"])
                meta = meta_index_cache[source_doc].get(qid, {}) if qid else {}
                stem = _strip_question_prefix(supp["question_text"])

                per_level_seq[level] = per_level_seq.get(level, 0) + 1
                seq = per_level_seq[level]
                question_id = f"{sub_code}-L{level}-{seq:03d}"

                questions_out.append({
                    "question_id": question_id,
                    "sequence": len(questions_out) + 1,
                    "question_type": "maturity_scale",
                    "origin": "supplementary",
                    "domain_id": domain_code,
                    "domain_name": domain["name"],
                    "subdomain_id": sub_code,
                    "subdomain_name": sub["subdomain_name"],
                    "maturity_level": level,
                    "stem": stem,
                    "assessment_scale_id": _ASSESSMENT_SCALE_ID,
                        "option_descriptions": None,
                    "source": {
                        "standard_code": _STANDARD_CODE.get(source_doc, source_doc),
                        "chapter": None,
                        "requirement_code": None,
                        "source_text": stem,
                        "source_ref": (meta.get("source_refs") or [None])[0],
                    },
                    "evidence_review_config": {
                        "allow_evidence_mapping": True,
                        "review_when_evidence_conflicts": True,
                        "review_when_evidence_insufficient": True,
                        "review_when_llm_suggests_change": True,
                    },
                    "evidence_hint": meta.get("evidence_hint"),
                    "unresolved": False,
                    "unresolved_ref": None,
                    "supplementary_mapping": {
                        "source_document": source_doc,
                        "source_question_ref": supp["question_ref"],
                        "match_status": supp["match_status"],
                        "match_score": supp["match_score"],
                    },
                    "tags": [domain["name"], sub["subdomain_name"], f"{level}级成熟度", "补充题源"],
                })


def build() -> dict:
    bundle = json.loads((OUTPUT_ALL / "unified_exam_bundle_v0.json").read_text(encoding="utf-8"))
    master_index = _load_exam_pack_question_index(MASTER_DOC)

    questions_out, per_subdomain_level_seq = _build_native_questions(bundle, master_index)
    _append_supplementary_questions(questions_out, bundle, per_subdomain_level_seq)

    primary_count = sum(1 for q in questions_out if q["origin"] == "primary")
    supplementary_count = sum(1 for q in questions_out if q["origin"] == "supplementary")

    return {
        "meta": {
            "artifact_type": "paper",
            "version": "v0",
            "master_framework_document": MASTER_DOC,
            "supplementary_documents": sorted(
                {q["supplementary_mapping"]["source_document"] for q in questions_out if q["supplementary_mapping"]}
            ),
            "generated_at": datetime.date.today().isoformat(),
            "source_bundle": "output_all/unified_exam_bundle_v0.json",
            "note": (
                "GBT43439 为基座框架，其他文档已挂好的补充题合并进同一份题库，"
                "是可以直接给企业作答的完整试卷。question_id 短码同一子域/等级"
                "下基座题和补充题共用一套连续编号，基座题在前、补充题在后；"
                "补充题额外带 origin=\"supplementary\" 和 supplementary_mapping"
                "（来源文档+匹配置信度）两个字段做区分。不带 max_score——满分"
                "按权重在生成具体试卷实例时动态计算，不在题库里写死。评分统一、"
                "展示可变：assessment_scales 定义的 code/score_ratio 是唯一评分"
                "口径，不允许按题覆盖；每道题的 option_descriptions 默认 null"
                "（未润色，前端退回 assessment_scales 的通用 label/description），"
                "以后按题干润色时只填 description 文案（按 code 索引），不改"
                "code/score_ratio——润色是纯展示层的事，不影响评分。"
            ),
            "question_counts": {
                "primary": primary_count,
                "supplementary": supplementary_count,
                "total": len(questions_out),
            },
        },
        "assessment_scales": {
            _ASSESSMENT_SCALE_ID: _OPTIONS_V1,
        },
        "questions": questions_out,
    }


def main() -> None:
    paper = build()
    out_path = OUTPUT_ALL / "paper_v0.json"
    out_path.write_text(json.dumps(paper, ensure_ascii=False, indent=2), encoding="utf-8")
    counts = paper["meta"]["question_counts"]
    print(f"saved {out_path}")
    print(f"primary={counts['primary']} supplementary={counts['supplementary']} total={counts['total']}")
    unresolved = sum(1 for q in paper["questions"] if q["unresolved"])
    print(f"unresolved: {unresolved}")


if __name__ == "__main__":
    main()
