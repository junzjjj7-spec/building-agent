"""
utils/grading_rules.py
========================
从 scoring_rule_table（等级阈值表，如 SME"一级(初始级) ≥20分 ...不少于6个
应用场景(其中不少于3个约束性场景)等级需达到一级"）提取评分等级阈值规则。

跨 Stage 4（GradingRuleBuilder，构建时持久化进 canonical model）和
Stage 7（stage7_blueprint_builder，离开 canonical model 时的兜底回退）
共用同一份实现，避免两处各写一份悄悄分叉。
"""

from __future__ import annotations

import re
from typing import Any

_LEVEL_TOKEN_RE = re.compile(r"([一二三四五六七八九十]|\d+)\s*级")
_SCORE_MIN_RE = re.compile(r"(?:≥|>=|不少于|不低于|大于等于)?\s*(\d+(?:\.\d+)?)\s*分")
_MIN_SCENARIOS_RE = re.compile(r"不少于\s*(\d+)\s*个\s*(?:应用)?场景")
_MIN_CONSTRAINT_SCENARIOS_RE = re.compile(r"不少于\s*(\d+)\s*个\s*约束性?场景")
_SCENARIO_LEVEL_RE = re.compile(r"达到\s*([一二三四五六七八九十]|\d+)\s*级")

_CHINESE_NUMBERS = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}


def _number_value(raw: str) -> int | None:
    token = str(raw or "").strip()
    if token.isdigit():
        return int(token)
    return _CHINESE_NUMBERS.get(token)


def _level_label_text(cell_texts: list[str]) -> str:
    for text in cell_texts:
        cleaned = str(text or "").strip()
        if _LEVEL_TOKEN_RE.search(cleaned):
            return cleaned
    return str(cell_texts[0] if cell_texts else "").strip()


def _level_number(text: str) -> int | None:
    match = _LEVEL_TOKEN_RE.search(str(text or ""))
    if not match:
        return None
    return _number_value(match.group(1))


def _foundation_score_min(cell_texts: list[str]) -> float | None:
    for text in cell_texts:
        if "场景" in str(text or ""):
            continue
        match = _SCORE_MIN_RE.search(str(text or ""))
        if match:
            return float(match.group(1))
    return None


def _scenario_rule_text(cell_texts: list[str]) -> str:
    for text in cell_texts:
        cleaned = str(text or "").strip()
        if "场景" in cleaned and ("不少于" in cleaned or "约束" in cleaned or "达到" in cleaned):
            return cleaned
    return ""


def _min_scenarios(text: str) -> int | None:
    match = _MIN_SCENARIOS_RE.search(str(text or ""))
    return int(match.group(1)) if match else None


def _min_constraint_scenarios(text: str) -> int | None:
    match = _MIN_CONSTRAINT_SCENARIOS_RE.search(str(text or ""))
    return int(match.group(1)) if match else None


def _scenario_level_min(text: str) -> int | None:
    match = _SCENARIO_LEVEL_RE.search(str(text or ""))
    if not match:
        return None
    return _number_value(match.group(1))


def grading_rule_from_cell_texts(
    cell_texts: list[str],
    source_ref: dict[str, Any],
) -> dict[str, Any] | None:
    """从一行的全部单元格文本里解析一条评分等级阈值规则；解析不出必需
    字段时返回 None（不是"猜一个凑合的"，缺字段就整行不算数）。"""
    level_label = _level_label_text(cell_texts)
    level = _level_number(level_label)
    score_min = _foundation_score_min(cell_texts)
    scenario_text = _scenario_rule_text(cell_texts)
    min_scenarios = _min_scenarios(scenario_text)
    min_constraint_scenarios = _min_constraint_scenarios(scenario_text)
    scenario_level_min = _scenario_level_min(scenario_text) or level

    if (
        level is None
        or score_min is None
        or scenario_level_min is None
        or min_scenarios is None
        or min_constraint_scenarios is None
    ):
        return None

    return {
        "level": level,
        "level_label": level_label,
        "foundation_score_min": score_min,
        "scenario_level_min": scenario_level_min,
        "min_scenarios": min_scenarios,
        "min_constraint_scenarios": min_constraint_scenarios,
        "source_ref": source_ref,
    }


def extract_grading_rules_from_table(table: Any) -> list[dict[str, Any]]:
    """从一张已识别为 scoring_rule_table 的 normalized table 里提取全部
    评分等级阈值规则，按 level 升序排列。"""
    rules: list[dict[str, Any]] = []
    for row in getattr(table, "rows", []) or []:
        cell_texts = [
            _cell_text(row, getattr(column, "column_id", ""))
            for column in getattr(table, "columns", []) or []
        ]
        rule = grading_rule_from_cell_texts(
            cell_texts,
            source_ref={
                "source_table_id": getattr(table, "source_table_id", ""),
                "row_index": getattr(row, "source_row_index", -1),
            },
        )
        if rule:
            rules.append(rule)
    rules.sort(key=lambda rule: int(rule.get("level", 9999)))
    return rules


def _cell_text(row: Any, column_id: str) -> str:
    cell = (getattr(row, "cells", {}) or {}).get(column_id)
    if cell is None:
        return ""
    return str(getattr(cell, "raw_value", cell) or "").strip()
