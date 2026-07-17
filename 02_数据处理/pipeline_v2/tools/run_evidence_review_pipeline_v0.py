"""
tools/run_evidence_review_pipeline_v0.py
============================================
证据复核架构 v0 的**唯一入口脚本**——按正确顺序跑完"439 主框架 →
统一题库 → 质量闸门 → 演示作答/证据/复核/最终结果 → 顶层大 JSON"整条链，
不用记 6、7 个脚本各自的调用顺序。

明确排除在外的一步：`tools/run_evidence_analysis_v0.py`（真实调用 LLM 做
证据抽取+关联+复核队列）**不在这里自动跑**——那一步真花钱、真调用外部
接口，改一次题库结构不该顺手重新触发一次真实 LLM 调用。只要候选子域
（ORG-01）的题目集合没变（本脚本每次跑完会打印这个检查结果），已有的
`llm_analysis_v0.json` 就还能复用，需要真的重新分析时手动单独跑那个脚本。

跑的顺序（对应 GBT43439 骨架修复完成之后的两个阶段）：

    阶段一：试卷生成
      1. build_framework_snapshot_gbt43439.py   -> framework_snapshot_v0.json
      2. apply_unresolved_flags_gbt43439.py     -> 439 exam pack 打 unresolved 标记
      3. build_supplementary_question_mapping.py -> 4 份文档各自的映射文件
      4. build_unified_exam_bundle.py           -> unified_exam_bundle_v0.json
      5. build_paper_v0.py                      -> paper_v0.json（534题完整试卷）
      6. apply_quality_gate_v0.py               -> 质量闸门标记

    阶段二：证据复核演示链（跟阶段一同步，不是重新设计）
      7. build_sample_assessment_v0.py          -> assessment/evidence_package
      [ 手动单独跑 run_evidence_analysis_v0.py，除非候选题目集合变了 ]
      8. build_review_records_v0.py             -> review_records/final_result
      9. assemble_evidence_review_bundle_v0.py  -> evidence_review_bundle_v0.json

用法：`python tools/run_evidence_review_pipeline_v0.py`
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    # Windows 控制台默认 gbk，编码不了 ✓/⚠ 这类符号，直接重配置输出编码，
    # 不用把这些符号从提示信息里删掉迁就控制台。
    sys.stdout.reconfigure(encoding="utf-8")

TOOLS_DIR = Path(__file__).resolve().parent
OUTPUT_ALL = TOOLS_DIR.parent / "output_all"

_STAGE1_STEPS = [
    "build_framework_snapshot_gbt43439.py",
    "apply_unresolved_flags_gbt43439.py",
    "build_supplementary_question_mapping.py",
    "build_unified_exam_bundle.py",
    "build_paper_v0.py",
    "apply_quality_gate_v0.py",
]

_STAGE2_STEPS = [
    "build_sample_assessment_v0.py",
    "build_review_records_v0.py",
    "assemble_evidence_review_bundle_v0.py",
]


def _run_step(script_name: str) -> None:
    print(f"\n$ python tools/{script_name}")
    result = subprocess.run(
        [sys.executable, str(TOOLS_DIR / script_name)],
        cwd=str(TOOLS_DIR.parent),
    )
    if result.returncode != 0:
        raise RuntimeError(f"{script_name} 失败（returncode={result.returncode}），停在这一步，后面不再继续")


def _candidate_questions_signature() -> list[str]:
    """真实 LLM 分析（run_evidence_analysis_v0.py）目前只对 ORG-01 子域
    跑——用这个子域的 question_id 集合当"签名"，题库重新生成后拿来对比，
    没变就说明现有 llm_analysis_v0.json 还能直接复用，不用花钱重新调用。"""
    paper = json.loads((OUTPUT_ALL / "paper_v0.json").read_text(encoding="utf-8"))
    return sorted(q["question_id"] for q in paper["questions"] if q["subdomain_id"] == "ORG-01")


def main() -> None:
    print("=== 阶段一：试卷生成 ===")
    for step in _STAGE1_STEPS:
        _run_step(step)

    signature_after = _candidate_questions_signature()
    llm_analysis_path = OUTPUT_ALL / "llm_analysis_v0.json"
    llm_analysis_stale = True
    if llm_analysis_path.exists():
        llm_analysis = json.loads(llm_analysis_path.read_text(encoding="utf-8"))
        analyzed_ids = sorted(
            m["question_id"] for m in llm_analysis.get("evidence_question_mappings") or []
        )
        # 候选子域全部题目应该都出现在 mapping 里（真实调用会尝试关联每一
        # 道候选题，即使判定 NO_SUPPORT 也会留一条 mapping 记录）。
        llm_analysis_stale = set(analyzed_ids) != set(signature_after)

    if llm_analysis_stale:
        print(
            "\n⚠ ORG-01 候选题目集合变了（或 llm_analysis_v0.json 不存在），"
            "现有真实 LLM 分析结果可能不再对应当前题库。\n"
            "  需要的话手动单独跑：python tools/run_evidence_analysis_v0.py"
            "（会真实调用 LLM，不在本脚本里自动触发）。"
        )
    else:
        print("\n✓ ORG-01 候选题目集合未变，现有 llm_analysis_v0.json 可以直接复用，跳过真实 LLM 调用。")

    if not llm_analysis_path.exists():
        print("没有 llm_analysis_v0.json，阶段二后续步骤会失败，先手动跑一次 run_evidence_analysis_v0.py")
        return

    print("\n=== 阶段二：证据复核演示链（同步题库，不重跑真实 LLM 调用） ===")
    for step in _STAGE2_STEPS:
        _run_step(step)

    print("\n=== 完成 ===")


if __name__ == "__main__":
    main()
