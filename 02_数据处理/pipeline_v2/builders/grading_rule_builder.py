"""
builders/grading_rule_builder.py
===================================
GradingRuleBuilder

从 scoring_rule_table 类型的 NormalizedTable 构建评分等级阈值规则 section。
解析逻辑复用 utils/grading_rules.py（Stage 7 兜底回退用的也是同一份实现，
避免两处各写一份悄悄分叉）。
"""

from __future__ import annotations

import logging

from contracts import AnnotatedTable, NormalizedTable, SectionType, GenericSection
from utils.grading_rules import extract_grading_rules_from_table

logger = logging.getLogger(__name__)


class GradingRuleBuilder:

    def __init__(self, document_id: str, section_id: str):
        self._doc_id = document_id
        self._section_id = section_id

    def build(
        self,
        annotated_tables: list[AnnotatedTable],
        normalized_tables: list[NormalizedTable],
    ) -> GenericSection:
        rules: list[dict] = []
        for nt in normalized_tables:
            if nt.semantic_role != "scoring_rule_table":
                continue
            rules.extend(extract_grading_rules_from_table(nt))
        rules.sort(key=lambda rule: int(rule.get("level", 9999)))

        logger.info(
            "[GradingRuleBuilder] %s: %d 条评分等级阈值规则",
            self._doc_id, len(rules),
        )

        return GenericSection(
            section_id=self._section_id,
            section_type=SectionType.GRADING_RULE_TABLE,
            raw_data={"grading_rules": rules},
        )
