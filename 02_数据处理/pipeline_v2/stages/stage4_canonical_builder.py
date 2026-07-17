"""
stages/stage4_canonical_builder.py
=====================================
Stage 4：CanonicalSourceModelBuilder

输入：
  - annotated_tables: list[AnnotatedTable]
  - annotated_blocks: list[AnnotatedContentBlock]
  - normalized_tables: list[NormalizedTable]
  - understanding: DocumentUnderstanding

输出：CanonicalSourceModel

职责
----
- 按 section_build_plans 分派 Builder 插件
- 每个 Builder 负责一种 section_type
- 最终组装成 CanonicalSourceModel
- 不做转置、不生成题目、不推断权重

禁止
----
- 不把 LLM 生成内容混入 original_text
- 不推断权重或评分公式
- 不生成"评价域优先"转置副本
"""

from __future__ import annotations

import logging

from contracts import (
    AnnotatedTable, AnnotatedContentBlock, NormalizedTable,
    CanonicalSourceModel, AssessmentPolicy, GenerationPolicy,
    ExtractionQuality, NormalizationStatus, SectionType,
)
from contracts.document_understanding import DocumentUnderstanding, SectionBuildPlan
from builders.stage_first_hierarchy_builder import StageFirstHierarchyBuilder
from builders.coordinate_records_builder import CoordinateRecordsBuilder
from builders.scenario_matrix_builder import ScenarioMatrixBuilder
from builders.weighted_indicator_builder import WeightedIndicatorBuilder
from builders.domain_first_hierarchy_builder import DomainFirstHierarchyBuilder
from builders.process_item_text_builder import ProcessItemTextBuilder
from builders.grading_rule_builder import GradingRuleBuilder
from builders.management_requirements_text_builder import (
    ManagementRequirementsTextBuilder,
)

logger = logging.getLogger(__name__)

# ── Builder 注册表（section_type → Builder 类）────────────────────────────────
_BUILDER_REGISTRY: dict[str, type] = {
    SectionType.STAGE_FIRST_HIERARCHY.value:    StageFirstHierarchyBuilder,
    SectionType.COORDINATE_RECORDS.value:       CoordinateRecordsBuilder,
    SectionType.SCENARIO_MATRIX.value:          ScenarioMatrixBuilder,
    SectionType.WEIGHTED_INDICATOR_TREE.value:  WeightedIndicatorBuilder,
    SectionType.DOMAIN_FIRST_HIERARCHY.value:   DomainFirstHierarchyBuilder,
    SectionType.PROCESS_ITEM_LIST.value:        DomainFirstHierarchyBuilder,   # 同模式复用
    SectionType.MANAGEMENT_REQUIREMENTS.value:  ManagementRequirementsTextBuilder,
    SectionType.GRADING_RULE_TABLE.value:       GradingRuleBuilder,
}


class CanonicalSourceModelBuilder:
    """Stage 4 实现。"""

    def build(
        self,
        annotated_tables: list[AnnotatedTable],
        annotated_blocks: list[AnnotatedContentBlock],
        normalized_tables: list[NormalizedTable],
        understanding: DocumentUnderstanding,
        text_criteria: list | None = None,
    ) -> CanonicalSourceModel:

        sections = []
        build_issues: list[str] = []

        for plan in understanding.section_build_plans:
            section = self._build_section(
                plan,
                annotated_tables,
                annotated_blocks,
                normalized_tables,
                understanding.document_id,
                text_criteria or [],
            )
            if section is not None:
                sections.append(section)
            else:
                build_issues.append(
                    f"section_build_failed: {plan.section_id} ({plan.section_type})"
                )

        # 计算抽取质量
        quality = self._compute_quality(
            normalized_tables, sections, build_issues
        )

        # 评估政策（来自 Stage 1）
        scoring = understanding.scoring
        assessment_policy = AssessmentPolicy(
            official_scoring_available=scoring.availability.value == "present",
            source_status=(
                "present_in_document" if scoring.availability.value == "present"
                else "absent_in_document"
            ),
            external_dependency=scoring.dependency,
            prohibited_inference=scoring.prohibited_inference,
        )

        model = CanonicalSourceModel(
            document_id=understanding.document_id,
            document_class=understanding.document_class.value,
            model_structures=[
                {"type": ms.type.value, "source_selectors": ms.source_selectors}
                for ms in understanding.model_structures
            ],
            assessment_policy=assessment_policy,
            generation_policy=GenerationPolicy(),
            sections=sections,
            extraction_quality=quality,
        )

        logger.info(
            "[Stage4] %s: %d sections, coverage=%s",
            understanding.document_id, len(sections), quality.coverage,
        )
        return model

    def _build_section(
        self,
        plan: SectionBuildPlan,
        annotated_tables: list[AnnotatedTable],
        annotated_blocks: list[AnnotatedContentBlock],
        normalized_tables: list[NormalizedTable],
        document_id: str,
        text_criteria: list,
    ):
        section_type_val = plan.section_type.value
        if plan.builder == "CRITERIA_TEXT":
            builder = ProcessItemTextBuilder(document_id, plan.section_id)
            return builder.build(text_criteria)

        builder_cls = _BUILDER_REGISTRY.get(section_type_val)

        if builder_cls is None:
            logger.warning(
                "[Stage4] 未注册 section_type: %s，跳过 section %s",
                section_type_val, plan.section_id,
            )
            return None

        try:
            if section_type_val == SectionType.STAGE_FIRST_HIERARCHY.value:
                builder = builder_cls(document_id, plan.section_id)
                return builder.build(annotated_blocks)

            elif section_type_val == SectionType.COORDINATE_RECORDS.value:
                builder = builder_cls(document_id, plan.section_id)
                return builder.build(annotated_tables, normalized_tables)

            elif section_type_val == SectionType.SCENARIO_MATRIX.value:
                builder = builder_cls(document_id, plan.section_id)
                return builder.build(annotated_tables, normalized_tables)

            elif section_type_val == SectionType.WEIGHTED_INDICATOR_TREE.value:
                builder = builder_cls(document_id, plan.section_id)
                return builder.build(annotated_tables, normalized_tables)

            elif section_type_val in (
                SectionType.DOMAIN_FIRST_HIERARCHY.value,
                SectionType.PROCESS_ITEM_LIST.value,
            ):
                builder = builder_cls(document_id, plan.section_id)
                return builder.build(annotated_tables, normalized_tables)

            elif section_type_val == SectionType.MANAGEMENT_REQUIREMENTS.value:
                builder = builder_cls(document_id, plan.section_id)
                return builder.build(annotated_blocks)

            # 其他已注册 Builder 默认按 (annotated_tables, normalized_tables) 调用
            else:
                builder = builder_cls(document_id, plan.section_id)
                return builder.build(annotated_tables, normalized_tables)

        except Exception as e:
            logger.error(
                "[Stage4] 构建 section %s 时异常: %s",
                plan.section_id, e, exc_info=True,
            )
            return None

    @staticmethod
    def _compute_quality(
        normalized_tables: list[NormalizedTable],
        sections: list,
        issues: list[str],
    ) -> ExtractionQuality:
        total = len(normalized_tables)
        unhandled = [
            nt for nt in normalized_tables
            if nt.normalization_status == NormalizationStatus.UNHANDLED
        ]
        normalized_count = total - len(unhandled)

        # 统计要求总数
        req_count = 0
        for section in sections:
            if hasattr(section, "stages"):
                for stage in section.stages:
                    for domain in stage.evaluation_domains:
                        for sub in domain.subdomains:
                            req_count += len(sub.requirements)
            elif hasattr(section, "coordinates"):
                for coord in section.coordinates:
                    req_count += len(coord.key_requirements)
            elif hasattr(section, "raw_data"):
                for domain in section.raw_data.get("domains", []):
                    for subdomain in domain.get("subdomains", []):
                        req_count += len(subdomain.get("requirements", []))

        coverage = "full" if not unhandled and not issues else "partial"

        return ExtractionQuality(
            coverage=coverage,
            source_table_count=total,
            normalized_table_count=normalized_count,
            unhandled_table_count=len(unhandled),
            unhandled_table_ids=[nt.source_table_id for nt in unhandled],
            source_requirement_count=req_count,
            model_requirement_count=req_count,
            issues=issues,
        )

    # GenericSection（含 raw_data）的质量统计补丁
    # _compute_quality 已支持，不需要额外改动
