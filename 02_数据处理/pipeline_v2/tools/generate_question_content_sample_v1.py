"""
tools/generate_question_content_sample_v1.py
=================================================
question_bank v1 的内容生成能力验证——**真实调用 LLM**，对 3 道真实题目
生成 `parsed_requirement_text`/`question_text`/按题定制的 `option_
descriptions`（含 `judgement_points`），不是手工编造的样例。

只对 3 道题做，不是对全部 534 题批量生成：这一步是"先验证质量，再决定
要不要批量做"，跟今天全程贯彻的原则一致（Task #51-C 的 LLM 方向判断也是
先小范围真实验证，发现第一版不行才改 prompt，而不是一次性对全部数据
跑一遍再看结果）。

选的 3 道题：
- ORG-01-L1-001（职责）、ORG-01-L1-002（人员配备）——用户自己手写过完整
  示例的两道题，生成结果可以直接跟用户的手写版本对比，检验风格是否贴近。
- TECH-03-L1-001（信息安全意识）——用户没写过示例的题，检验 prompt 泛化
  到没见过的主题时质量如何，不是只能背用户给的例子。

prompt 里把用户手写的 ORG-01-L1-001/002 两个示例当 few-shot 放进去，
风格对齐用户自己定的标准（"必须具体写本题的对象和行动，不能写'各方面
均做得很好'这种空话"）。

用法：`python tools/generate_question_content_sample_v1.py`
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PIPELINE_ROOT.parent.parent
OUTPUT_ALL = PIPELINE_ROOT / "output_all"
sys.path.insert(0, str(PIPELINE_ROOT))
sys.path.insert(0, str(REPO_ROOT))

import config  # noqa: E402
from utils.llm_client import LLMClient  # noqa: E402

DEMO_QUESTION_IDS = ["ORG-01-L1-001", "ORG-01-L1-002", "TECH-03-L1-001"]

_FEW_SHOT_EXAMPLES = """示例 1：
标准原文：应在重点部门或领域，明确主要人员的数字化转型职责
生成结果：
{
  "parsed_requirement_text": "组织需要在重点部门或业务领域，明确承担数字化转型工作的主要人员及其职责。",
  "question_text": "贵公司是否已在重点部门或业务领域，明确主要人员承担的数字化转型职责？",
  "option_descriptions": {
    "FULLY_MET": {
      "description": "已在所有重点部门或业务领域明确相关责任人员及其数字化转型职责，职责边界清晰，形成正式文件或记录，并已实际执行。",
      "judgement_points": ["覆盖所有重点部门或业务领域", "明确具体责任人员", "明确数字化转型职责", "职责边界清晰", "存在正式文件或记录", "相关职责已实际执行"]
    },
    "MOSTLY_MET": {
      "description": "已在大多数重点部门或业务领域明确相关责任人员及职责，但仍有少数部门未覆盖，或部分职责边界、执行记录不够完整。",
      "judgement_points": ["已覆盖大多数重点部门或业务领域", "主要责任人员和职责已经明确", "存在少量未覆盖部门", "部分职责边界或执行记录不完整"]
    },
    "PARTIALLY_MET": {
      "description": "仅在少数部门、业务领域或个别岗位明确数字化转型职责，覆盖范围有限，职责体系不完整，或相关安排尚未得到有效执行。",
      "judgement_points": ["仅覆盖少数部门或岗位", "职责内容不完整", "尚未形成统一职责体系", "实际执行效果有限"]
    },
    "NOT_MET": {
      "description": "尚未明确重点部门或业务领域相关人员的数字化转型职责，或仅有临时、口头安排，无法提供有效文件、记录或执行证明。",
      "judgement_points": ["未明确责任人员", "未明确数字化转型职责", "仅存在临时或口头安排", "无有效证明材料"]
    }
  }
}

示例 2：
标准原文：应针对数字化转型需求，配备必要的人员
生成结果：
{
  "parsed_requirement_text": "组织需要根据数字化转型实际需求，配置相应数量和类型的人员。",
  "question_text": "贵公司是否已根据数字化转型的实际需求，配备数量、岗位和能力适当的相关人员？",
  "option_descriptions": {
    "FULLY_MET": {
      "description": "已系统识别数字化转型人员需求，并按照需求配备了数量、岗位和专业能力均适当的人员，能够充分支撑当前数字化转型工作。",
      "judgement_points": ["系统识别人员需求", "人员数量适当", "岗位设置匹配", "专业能力满足需要", "能够支撑实际工作"]
    },
    "MOSTLY_MET": {
      "description": "已识别主要人员需求并基本完成配置，能够支撑大部分数字化转型工作，但在个别岗位、人员数量或专业能力方面仍有不足。",
      "judgement_points": ["已识别主要人员需求", "基本完成配置", "个别岗位或能力有不足"]
    },
    "PARTIALLY_MET": {
      "description": "已配置部分相关人员，但缺少系统的人员需求分析，人员数量、岗位设置或能力结构尚不能有效满足数字化转型需要。",
      "judgement_points": ["缺少系统需求分析", "人员配置不完整", "能力结构不满足需要"]
    },
    "NOT_MET": {
      "description": "尚未根据数字化转型需求配置相关人员，或现有人员安排与数字化转型工作需求明显不匹配。",
      "judgement_points": ["未根据需求配置人员", "人员安排与需求不匹配"]
    }
  }
}"""


def _build_prompt(source_text: str, domain_name: str, subdomain_name: str, maturity_level: int) -> tuple[str, str]:
    system = (
        "你是企业数字化转型成熟度评估的题目生成助手。给你一条国标原文条款，"
        "你要生成三样东西：\n"
        "1. parsed_requirement_text：把标准原文改写成更清楚的结构化表述，"
        "不改变原意，只是让人更容易看懂标准在要求什么。\n"
        "2. question_text：改写成面向企业的问句，用\"贵公司是否已……\"这种"
        "第二人称提问方式，不能直接照抄标准原文当问题。\n"
        "3. option_descriptions：针对这道题本身，给 FULLY_MET/MOSTLY_MET/"
        "PARTIALLY_MET/NOT_MET 四档各写一段具体描述和 3-6 条判断要点"
        "（judgement_points）。\n\n"
        "写选项描述的硬性要求：\n"
        "- 必须围绕这道题具体的对象、范围和行动展开，不能写\"各方面均做得"
        "很好\"这种空泛套话。\n"
        "- FULLY_MET：覆盖范围完整、机制或成果已经形成、有实际执行证据。\n"
        "- MOSTLY_MET：主要要求已落实、大部分范围已覆盖，只有局部缺口。\n"
        "- PARTIALLY_MET：只落实部分要求，覆盖范围有限，机制不完整。\n"
        "- NOT_MET：基本未落实，没有有效机制或成果，缺乏证据。\n"
        "- 四档的分值比例（1.0/0.8/0.5/0.0）已经固定，你不需要输出分值，"
        "只写文字描述和判断要点。\n\n"
        f"下面两个是已经审核过、风格达标的示例，照着这个具体程度和语言风格写：\n\n{_FEW_SHOT_EXAMPLES}\n\n"
        "只返回 JSON，不要输出任何其他文字。"
    )
    user = json.dumps(
        {
            "source_text": source_text,
            "domain_name": domain_name,
            "subdomain_name": subdomain_name,
            "maturity_level": maturity_level,
            "response_format": {
                "parsed_requirement_text": "string",
                "question_text": "string",
                "option_descriptions": {
                    "FULLY_MET": {"description": "string", "judgement_points": ["string"]},
                    "MOSTLY_MET": {"description": "string", "judgement_points": ["string"]},
                    "PARTIALLY_MET": {"description": "string", "judgement_points": ["string"]},
                    "NOT_MET": {"description": "string", "judgement_points": ["string"]},
                },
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
    required_keys = {"parsed_requirement_text", "question_text", "option_descriptions"}
    if not required_keys.issubset(data.keys()):
        return None
    option_keys = {"FULLY_MET", "MOSTLY_MET", "PARTIALLY_MET", "NOT_MET"}
    if not option_keys.issubset((data.get("option_descriptions") or {}).keys()):
        return None
    return data


def main() -> None:
    paper = json.loads((OUTPUT_ALL / "paper_v0.json").read_text(encoding="utf-8"))
    question_by_id = {q["question_id"]: q for q in paper["questions"]}

    client = LLMClient(api_key=config.LLM_API_KEY, base_url=config.LLM_BASE_URL, model=config.LLM_MODEL)

    results = {}
    for qid in DEMO_QUESTION_IDS:
        q = question_by_id[qid]
        system, user = _build_prompt(
            q["source"]["source_text"], q["domain_name"], q["subdomain_name"], q["maturity_level"]
        )
        raw = client.call(system, user, expect_json=True)
        parsed = _parse_response(raw)
        results[qid] = {
            "source_text": q["source"]["source_text"],
            "generated": parsed,
            "parse_failed": parsed is None,
        }
        status = "OK" if parsed else "PARSE_FAILED"
        print(f"{qid}: {status}")

    out_path = OUTPUT_ALL / "question_content_sample_v1.json"
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved {out_path}")


if __name__ == "__main__":
    main()
