"""
tools/apply_unresolved_flags_gbt43439.py
============================================
把 `framework_snapshot_v0.json` 里标记的 unresolved requirement_id 传导进
Stage 8.6 已经生成好的三层试卷产物（`assessment_exam_pack.json` /
`_readable.json` / `.html`），让下游（人工审核、后续映射层）能看到"这道题
背后的原文是已知有问题的"，不是把已知错误内容当成干净题目悄悄发出去。

Stage 8.6 本身的 `requires_review` 只在"完全没抽到正文"这种结构性情况下才
置 True（见 `stages/stage8_6_exam_pack_builder.py` 第 304-305 行），跟"内容
语义上错但格式完整"是两类完全不同的信号——`框架清单`里的 12 条 unresolved
基本都是"格式完整、语义错"，不会被 Stage 8.6 自己的判断标记到，所以需要这个
单独的传导步骤。

只做标记的 OR 合并（已有 True 的不会被覆盖成 False），不改动题目文本本身。

用法：先跑 `python tools/build_framework_snapshot_gbt43439.py` 生成/更新
快照，再跑这个脚本。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PIPELINE_ROOT))

from stages.stage8_6_readable_exam_renderer import ReadableExamPackRenderer  # noqa: E402
from stages.stage8_6_html_renderer import ExamPackHtmlRenderer  # noqa: E402

DOC_DIR = PIPELINE_ROOT / "output_all" / "GBT43439_2023"


def _unresolved_requirement_ids(snapshot: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for domain in snapshot.get("domains") or []:
        for sub in domain.get("subdomains") or []:
            for req in sub.get("requirements") or []:
                if req.get("unresolved"):
                    out[req["requirement_id"]] = req.get("unresolved_ref") or {}
    return out


def _walk_questions(node: Any):
    if isinstance(node, dict):
        for q in node.get("questions") or []:
            yield q
        for key in ("domains", "children"):
            for child in node.get(key) or []:
                yield from _walk_questions(child)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_questions(item)


def apply() -> dict[str, int]:
    snapshot = json.loads((DOC_DIR / "framework_snapshot_v0.json").read_text(encoding="utf-8"))
    unresolved = _unresolved_requirement_ids(snapshot)

    exam_pack_path = DOC_DIR / "assessment_exam_pack.json"
    exam_pack = json.loads(exam_pack_path.read_text(encoding="utf-8"))

    patched = 0
    for level in exam_pack.get("levels") or []:
        for q in _walk_questions(level):
            ref = unresolved.get(q.get("requirement_id"))
            if ref is None:
                continue
            if not q.get("requires_review"):
                patched += 1
            q["requires_review"] = True
            q["unresolved_ref"] = ref
    for q in exam_pack.get("foundation_indicators") and _walk_questions(exam_pack["foundation_indicators"]) or []:
        ref = unresolved.get(q.get("requirement_id"))
        if ref is None:
            continue
        if not q.get("requires_review"):
            patched += 1
        q["requires_review"] = True
        q["unresolved_ref"] = ref

    exam_pack_path.write_text(json.dumps(exam_pack, ensure_ascii=False, indent=2), encoding="utf-8")

    readable = ReadableExamPackRenderer().render(exam_pack)
    (DOC_DIR / "assessment_exam_pack_readable.json").write_text(
        json.dumps(readable, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    html = ExamPackHtmlRenderer().render(readable)
    (DOC_DIR / "assessment_exam_pack.html").write_text(html, encoding="utf-8")

    return {"unresolved_requirements": len(unresolved), "questions_patched": patched}


def main() -> None:
    stats = apply()
    print(f"unresolved requirements: {stats['unresolved_requirements']}")
    print(f"questions patched with requires_review: {stats['questions_patched']}")


if __name__ == "__main__":
    main()
