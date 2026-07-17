"""
tools/apply_quality_gate_v0.py
==================================
最小版质量闸门（2026-07-13 用户明确拍板的窄范围改动，跑在
`tools/build_paper_v0.py` 之后）：

    1. 补充题加 inclusion_status
    2. 补充题加 formal_use_eligibility
    3. 所有题加 quality_status（+ quality_issues 明细）
    4. 136 道 low_confidence 补充题标 blocked
    5. 不改选项 label
    6. 不改评分
    7. 不拆题
    8. 不改 534 题总量，只阻断"正式可用性"

明确不做的事（都是用户这次划的边界，不是我漏了）：不碰 SATISFACTION_SCALE_V1
的文案（会议纪要口径，改口径要开 V2 而不是静默覆盖，这次根本不碰）、不做
题干润色、不拆复合题、不改 `evidence_review/weight_allocation.py` 的评分
逻辑、不改题目总量。

字段语义：
- `quality_status`："ok" | "needs_review"。检测两类已验证过的真实问题
  （regex 检出 8 道复合题、`unresolved` 标记的 20 道 439 已知内容问题），
  不是猜的。补充题目前没有检出新的复合题（真实扫描确认 0 道）。
- `inclusion_status`（只在补充题上有意义，439 基座题恒为 None）："pending_
  review"——**全部**补充题，不管 match_status 是 mapped 还是
  low_confidence，统统标 pending_review，因为现在没有任何一条真的被人工
  看过、批准过。"mapped"（字符串精确匹配）不等于"人工确认过"，这两件事
  不能混淆——跟 Task #51-C 反复验证过的教训一致：规则/自动化的中间结果，
  在人确认之前不能当成"已核准"。
- `formal_use_eligibility`："allowed" | "pending_review" | "blocked"：
    * 439 基座题：quality_status=="ok" -> allowed；否则 pending_review。
    * 补充题（mapped，高置信）：pending_review（等人工过一遍，不是不能用，
      是还没人看过）。
    * 补充题（low_confidence）：blocked，硬闸门，不能进入正式评估结果，
      不因为 quality_status 是 ok 就绕过。

用法：先跑 `python tools/build_paper_v0.py` 生成/更新题库，
再跑 `python tools/apply_quality_gate_v0.py` 打质量闸门标记。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"
PAPER_PATH = OUTPUT_ALL / "paper_v0.json"

_MULTI_CLAUSE_MARKER_RE = re.compile(r"[a-e][)）]")
_COMPOUND_MARKER_THRESHOLD = 2


def _detect_quality_issues(question: dict) -> list[dict]:
    issues = []

    if len(_MULTI_CLAUSE_MARKER_RE.findall(question["stem"])) >= _COMPOUND_MARKER_THRESHOLD:
        issues.append({
            "code": "COMPOUND_REQUIREMENT",
            "description": "题干中出现 2 个以上 a)/b)/c) 类枚举标记，可能包含多个独立要求，未拆分。",
        })

    if question.get("unresolved"):
        ref = question.get("unresolved_ref") or {}
        issues.append({
            "code": "KNOWN_PARSING_ISSUE",
            "description": ref.get("reason") or "已知的解析正确率问题，见错误分类清单。",
        })

    return issues


def _formal_use_eligibility(question: dict, quality_ok: bool) -> str:
    if question["origin"] == "primary":
        return "allowed" if quality_ok else "pending_review"

    match_status = question["supplementary_mapping"]["match_status"]
    if match_status == "low_confidence":
        return "blocked"
    # match_status == "mapped"：置信度高，但还没有人真正看过、批准过。
    return "pending_review"


def apply() -> dict:
    paper = json.loads(PAPER_PATH.read_text(encoding="utf-8"))

    counts = {"quality_ok": 0, "quality_needs_review": 0,
              "allowed": 0, "pending_review": 0, "blocked": 0}

    for q in paper["questions"]:
        issues = _detect_quality_issues(q)
        quality_ok = not issues
        q["quality_status"] = "ok" if quality_ok else "needs_review"
        q["quality_issues"] = issues
        counts["quality_ok" if quality_ok else "quality_needs_review"] += 1

        if q["origin"] == "supplementary":
            q["inclusion_status"] = "pending_review"
        else:
            q["inclusion_status"] = None

        eligibility = _formal_use_eligibility(q, quality_ok)
        q["formal_use_eligibility"] = eligibility
        counts[eligibility] += 1

    paper["meta"]["quality_gate"] = {
        "version": "v0",
        "applied_at_field": "quality_status / inclusion_status / formal_use_eligibility",
        "note": (
            "最小版质量闸门：不改选项文案、不改评分、不拆题、不改534题总量，"
            "只标记正式可用性。low_confidence 补充题一律 blocked；mapped 补充题"
            "和 439 基座题默认按各自规则给 allowed/pending_review，但都不代表"
            "已经人工确认——inclusion_status=pending_review 覆盖全部补充题。"
        ),
        "summary": counts,
    }
    return paper


def main() -> None:
    paper = apply()
    PAPER_PATH.write_text(json.dumps(paper, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = paper["meta"]["quality_gate"]["summary"]
    print(f"saved {PAPER_PATH}")
    print(f"quality: ok={summary['quality_ok']} needs_review={summary['quality_needs_review']}")
    print(f"formal_use_eligibility: allowed={summary['allowed']} "
          f"pending_review={summary['pending_review']} blocked={summary['blocked']}")


if __name__ == "__main__":
    main()
