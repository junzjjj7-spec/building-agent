"""
stages/stage4_5_validator.py
==============================
Stage 4.5：CanonicalModelValidator

验证 CanonicalSourceModel 的完整性和一致性。
只有 status=passed 或 status=warning 才能进入 Stage 5。
"""

from __future__ import annotations

import logging

from contracts import (
    CanonicalSourceModel, ValidationReport, ValidationStatus,
    ValidationIssue, IssueSeverity, ValidationMetrics,
    NormalizationStatus, SectionType,
)

logger = logging.getLogger(__name__)


class CanonicalModelValidator:

    def validate(
        self,
        model: CanonicalSourceModel,
        normalized_tables=None,
    ) -> ValidationReport:

        issues: list[ValidationIssue] = []
        metrics = ValidationMetrics()

        # 从 normalized_tables 补充统计
        if normalized_tables:
            metrics.source_table_count = len(normalized_tables)
            metrics.normalized_table_count = sum(
                1 for t in normalized_tables
                if t.normalization_status == NormalizationStatus.NORMALIZED
            )
            metrics.unhandled_table_count = sum(
                1 for t in normalized_tables
                if t.normalization_status == NormalizationStatus.UNHANDLED
            )

        # 1. node_id 全局唯一性
        node_ids: set[str] = set()
        coord_ids: set[str] = set()

        for section in model.sections:
            if hasattr(section, "stages"):
                # stage_first_hierarchy
                for stage in section.stages:
                    self._check_id(stage.node_id, node_ids, "stage", issues)
                    metrics.total_node_count += 1
                    for domain in stage.evaluation_domains:
                        self._check_id(domain.node_id, node_ids, "domain", issues)
                        metrics.total_node_count += 1
                        for sub in domain.subdomains:
                            self._check_id(sub.node_id, node_ids, "subdomain", issues)
                            metrics.total_node_count += 1

                            # 检查原文非空
                            for req in sub.requirements:
                                metrics.total_requirement_count += 1
                                if not req.requirement.original_text:
                                    metrics.missing_original_text_count += 1
                                    issues.append(ValidationIssue(
                                        severity=IssueSeverity.ERROR,
                                        code="MISSING_ORIGINAL_TEXT",
                                        message=f"RequirementClause {req.node_id} original_text 为空",
                                        location=f"stage={stage.stage_code}/domain={domain.name}/sub={sub.name}",
                                        affected_ids=[req.node_id],
                                    ))

                                # 检查 source_refs
                                if not req.requirement.source_refs:
                                    issues.append(ValidationIssue(
                                        severity=IssueSeverity.WARNING,
                                        code="MISSING_SOURCE_REF",
                                        message=f"RequirementClause {req.node_id} 无 source_refs",
                                        location=f"stage={stage.stage_code}",
                                        affected_ids=[req.node_id],
                                    ))

            elif hasattr(section, "coordinates"):
                # coordinate_records
                for coord in section.coordinates:
                    # 坐标联合键唯一性
                    if coord.coordinate_id in coord_ids:
                        issues.append(ValidationIssue(
                            severity=IssueSeverity.ERROR,
                            code="DUPLICATE_COORDINATE_ID",
                            message=f"重复坐标 ID: {coord.coordinate_id}",
                            location=f"section={section.section_id}",
                            affected_ids=[coord.coordinate_id],
                        ))
                    coord_ids.add(coord.coordinate_id)
                    metrics.total_node_count += 1

                    # 检查档次编号合理性
                    if coord.maturity_tier <= 0:
                        issues.append(ValidationIssue(
                            severity=IssueSeverity.ERROR,
                            code="INVALID_TIER_NUMBER",
                            message=f"坐标 {coord.coordinate_id} 档次编号 {coord.maturity_tier} 无效",
                            location=f"section={section.section_id}",
                            affected_ids=[coord.coordinate_id],
                        ))

                    # 检查要求非空
                    for req in coord.key_requirements:
                        metrics.total_requirement_count += 1
                        if not req.original_text:
                            metrics.missing_original_text_count += 1
                            issues.append(ValidationIssue(
                                severity=IssueSeverity.ERROR,
                                code="MISSING_ORIGINAL_TEXT",
                                message=f"坐标 {coord.coordinate_id} 关键要求 original_text 为空",
                                location=f"coord={coord.coordinate_id}",
                                affected_ids=[req.requirement_id],
                                    ))

            elif hasattr(section, "raw_data"):
                self._validate_generic_section(section, node_ids, issues, metrics)

        # 2. 检查 unhandled 表数量
        metrics.normalized_table_count = metrics.normalized_table_count or 0
        if metrics.unhandled_table_count > 0:
            issues.append(ValidationIssue(
                severity=IssueSeverity.WARNING,
                code="UNHANDLED_TABLES",
                message=f"{metrics.unhandled_table_count} 张表未被处理",
                location="normalized_tables",
                affected_ids=model.extraction_quality.unhandled_table_ids,
            ))

        # 3. 检查 section 完整性（has_clause_body 时必须有 stage_first_hierarchy）
        section_types = {
            getattr(s, "section_type", None) for s in model.sections
        }
        self._check_empty_declared_sections(model, issues)

        # 4. 检查禁止推断项是否被违反
        policy = model.assessment_policy
        if policy.prohibited_inference:
            # 检查 model 中是否出现了应被禁止的字段（简单检查，实际可扩展）
            pass  # TODO: 深层检查

        # 5. section 数量
        metrics.section_count = len(model.sections)
        if metrics.section_count == 0:
            issues.append(ValidationIssue(
                severity=IssueSeverity.ERROR,
                code="NO_SECTIONS",
                message="CanonicalSourceModel 无任何 section",
                location="model.sections",
            ))

        # 确定最终状态
        has_error = any(i.severity == IssueSeverity.ERROR for i in issues)
        has_warning = any(i.severity == IssueSeverity.WARNING for i in issues)

        if has_error:
            status = ValidationStatus.FAILED
        elif has_warning:
            status = ValidationStatus.WARNING
        else:
            status = ValidationStatus.PASSED

        report = ValidationReport(
            document_id=model.document_id,
            status=status,
            issues=issues,
            metrics=metrics,
        )

        logger.info(
            "[Stage4.5] %s: status=%s errors=%d warnings=%d "
            "nodes=%d requirements=%d",
            model.document_id, status.value,
            len(report.errors()), len(report.warnings()),
            metrics.total_node_count, metrics.total_requirement_count,
        )
        return report

    @staticmethod
    def _check_id(
        node_id: str,
        seen: set[str],
        node_type: str,
        issues: list[ValidationIssue],
    ) -> None:
        if not node_id:
            issues.append(ValidationIssue(
                severity=IssueSeverity.ERROR,
                code="EMPTY_NODE_ID",
                message=f"{node_type} 节点 node_id 为空",
                location=node_type,
            ))
            return
        if node_id in seen:
            issues.append(ValidationIssue(
                severity=IssueSeverity.ERROR,
                code="DUPLICATE_NODE_ID",
                message=f"重复 node_id: {node_id} ({node_type})",
                location=node_type,
                affected_ids=[node_id],
            ))
        seen.add(node_id)

    def _validate_generic_section(
        self,
        section,
        node_ids: set[str],
        issues: list[ValidationIssue],
        metrics: ValidationMetrics,
    ) -> None:
        raw_data = getattr(section, "raw_data", {}) or {}

        domains = raw_data.get("domains") or []
        missing_subdomains = raw_data.get("missing_subdomains") or []
        if missing_subdomains:
            issues.append(ValidationIssue(
                severity=IssueSeverity.ERROR,
                code="MISSING_SUBDOMAINS",
                message=f"Domain-first hierarchy 缺失 {len(missing_subdomains)} 个子域",
                location=f"section={section.section_id}",
                affected_ids=[str(name) for name in missing_subdomains],
            ))

        for d_idx, domain in enumerate(domains):
            if not isinstance(domain, dict):
                continue
            domain_id = str(domain.get("domain_id") or "").strip()
            self._check_id(
                domain_id,
                node_ids,
                "generic_domain",
                issues,
            )
            if domain_id:
                metrics.total_node_count += 1

            subdomains = domain.get("subdomains") or []
            for s_idx, sub in enumerate(subdomains):
                if not isinstance(sub, dict):
                    continue
                subdomain_id = str(sub.get("subdomain_id") or "").strip()
                self._check_id(
                    subdomain_id,
                    node_ids,
                    "generic_subdomain",
                    issues,
                )
                if subdomain_id:
                    metrics.total_node_count += 1

                requirements = sub.get("requirements") or []
                for r_idx, req in enumerate(requirements):
                    if not isinstance(req, dict):
                        continue
                    metrics.total_requirement_count += 1
                    req_id = str(req.get("requirement_id") or "").strip()
                    original_text = str(req.get("original_text") or "").strip()
                    if not original_text:
                        metrics.missing_original_text_count += 1
                        issues.append(ValidationIssue(
                            severity=IssueSeverity.ERROR,
                            code="MISSING_ORIGINAL_TEXT",
                            message=f"Generic requirement {req_id or '<missing>'} original_text 为空",
                            location=(
                                f"section={section.section_id}/"
                                f"domains[{d_idx}]/subdomains[{s_idx}]/requirements[{r_idx}]"
                            ),
                            affected_ids=[req_id] if req_id else [],
                        ))

                    if not req.get("source_ref") and not req.get("source_refs"):
                        issues.append(ValidationIssue(
                            severity=IssueSeverity.WARNING,
                            code="MISSING_SOURCE_REF",
                            message=f"Generic requirement {req_id or '<missing>'} 无 source_ref",
                            location=(
                                f"section={section.section_id}/"
                                f"domains[{d_idx}]/subdomains[{s_idx}]/requirements[{r_idx}]"
                            ),
                            affected_ids=[req_id] if req_id else [],
                        ))

    def _check_empty_declared_sections(
        self,
        model: CanonicalSourceModel,
        issues: list[ValidationIssue],
    ) -> None:
        declared_types = {
            str(item.get("type", ""))
            for item in model.model_structures
            if isinstance(item, dict)
        }
        for section in model.sections:
            section_type = getattr(getattr(section, "section_type", None), "value", "")
            if section_type not in declared_types:
                continue
            if not self._section_is_empty(section):
                continue
            issues.append(ValidationIssue(
                severity=IssueSeverity.WARNING,
                code="EMPTY_DECLARED_SECTION",
                message=(
                    f"Declared model_structure '{section_type}' produced an "
                    f"empty section '{section.section_id}'."
                ),
                location=f"section={section.section_id}",
                affected_ids=[section.section_id],
            ))

    @staticmethod
    def _section_is_empty(section) -> bool:
        if hasattr(section, "stages"):
            return not getattr(section, "stages", [])
        if hasattr(section, "coordinates"):
            return not getattr(section, "coordinates", [])
        if not hasattr(section, "raw_data"):
            return False

        raw_data = getattr(section, "raw_data", {}) or {}
        section_type = getattr(getattr(section, "section_type", None), "value", "")
        keys_by_type = {
            SectionType.DOMAIN_FIRST_HIERARCHY.value: ("domains",),
            SectionType.WEIGHTED_INDICATOR_TREE.value: ("primary_indicators",),
            SectionType.SCENARIO_MATRIX.value: ("scenarios", "scenario_groups"),
            SectionType.PROCESS_ITEM_LIST.value: ("domains",),
            SectionType.MANAGEMENT_REQUIREMENTS.value: ("domains",),
        }
        keys = keys_by_type.get(section_type)
        if not keys:
            return False
        return all(not raw_data.get(key) for key in keys)
