"""
tools/build_sample_assessment_v0.py
=======================================
证据复核架构 v0 的示例数据生成脚本——产出 `assessment_v0.json`（企业初次
作答）+ `evidence_package_v0.json`（示例证明材料包，含一份手写的样例文档
全文，供下一步真实调用 LLM 解析用）。

**明确标注为合成示例数据**（`data_type: "synthetic_demo"`），不是真实企业
的真实作答——目的是"先跑通生成一版最终大JSON"这条链路本身，不是产出一份
可以拿去用的真实评估报告。目前没有真实企业用户、也没有真实上传的证明
材料，硬造一份"看起来很真实"但其实是编的材料反而会误导人，所以数据形态
上刻意保持简单、可辨认是示例。

初次作答对 paper_v0.json 全部 534 题给出答案（默认"全部满足"，模拟一个
整体做得不错的企业），但故意在"组织建设"（ORG-01）这个子域下，跟示例
证明材料的真实内容留出差距——制度文件能证明"机制已建立"，但证明不了
"持续有效执行"，这样下一步真实调 LLM 解析这份材料时，能产出真实、有意义
的"证据不足以支持满分答案"判断，而不是全篇都对得上、review_queue 永远
空的没意义演示。

2026-07-13 尊重质量闸门（用户明确要求的第 6 步）：企业照样能对全部 534 题
作答（不知道内部哪些题被闸门拦了），但正式计分范围只用
`formal_use_eligibility == "allowed"` 的题——权重分配（能力域/子域满分）
只按这部分题的数量算，`blocked`/`pending_review` 的题 `max_score` 恒为 0，
不管选了哪个选项，得分都是 0，不会稀释、也不会拉低其他题的权重。等这些
题真正被人工确认转成 allowed，才重新纳入权重分配——这是防止未确认内容
悄悄影响正式分数的最后一道闸。

用法：`python tools/build_sample_assessment_v0.py`
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"

import sys
sys.path.insert(0, str(PIPELINE_ROOT))
from evidence_review.weight_allocation import allocate_scores, score_ratio_for_option  # noqa: E402

ASSESSMENT_ID = "ASSESS-DEMO-2026-001"
PAPER_ID = "GBT43439_2023_paper_v0"

# 示例证明材料全文——手写的、贴近真实制度文件风格的样例，不是真实企业文件。
# 内容故意只覆盖组织建设子域的一部分要求（能证明"机制已建立"），供下一步
# 真实调用 LLM 抽取证据、判断支持程度、生成复核队列用。
SAMPLE_EVIDENCE_DOCUMENT_TEXT = """数字化转型组织管理办法（试行）

第三章 组织职责

第八条 公司成立数字化转型领导小组，由总经理担任组长，分管副总经理担任
副组长，数字化管理部承担日常统筹职责。各业务部门（生产、销售、采购、
人力资源）设立数字化联络人，负责本部门数字化转型需求收集和执行配合。

第九条 数字化管理部负责统筹协调公司数字化转型相关工作，制定年度数字化
转型工作计划，组织开展数字化转型相关培训。

第十条 各部门数字化联络人每季度向数字化管理部报送本部门数字化转型进展
情况。数字化管理部每半年向数字化转型领导小组汇报一次整体推进情况。

（本办法于2025年1月1日发布，尚在试行阶段，暂无历次执行记录归档；数字化
联络人培训暂未系统性开展，目前仅在制度发布时组织过一次宣贯会议。）
"""


def _synthetic_initial_answers(paper: dict) -> list[dict]:
    """演示用的合成初次作答——ORG-01 子域刻意留出跟示例证明材料的差距，
    其余子域默认全部满足。"""
    now = datetime.datetime(2026, 7, 13, 10, 30, 0).astimezone().isoformat()
    answers = []
    for q in paper["questions"]:
        option_code = "FULLY_MET"
        comment = ""
        if q["subdomain_id"] == "ORG-01":
            option_code = "FULLY_MET"
            comment = "已设置数字化转型领导小组和联络人机制，相关职责已明确。"
        answers.append({
            "question_id": q["question_id"],
            "selected_option_code": option_code,
            "respondent_comment": comment,
            "answered_by": "DEMO-USER-001",
            "answered_at": now,
        })
    return answers


def build_assessment(paper: dict) -> dict:
    # 权重分配只用 formal_use_eligibility=="allowed" 的题——blocked/
    # pending_review 的题不参与能力域/子域满分计算，不稀释其他题的权重。
    eligible_questions = [q for q in paper["questions"] if q["formal_use_eligibility"] == "allowed"]
    structure = {"domains": {}}
    for domain in _group_by_domain(eligible_questions):
        structure["domains"][domain["domain_id"]] = {
            "subdomains": domain["subdomain_question_counts"]
        }
    allocation = allocate_scores(structure, total=100.0)

    answers = _synthetic_initial_answers(paper)
    question_by_id = {q["question_id"]: q for q in paper["questions"]}

    scored_answers = []
    total_score = 0.0
    for ans in answers:
        q = question_by_id[ans["question_id"]]
        if q["formal_use_eligibility"] != "allowed":
            # 企业照样能答，但没通过质量闸门的题不计入正式分数——不管选
            # 哪个选项，得分都是 0，直到人工确认转成 allowed 才重新计分。
            max_score = 0.0
        else:
            max_score = allocation["question_scores_per_subdomain"][q["subdomain_id"]]
        ratio = score_ratio_for_option(ans["selected_option_code"])
        score = max_score * ratio
        total_score += score
        scored_answers.append({
            **ans,
            "max_score": round(max_score, 4),
            "score_ratio": ratio,
            "initial_score": round(score, 4),
            "formal_use_eligibility": q["formal_use_eligibility"],
        })

    return {
        "meta": {
            "artifact_type": "assessment",
            "version": "v0",
            "data_type": "synthetic_demo",
            "note": "合成演示数据，不是真实企业作答，仅用于验证证据复核链路能否跑通。",
        },
        "assessment_id": ASSESSMENT_ID,
        "paper_id": PAPER_ID,
        "paper_version": "v0",
        "organization": {
            "organization_id": "DEMO-ORG-001",
            "organization_name": "示例企业（演示数据）",
        },
        "assessment_status": "initial_answer_completed",
        "initial_answers": scored_answers,
        "initial_result": {
            "total_score": round(total_score, 2),
            "maturity_level": _maturity_level_for_score(total_score),
        },
        "_weight_allocation": allocation,
    }


def _group_by_domain(questions: list[dict]) -> list[dict]:
    by_domain: dict[str, dict[str, int]] = {}
    order: list[str] = []
    for q in questions:
        if q["domain_id"] not in by_domain:
            by_domain[q["domain_id"]] = {}
            order.append(q["domain_id"])
        by_domain[q["domain_id"]].setdefault(q["subdomain_id"], 0)
        by_domain[q["domain_id"]][q["subdomain_id"]] += 1
    return [
        {"domain_id": d, "subdomain_question_counts": by_domain[d]}
        for d in order
    ]


def _maturity_level_for_score(score: float) -> int:
    # 会议纪要第一节的百分制区间表
    if score >= 96:
        return 5
    if score >= 76:
        return 4
    if score >= 56:
        return 3
    if score >= 36:
        return 2
    return 1


def build_evidence_package() -> dict:
    return {
        "meta": {
            "artifact_type": "evidence_package",
            "version": "v0",
            "data_type": "synthetic_demo",
            "note": "示例证明材料，手写文本，不是真实企业上传的文件。",
        },
        "evidence_package_id": "EVD-PKG-DEMO-2026-001",
        "assessment_id": ASSESSMENT_ID,
        "upload_mode": "batch_after_answering",
        "uploaded_by": "DEMO-USER-001",
        "uploaded_at": datetime.datetime(2026, 7, 13, 11, 0, 0).astimezone().isoformat(),
        "files": [
            {
                "file_id": "FILE-DEMO-001",
                "file_name": "数字化转型组织管理办法（试行）.txt",
                "file_type": "text/plain",
                "file_size": len(SAMPLE_EVIDENCE_DOCUMENT_TEXT.encode("utf-8")),
                "document_category": "制度文件",
                "parse_status": "pending",
                "full_text": SAMPLE_EVIDENCE_DOCUMENT_TEXT,
                "metadata": {
                    "document_title": "数字化转型组织管理办法（试行）",
                    "document_date": "2025-01-01",
                    "issuing_department": "数字化管理部",
                    "version": "试行",
                },
            }
        ],
    }


def main() -> None:
    paper = json.loads((OUTPUT_ALL / "paper_v0.json").read_text(encoding="utf-8"))
    assessment = build_assessment(paper)
    evidence_package = build_evidence_package()

    (OUTPUT_ALL / "assessment_v0.json").write_text(
        json.dumps(assessment, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUTPUT_ALL / "evidence_package_v0.json").write_text(
        json.dumps(evidence_package, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    excluded = sum(1 for a in assessment["initial_answers"] if a["formal_use_eligibility"] != "allowed")
    print(f"assessment total_score={assessment['initial_result']['total_score']} "
          f"maturity_level={assessment['initial_result']['maturity_level']}")
    print(f"answers count: {len(assessment['initial_answers'])} "
          f"(excluded from scoring: {excluded})")
    print("saved output_all/assessment_v0.json, output_all/evidence_package_v0.json")


if __name__ == "__main__":
    main()
