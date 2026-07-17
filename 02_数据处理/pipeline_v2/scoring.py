"""
scoring.py
============
score_assessment(scoring_spec, questionnaire, answers) -> ScoreResult

前端"提交答卷"闭环的核心计算函数：拿 Stage 9 产出的 scoring_spec +
Stage 8 产出的 questionnaire（题目选项来源）+ 用户作答，算出结果。
不碰 canonical model / normalized_tables，纯函数，便于 FastAPI 直接调用
和单测。

计分口径（用户确认，2026-07-06）：
  - single_choice：foundation item 带 option_scores（与 options 等长、
    每项是该选项的得分比例 0~1）时直接用 option_scores[答案序号]；
    否则选项天然有序，用 序号/(选项数-1) 线性归一化为得分比例。
  - multi_choice：同样优先用 option_scores，命中的选项分值求和（封顶
    1.0）；否则用"已选有效选项数 / 全部有效选项数"的覆盖比例；
    "无/不适用"类互斥选项选中即为0分，且不能与其他选项共选。
  注：当前 6 份已产出文档的原文里都没有可提取的"选项对应分值"数据，
  Stage 4/7/9 均未产出 option_scores 字段，所以这条分支目前没有真实
  生产者——是为将来文档/前端编辑注入显式分值预留的读取通道，不影响
  现有任何文档的计分结果（回归测试覆盖）。长度跟 options 对不上时视为
  未配置，直接回退默认公式；长度对上但数值不是 0~1 范围内的合法数字，
  会被 _validate_option_scores() 拦下，不会算出负分/超额分（见
  code review 2026-07-06 第二轮发现 #4）。
  - scenario（业务场景等级）：不用平均分，用"最高满足等级"口径——
    从高到低找一个等级 L，同时满足 foundation_score 达标、
    (等级>=L 的场景数量) 达标、(等级>=L 的约束场景数量) 达标，取满足的
    最高 L。

文档没有official评分公式时（scoring_spec.mode == "diagnostic" 或
publishable == False，对应 AssessmentPolicy.prohibited_inference），
不允许臆造聚合分数/等级——只做题目级校验并原样透传作答，不产出
foundation_score / achieved_level。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

_NONE_OPTION_TEXT = "无"


@dataclass
class ScoreResult:
    success: bool
    mode: str
    validation_errors: list[str] = field(default_factory=list)
    foundation_score: float | None = None
    foundation_max: float | None = None
    question_scores: dict[str, float] = field(default_factory=dict)
    scenario_answers: dict[str, int] = field(default_factory=dict)
    scenario_level_counts: dict[int, int] = field(default_factory=dict)
    scenario_constraint_level_counts: dict[int, int] = field(default_factory=dict)
    achieved_level: int | None = None
    achieved_level_label: str | None = None
    grading_rule_evaluations: list[dict[str, Any]] = field(default_factory=list)


def score_assessment(
    scoring_spec: dict[str, Any],
    questionnaire: dict[str, Any],
    answers: dict[str, Any],
) -> ScoreResult:
    mode = str(scoring_spec.get("mode") or "diagnostic")
    publishable = bool(scoring_spec.get("publishable"))

    foundation_block = scoring_spec.get("foundation_scoring") or {}
    scenario_block = scoring_spec.get("scenario_scoring") or {}
    foundation_items = list(foundation_block.get("items") or [])
    scenario_items = list(scenario_block.get("items") or [])
    grading_rules = list(scenario_block.get("grading_rules") or [])

    question_options = _collect_question_options(questionnaire)

    errors = _validate_option_scores(foundation_items, question_options)
    errors += _validate_answers(foundation_items, scenario_items, question_options, answers)
    if errors:
        return ScoreResult(success=False, mode=mode, validation_errors=errors)

    scenario_answers = {
        str(item["question_id"]): _to_int(answers[str(item["question_id"])])
        for item in scenario_items
    }

    if mode != "normative" or not publishable:
        # 文档没有官方评分公式：只回显题目级作答，不臆造聚合分数/等级。
        return ScoreResult(success=True, mode=mode, scenario_answers=scenario_answers)

    foundation_active = foundation_block.get("activation_state") == "active"
    scenario_active = scenario_block.get("activation_state") == "active"

    question_scores: dict[str, float] = {}
    foundation_score: float | None = None
    if foundation_active and foundation_items:
        foundation_score = 0.0
        for item in foundation_items:
            qid = str(item["question_id"])
            options = question_options.get(qid, [])
            ratio = _score_ratio(item, answers[qid], options)
            earned = float(item.get("effective_weight", 0.0)) * ratio
            question_scores[qid] = round(earned, 4)
            foundation_score += earned
        foundation_score = round(foundation_score, 4)

    level_counts: dict[int, int] = {}
    constraint_level_counts: dict[int, int] = {}
    evaluations: list[dict[str, Any]] = []
    achieved_level: int | None = None
    achieved_label: str | None = None

    if scenario_active and scenario_items and grading_rules:
        constraint_qids = {
            str(item["question_id"]) for item in scenario_items if item.get("constraint")
        }
        max_level = max((int(item.get("level_count", 0)) for item in scenario_items), default=0)
        level_counts = {
            level: sum(1 for lv in scenario_answers.values() if lv >= level)
            for level in range(1, max_level + 1)
        }
        constraint_level_counts = {
            level: sum(
                1 for qid, lv in scenario_answers.items()
                if qid in constraint_qids and lv >= level
            )
            for level in range(1, max_level + 1)
        }

        achieved_level = 0
        for rule in sorted(grading_rules, key=lambda r: int(r.get("level", 0))):
            level = int(rule.get("scenario_level_min", rule.get("level", 0)))
            satisfied = (
                foundation_score is not None
                and foundation_score >= float(rule.get("foundation_score_min", 0.0))
                and level_counts.get(level, 0) >= int(rule.get("min_scenarios", 0))
                and constraint_level_counts.get(level, 0) >= int(rule.get("min_constraint_scenarios", 0))
            )
            evaluations.append({
                "level": rule.get("level"),
                "level_label": rule.get("level_label"),
                "satisfied": satisfied,
                "foundation_score_min": rule.get("foundation_score_min"),
                "scenario_count": level_counts.get(level, 0),
                "min_scenarios": rule.get("min_scenarios"),
                "constraint_scenario_count": constraint_level_counts.get(level, 0),
                "min_constraint_scenarios": rule.get("min_constraint_scenarios"),
            })
            if satisfied:
                achieved_level = int(rule.get("level", 0))
                achieved_label = rule.get("level_label")

    return ScoreResult(
        success=True,
        mode=mode,
        foundation_score=foundation_score,
        foundation_max=float(foundation_block.get("total_weight", 0.0)) if foundation_items else None,
        question_scores=question_scores,
        scenario_answers=scenario_answers,
        scenario_level_counts=level_counts,
        scenario_constraint_level_counts=constraint_level_counts,
        achieved_level=achieved_level,
        achieved_level_label=achieved_label,
        grading_rule_evaluations=evaluations,
    )


def _collect_question_options(questionnaire: dict[str, Any]) -> dict[str, list[str]]:
    options_by_id: dict[str, list[str]] = {}
    for section in questionnaire.values():
        if not isinstance(section, dict):
            continue
        for item in section.get("items") or []:
            item_id = item.get("id")
            if item_id:
                options_by_id[str(item_id)] = list(item.get("options") or [])
    return options_by_id


def _is_none_option(option_text: str) -> bool:
    return str(option_text or "").strip() == _NONE_OPTION_TEXT


def _is_int_like(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return value.is_integer()
    return False


def _to_int(value: Any) -> int:
    return int(value)


def _score_ratio(item: dict[str, Any], answer: Any, options: list[str]) -> float:
    response_type = str(item.get("response_type", ""))
    option_scores = item.get("option_scores")
    has_explicit_scores = (
        isinstance(option_scores, (list, tuple))
        and len(option_scores) == len(options)
        and len(options) > 0
    )

    if response_type == "multi_choice":
        selected = set(_to_int(i) for i in answer)
        if has_explicit_scores:
            return min(1.0, sum(float(option_scores[i]) for i in selected if 0 <= i < len(option_scores)))
        valid_indices = [i for i, opt in enumerate(options) if not _is_none_option(opt)]
        if not valid_indices:
            return 0.0
        selected_valid = selected & set(valid_indices)
        return len(selected_valid) / len(valid_indices)

    # single_choice（默认）
    index = _to_int(answer)
    if has_explicit_scores:
        return float(option_scores[index])
    if len(options) <= 1:
        return 1.0
    return index / (len(options) - 1)


def _validate_option_scores(
    foundation_items: list[dict[str, Any]],
    question_options: dict[str, list[str]],
) -> list[str]:
    """校验 scoring_spec 里 option_scores 字段本身的数值合法性——这是
    服务端数据完整性问题，不是用户作答错误（区别于 _validate_answers）。

    长度跟 options 对不上时视为"未配置"，交给 _score_ratio 回退默认
    公式（跟现有策略一致，不算错误）；长度对上但里面混了非 0~1 的数值
    才报错——不然后面 _score_ratio 会直接用这个值去乘 effective_weight，
    要么抛异常（非数值），要么算出负分/超过题目权重的分数（越界数值）。
    """
    errors: list[str] = []
    for item in foundation_items:
        qid = str(item["question_id"])
        option_scores = item.get("option_scores")
        if not isinstance(option_scores, (list, tuple)):
            continue
        options = question_options.get(qid, [])
        if len(option_scores) != len(options):
            continue
        for i, value in enumerate(option_scores):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                errors.append(f"题目 {qid} 的 option_scores[{i}] 不是数值: {value!r}")
                continue
            if not (0.0 <= float(value) <= 1.0):
                errors.append(f"题目 {qid} 的 option_scores[{i}] 超出 0~1 范围: {value!r}")
    return errors


def _validate_answers(
    foundation_items: list[dict[str, Any]],
    scenario_items: list[dict[str, Any]],
    question_options: dict[str, list[str]],
    answers: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    known_ids = {str(item["question_id"]) for item in foundation_items}
    known_ids |= {str(item["question_id"]) for item in scenario_items}

    for qid in answers:
        if str(qid) not in known_ids:
            errors.append(f"未知题目 ID: {qid}")

    for item in foundation_items:
        qid = str(item["question_id"])
        if qid not in answers:
            errors.append(f"缺少题目 {qid} 的作答")
            continue
        answer = answers[qid]
        options = question_options.get(qid, [])
        response_type = str(item.get("response_type", ""))
        if response_type == "multi_choice":
            if not isinstance(answer, (list, tuple)):
                errors.append(f"题目 {qid} 应为多选（列表），实际: {answer!r}")
                continue
            indices = list(answer)
            if len(set(indices)) != len(indices):
                errors.append(f"题目 {qid} 的作答包含重复选项")
            invalid = [
                i for i in indices
                if not _is_int_like(i) or not (0 <= _to_int(i) < len(options))
            ]
            if invalid:
                errors.append(f"题目 {qid} 的选项序号越界: {invalid}")
                continue
            none_indices = [
                i for i in indices
                if _is_int_like(i) and _is_none_option(options[_to_int(i)])
            ]
            if none_indices and len(indices) > 1:
                errors.append(f"题目 {qid} 选择了\"无\"类选项时不能同时选择其他选项")
        else:
            if not _is_int_like(answer):
                errors.append(f"题目 {qid} 应为单选（整数序号），实际: {answer!r}")
                continue
            if not (0 <= _to_int(answer) < len(options)):
                errors.append(f"题目 {qid} 的选项序号越界: {answer}")

    for item in scenario_items:
        qid = str(item["question_id"])
        if qid not in answers:
            errors.append(f"缺少场景题 {qid} 的作答")
            continue
        answer = answers[qid]
        level_count = int(item.get("level_count", 0))
        if not _is_int_like(answer):
            errors.append(f"场景题 {qid} 应为整数等级，实际: {answer!r}")
            continue
        if not (0 <= _to_int(answer) <= level_count):
            errors.append(f"场景题 {qid} 的等级越界（0~{level_count}）: {answer}")

    return errors
