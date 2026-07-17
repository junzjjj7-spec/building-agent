"""
tools/build_unified_exam_bundle.py
======================================
合成统一试卷大 JSON：`43439 主要求 + 43439 主问题 + 其他文档补充题 +
source_ref + 分值字段预留`，以 GBT43439 的能力域/能力子域为主框架骨架，
把其他 4 份文档里映射得上的题目挂到对应子域下面，挂不上的单独列出来。

依赖（按顺序先跑）：
1. `tools/build_framework_snapshot_gbt43439.py` → framework_snapshot_v0.json
2. `tools/apply_unresolved_flags_gbt43439.py` → 带 unresolved 标记的 exam pack
3. `tools/build_supplementary_question_mapping.py` → 4 份补充题源映射文件

输出：`output_all/unified_exam_bundle_v0.json`（跨文档产物，不属于任何单一
document_id 的 output_all/{doc}/ 目录，放在 output_all/ 根下）。

分值字段目前只预留位置（`scoring.status = "reserved"`），不填真实值——
具体计分规则见会议纪要驱动的评分模型，是后续任务，这里不抢跑。
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"

MASTER_DOC = "GBT43439_2023"
SUPPLEMENTARY_DOCS = [
    "GBT39116_2020",
    "GBT36073_2025",
    "GBT45988_2025",
    "TAIITRE_10004_2023",
]


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def build() -> dict:
    snapshot = _load_json(OUTPUT_ALL / MASTER_DOC / "framework_snapshot_v0.json")
    master_exam = _load_json(OUTPUT_ALL / MASTER_DOC / "assessment_exam_pack_readable.json")

    # requirement_id -> 该子域所在 (domain_id, subdomain_id)，供把 43439
    # 自己的题目（按 ref_index 反查 requirement_id）挂回正确子域用。
    subdomain_by_id: dict[str, dict] = {}
    requirement_to_subdomain: dict[str, str] = {}
    for domain in snapshot["domains"]:
        for sub in domain["subdomains"]:
            subdomain_by_id[sub["subdomain_id"]] = {
                "domain_id": domain["domain_id"],
                "domain_name": domain["name"],
                "subdomain_id": sub["subdomain_id"],
                "subdomain_name": sub["name"],
                "master_requirements": sub["requirements"],
                "master_questions": [],
                "supplementary_questions": [],
            }
            for req in sub["requirements"]:
                requirement_to_subdomain[req["requirement_id"]] = sub["subdomain_id"]

    # ref_index: ref -> question_id（不是 requirement_id！question_id 在
    # 有 a/b/c 分句拆题时会带 "_a"/"_b" 后缀，如 "REQ_xxxx_a"——真正的
    # requirement_id 是去掉最后一段下划线后缀，见
    # `stages/stage8_6_exam_pack_builder.py` 的 question_id 生成规则。
    ref_index = master_exam.get("ref_index") or {}
    for level in master_exam.get("levels") or []:
        for q in level.get("questions") or []:
            question_id = ref_index.get(q.get("ref"), "")
            requirement_id = question_id.rsplit("_", 1)[0] if question_id else ""
            subdomain_id = requirement_to_subdomain.get(requirement_id)
            if subdomain_id is None:
                continue
            subdomain_by_id[subdomain_id]["master_questions"].append({
                "ref": q.get("ref"),
                "question_text": q.get("question"),
                "options": q.get("options"),
                "requires_review": q.get("needs_review", False),
                "unresolved_ref": q.get("unresolved_ref"),
            })

    unmapped_supplementary: dict[str, list] = {}
    supplementary_summary: dict[str, dict] = {}
    for doc_id in SUPPLEMENTARY_DOCS:
        mapping_path = OUTPUT_ALL / doc_id / "supplementary_mapping_to_gbt43439.json"
        if not mapping_path.exists():
            continue
        mapping = _load_json(mapping_path)
        supplementary_summary[doc_id] = mapping["summary"]
        unmapped = []
        for m in mapping["mappings"]:
            entry = {
                "source_document": doc_id,
                "question_ref": m["question_ref"],
                "source_path": m["source_path"],
                "question_text": m["question_text"],
                "match_status": m["match_status"],
                "match_score": m["match_score"],
            }
            if m["match_status"] in ("mapped", "low_confidence") and m["matched_subdomain_id"]:
                subdomain_by_id[m["matched_subdomain_id"]]["supplementary_questions"].append(entry)
            else:
                unmapped.append(entry)
        if unmapped:
            unmapped_supplementary[doc_id] = unmapped

    domains_out = []
    for domain in snapshot["domains"]:
        domains_out.append({
            "domain_id": domain["domain_id"],
            "name": domain["name"],
            "subdomains": [
                subdomain_by_id[sub["subdomain_id"]] for sub in domain["subdomains"]
            ],
        })

    return {
        "meta": {
            "artifact_type": "unified_exam_bundle",
            "version": "v0",
            "status": "candidate",
            "master_framework_document": MASTER_DOC,
            "supplementary_documents": SUPPLEMENTARY_DOCS,
            "generated_at": datetime.date.today().isoformat(),
            "note": (
                "以 GBT43439 能力域/能力子域为主框架骨架的综合试卷候选版。"
                "43439 自身 unresolved 的 12 条要求已在 master_requirements/"
                "master_questions 里标记，不代表内容已确认正确。补充题源映射"
                "是 v0 规则匹配（字符相似度），mapped/low_confidence 已挂到"
                "对应子域，requires_review 在 unmapped_supplementary_questions "
                "里，需要人工确认归属。"
            ),
            "accuracy_snapshot": snapshot["meta"]["accuracy_snapshot"],
            "supplementary_mapping_summary": supplementary_summary,
        },
        "domains": domains_out,
        "unmapped_supplementary_questions": unmapped_supplementary,
        "scoring": {
            "status": "reserved",
            "note": "计分规则未接入，字段先占位，具体规则见会议纪要驱动的评分模型（后续任务）。",
            "reserved_fields": ["weight", "score_ratio", "level_bracket", "domain_weight", "subdomain_weight"],
        },
    }


def main() -> None:
    bundle = build()
    out_path = OUTPUT_ALL / "unified_exam_bundle_v0.json"
    out_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")

    total_master_q = sum(
        len(sub["master_questions"])
        for domain in bundle["domains"] for sub in domain["subdomains"]
    )
    total_supp_q = sum(
        len(sub["supplementary_questions"])
        for domain in bundle["domains"] for sub in domain["subdomains"]
    )
    total_unmapped = sum(len(v) for v in bundle["unmapped_supplementary_questions"].values())
    print(f"saved {out_path}")
    print(f"master_questions={total_master_q} supplementary_questions_attached={total_supp_q} "
          f"unmapped_supplementary={total_unmapped}")


if __name__ == "__main__":
    main()
