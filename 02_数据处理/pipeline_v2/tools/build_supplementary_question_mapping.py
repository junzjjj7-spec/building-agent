"""
tools/build_supplementary_question_mapping.py
=================================================
把其他 4 份文档（GBT39116/GBT36073/GBT45988/TAIITRE_10004）各自已经生成好
的题目（Stage 8.6 `assessment_exam_pack_readable.json`）映射到 GBT43439
主框架的 29 个能力子域上，作为主框架题目之外的补充题源。

v0 版本明确不追求全自动挂准（用户拍板）：纯字符串/字符集合相似度规则，
不调用 LLM。三态输出：

- `mapped`：题目路径的最后一段（子域名）跟 GBT43439 某个子域名完全一致。
- `low_confidence`：不完全一致，但字符集合 Jaccard 相似度 ≥ 0.6（比如
  "计划与调度" vs "计划调度" 这种同义改写）。
- `requires_review`：字符相似度不够，机器判断不出该挂哪个子域，留给人工。

只在"子域名字符串像不像"这一个维度上判断，不看题目内容语义——这是 v0 的
明确边界，以后如果要提高 mapped 命中率，应该是加同义词表/别名映射这种
仍然是规则、可解释的机制，而不是一上来就交给 LLM（跟 Task #51-C 的教训
一致：结构化信号能表达清楚的部分，不要跳过去直接上模型）。

用法：`python tools/build_supplementary_question_mapping.py`（对 4 份文档
各生成一份 `output_all/{document_id}/supplementary_mapping_to_gbt43439.json`）
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"

SOURCE_DOCS = [
    "GBT39116_2020",
    "GBT36073_2025",
    "GBT45988_2025",
    "TAIITRE_10004_2023",
]

TARGET_FRAMEWORK = "GBT43439_2023"

_LOW_CONFIDENCE_JACCARD_THRESHOLD = 0.6


def _load_gbt43439_subdomains() -> list[dict]:
    snapshot = json.loads(
        (OUTPUT_ALL / TARGET_FRAMEWORK / "framework_snapshot_v0.json").read_text(encoding="utf-8")
    )
    out = []
    for domain in snapshot["domains"]:
        for sub in domain["subdomains"]:
            out.append({
                "domain_id": domain["domain_id"],
                "domain_name": domain["name"],
                "subdomain_id": sub["subdomain_id"],
                "subdomain_name": sub["name"],
            })
    return out


def _jaccard(a: str, b: str) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _best_match(leaf_name: str, subdomains: list[dict]) -> tuple[dict | None, str, float]:
    """返回 (最佳匹配子域或 None, match_status, match_score)。"""
    for sub in subdomains:
        if sub["subdomain_name"] == leaf_name:
            return sub, "mapped", 1.0

    best_sub = None
    best_score = 0.0
    for sub in subdomains:
        score = _jaccard(leaf_name, sub["subdomain_name"])
        if score > best_score:
            best_score = score
            best_sub = sub

    if best_score >= _LOW_CONFIDENCE_JACCARD_THRESHOLD:
        return best_sub, "low_confidence", round(best_score, 3)
    return None, "requires_review", round(best_score, 3)


def _leaf_name(path: str) -> str:
    """path 形如 "组织 › 组织建设" 或更深的多级路径，取最后一段作为子域名。"""
    segments = [s.strip() for s in path.split("›") if s.strip()]
    return segments[-1] if segments else path.strip()


def build_mapping_for(document_id: str, subdomains: list[dict]) -> dict:
    readable_path = OUTPUT_ALL / document_id / "assessment_exam_pack_readable.json"
    exam_pack = json.loads(readable_path.read_text(encoding="utf-8"))

    mappings = []
    counts = {"mapped": 0, "low_confidence": 0, "requires_review": 0}
    for level in exam_pack.get("levels") or []:
        for q in level.get("questions") or []:
            leaf = _leaf_name(q.get("path", ""))
            matched, status, score = _best_match(leaf, subdomains)
            counts[status] += 1
            mappings.append({
                "question_ref": q.get("ref"),
                "source_path": q.get("path"),
                "question_text": q.get("question"),
                "matched_domain_id": matched["domain_id"] if matched else None,
                "matched_domain_name": matched["domain_name"] if matched else None,
                "matched_subdomain_id": matched["subdomain_id"] if matched else None,
                "matched_subdomain_name": matched["subdomain_name"] if matched else None,
                "match_status": status,
                "match_score": score,
            })

    return {
        "meta": {
            "artifact_type": "supplementary_question_mapping",
            "version": "v0",
            "source_document": document_id,
            "target_framework": TARGET_FRAMEWORK,
            "generated_at": datetime.date.today().isoformat(),
            "note": (
                "v0：纯字符集合相似度规则匹配，不调用 LLM，不要求全自动挂准。"
                "requires_review 需要人工确认该题该挂到 43439 哪个子域，"
                "low_confidence 建议人工复核后再采纳。"
            ),
        },
        "summary": {"total": len(mappings), **counts},
        "mappings": mappings,
    }


def main() -> None:
    subdomains = _load_gbt43439_subdomains()
    for document_id in SOURCE_DOCS:
        readable_path = OUTPUT_ALL / document_id / "assessment_exam_pack_readable.json"
        if not readable_path.exists():
            print(f"skip {document_id}: no assessment_exam_pack_readable.json")
            continue
        result = build_mapping_for(document_id, subdomains)
        out_path = OUTPUT_ALL / document_id / "supplementary_mapping_to_gbt43439.json"
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        s = result["summary"]
        print(
            f"{document_id}: total={s['total']} mapped={s['mapped']} "
            f"low_confidence={s['low_confidence']} requires_review={s['requires_review']} "
            f"-> {out_path}"
        )


if __name__ == "__main__":
    main()
