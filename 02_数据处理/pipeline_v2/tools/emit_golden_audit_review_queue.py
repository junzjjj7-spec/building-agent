"""
tools/emit_golden_audit_review_queue.py
=========================================
把 audit_gbt36073_golden.py（或同族审计脚本）产出的 golden-vs-actual
差异报告，转换成一份可追溯的人工复核队列（review_required），而不是
让这些差异停留在一次性命令行输出里、无法在产物中被看到。

不尝试自动修复任何差异——MinerU 抽取遗漏无法靠规则猜回原文，
这是 P2 完整性缺口的显式追踪，不是内容恢复。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

_RULE_ID = "GOLDEN_VS_ACTUAL_GAP"

_REASONS = {
    "SOURCE_ITEM_MISSING": (
        "golden 参考模型中存在该子域，但 MinerU 抽取的正文文本中找不到"
        "对应条目，疑为抽取遗漏，需对照原始 PDF 人工复核"
    ),
    "SOURCE_LEVELS_MISMATCH": (
        "golden 参考模型中该子域有完整的一至五级描述，但 MinerU 抽取的"
        "正文文本等级序列不完整，需对照原始 PDF 人工复核"
    ),
    "TEXT_MISMATCH": (
        "golden 参考模型与 MinerU 抽取正文在该等级的文本内容不一致，"
        "需对照原始 PDF 判断哪一份准确"
    ),
}


def build_review_queue(
    document_id: str,
    audit_report: dict[str, Any],
) -> list[dict[str, Any]]:
    queue: list[dict[str, Any]] = []
    for mismatch in audit_report.get("mismatches", []):
        code = mismatch.get("code", "")
        detail = {
            key: value
            for key, value in mismatch.items()
            if key not in ("item", "code")
        }
        queue.append({
            "document_id": document_id,
            "rule_id": _RULE_ID,
            "item": mismatch.get("item", ""),
            "code": code,
            "confidence": 0.99,
            "reason": _REASONS.get(code, "golden 与 actual 存在未分类差异，需人工复核"),
            "detail": detail,
        })
    return queue


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("document_id")
    parser.add_argument("audit_report_path")
    parser.add_argument("output_path")
    args = parser.parse_args()

    audit_report = json.loads(Path(args.audit_report_path).read_text(encoding="utf-8"))
    queue = build_review_queue(args.document_id, audit_report)

    Path(args.output_path).write_text(
        json.dumps(queue, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"{len(queue)} 条 golden-vs-actual 差异写入 {args.output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
