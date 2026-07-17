from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from contracts import (
    DocumentUnderstanding,
    RawDocumentBundle,
    SemanticRole,
    StructuralPattern,
    StructuralProfile,
)


class StructuralConsistencyReviewer:
    """Stage 1.5: deterministic consistency checks between Stage 0 and Stage 1."""

    _ROLE_PATTERNS: dict[SemanticRole, set[StructuralPattern]] = {
        SemanticRole.MATURITY_COORDINATE_TABLE: {
            StructuralPattern.COORDINATE_RECORD,
            StructuralPattern.UNKNOWN,
        },
        SemanticRole.LEVEL_REQUIREMENT_MATRIX: {
            StructuralPattern.LEVEL_MATRIX,
            StructuralPattern.UNKNOWN,
        },
        SemanticRole.WEIGHTED_INDICATOR_TABLE: {
            StructuralPattern.WEIGHTED_HIERARCHY,
            StructuralPattern.QUESTION_OPTION,
            StructuralPattern.UNKNOWN,
        },
        SemanticRole.QUESTION_OPTION_TABLE: {
            StructuralPattern.QUESTION_OPTION,
            StructuralPattern.UNKNOWN,
        },
        SemanticRole.REFERENCE_LOOKUP_TABLE: {
            StructuralPattern.KEY_VALUE,
            StructuralPattern.UNKNOWN,
        },
        SemanticRole.SCORING_RULE_TABLE: {
            StructuralPattern.KEY_VALUE,
            StructuralPattern.WEIGHTED_HIERARCHY,
            StructuralPattern.UNKNOWN,
        },
        SemanticRole.PROCESS_DESCRIPTION_TABLE: {
            StructuralPattern.KEY_VALUE,
            StructuralPattern.UNKNOWN,
        },
        SemanticRole.SKIP: set(StructuralPattern),
        SemanticRole.UNKNOWN: set(StructuralPattern),
    }

    def review(
        self,
        bundle: RawDocumentBundle,
        profile: StructuralProfile,
        understanding: DocumentUnderstanding,
    ) -> dict[str, Any]:
        issues: list[dict[str, Any]] = []
        table_ids = [table.source_table_id for table in bundle.flat_tables]
        synthetic_table_ids = {
            table.source_table_id
            for table in bundle.flat_tables
            if self._is_synthetic_table(table)
        }
        real_table_ids = set(table_ids) - synthetic_table_ids
        table_id_set = set(table_ids)
        profile_ids = {table.source_table_id for table in profile.table_profiles}
        assignments_by_id = defaultdict(list)

        for assignment in understanding.table_assignments:
            assignments_by_id[assignment.source_table_id].append(assignment)

        self._check_document_ids(bundle, profile, understanding, issues)
        self._check_profile_coverage(real_table_ids, profile_ids, issues)
        self._check_assignment_coverage(table_ids, assignments_by_id, issues)
        self._check_unknown_assignment_targets(
            table_id_set,
            assignments_by_id,
            issues,
        )
        self._check_role_pattern_compatibility(
            profile,
            assignments_by_id,
            issues,
        )
        self._check_selector_targets(table_id_set, understanding, issues)

        error_count = sum(1 for issue in issues if issue["severity"] == "error")
        warning_count = sum(1 for issue in issues if issue["severity"] == "warning")
        if error_count:
            status = "failed"
        elif warning_count:
            status = "warning"
        else:
            status = "passed"

        return {
            "artifact_type": "structural_consistency_report",
            "schema_version": "1.0",
            "document_id": bundle.document_id,
            "status": status,
            "metrics": {
                "source_table_count": len(table_ids),
                "synthetic_table_count": len(synthetic_table_ids),
                "profiled_table_count": len(profile_ids),
                "assigned_table_count": len(assignments_by_id),
                "duplicate_assignment_count": sum(
                    1 for items in assignments_by_id.values() if len(items) > 1
                ),
                "error_count": error_count,
                "warning_count": warning_count,
            },
            "issues": issues,
        }

    def _check_document_ids(
        self,
        bundle: RawDocumentBundle,
        profile: StructuralProfile,
        understanding: DocumentUnderstanding,
        issues: list[dict[str, Any]],
    ) -> None:
        ids = {
            "bundle": bundle.document_id,
            "profile": profile.document_id,
            "understanding": understanding.document_id,
        }
        if len(set(ids.values())) > 1:
            self._add_issue(
                issues,
                "error",
                "DOCUMENT_ID_MISMATCH",
                "Stage outputs refer to different document_id values.",
                location="document_id",
                detail=ids,
            )

    def _check_profile_coverage(
        self,
        real_table_ids: set[str],
        profile_ids: set[str],
        issues: list[dict[str, Any]],
    ) -> None:
        for source_table_id in sorted(real_table_ids - profile_ids):
            self._add_issue(
                issues,
                "error",
                "TABLE_PROFILE_MISSING",
                "A source table has no Stage 0 structural profile.",
                location=f"table:{source_table_id}",
                affected_ids=[source_table_id],
            )

        for source_table_id in sorted(profile_ids - real_table_ids):
            self._add_issue(
                issues,
                "error",
                "PROFILE_FOR_UNKNOWN_TABLE",
                "Stage 0 produced a profile for a table that is not in the bundle.",
                location=f"table:{source_table_id}",
                affected_ids=[source_table_id],
            )

    @staticmethod
    def _is_synthetic_table(table: Any) -> bool:
        source_table_id = str(getattr(table, "source_table_id", "") or "")
        caption = str(getattr(table, "caption", "") or "")
        return "_T_SYNTH_" in source_table_id or caption.startswith("synthesized_")

    def _check_assignment_coverage(
        self,
        table_ids: list[str],
        assignments_by_id: dict[str, list[Any]],
        issues: list[dict[str, Any]],
    ) -> None:
        for source_table_id in table_ids:
            count = len(assignments_by_id.get(source_table_id, []))
            if count == 0:
                self._add_issue(
                    issues,
                    "error",
                    "TABLE_ASSIGNMENT_MISSING",
                    "A source table has no Stage 1 semantic assignment.",
                    location=f"table:{source_table_id}",
                    affected_ids=[source_table_id],
                )
            elif count > 1:
                roles = [
                    assignment.semantic_role.value
                    for assignment in assignments_by_id[source_table_id]
                ]
                self._add_issue(
                    issues,
                    "error",
                    "DUPLICATE_TABLE_ASSIGNMENT",
                    "A source table has multiple Stage 1 semantic assignments.",
                    location=f"table:{source_table_id}",
                    affected_ids=[source_table_id],
                    detail={"roles": roles},
                )

    def _check_unknown_assignment_targets(
        self,
        table_id_set: set[str],
        assignments_by_id: dict[str, list[Any]],
        issues: list[dict[str, Any]],
    ) -> None:
        for source_table_id in sorted(set(assignments_by_id) - table_id_set):
            self._add_issue(
                issues,
                "error",
                "ASSIGNMENT_FOR_UNKNOWN_TABLE",
                "Stage 1 assigned a table that is not in the source bundle.",
                location=f"table:{source_table_id}",
                affected_ids=[source_table_id],
            )

    def _check_role_pattern_compatibility(
        self,
        profile: StructuralProfile,
        assignments_by_id: dict[str, list[Any]],
        issues: list[dict[str, Any]],
    ) -> None:
        profile_by_id = {
            table.source_table_id: table
            for table in profile.table_profiles
        }
        for source_table_id, assignments in assignments_by_id.items():
            if len(assignments) != 1:
                continue
            table_profile = profile_by_id.get(source_table_id)
            if table_profile is None:
                continue
            assignment = assignments[0]
            allowed = self._ROLE_PATTERNS.get(assignment.semantic_role)
            if not allowed:
                continue
            if table_profile.top_pattern in allowed:
                continue
            if table_profile.top_pattern_confidence < 0.8:
                continue

            self._add_issue(
                issues,
                "warning",
                "STRUCTURAL_PATTERN_MISMATCH",
                "Stage 1 semantic role is not aligned with the strongest Stage 0 structural pattern.",
                location=f"table:{source_table_id}",
                affected_ids=[source_table_id],
                detail={
                    "semantic_role": assignment.semantic_role.value,
                    "top_pattern": table_profile.top_pattern.value,
                    "top_pattern_confidence": table_profile.top_pattern_confidence,
                    "allowed_patterns": sorted(pattern.value for pattern in allowed),
                },
            )

    def _check_selector_targets(
        self,
        table_id_set: set[str],
        understanding: DocumentUnderstanding,
        issues: list[dict[str, Any]],
    ) -> None:
        selector_counts = Counter()
        for plan in understanding.section_build_plans:
            for selector in plan.source_selectors:
                if not isinstance(selector, str) or not selector.startswith("table:"):
                    continue
                source_table_id = selector.split(":", 1)[1]
                selector_counts[source_table_id] += 1
                if source_table_id not in table_id_set:
                    self._add_issue(
                        issues,
                        "error",
                        "SECTION_PLAN_UNKNOWN_TABLE",
                        "A section build plan references a table that is not in the source bundle.",
                        location=f"section_build_plan:{plan.section_id}",
                        affected_ids=[source_table_id],
                    )

        for source_table_id, count in sorted(selector_counts.items()):
            if count <= 1:
                continue
            self._add_issue(
                issues,
                "warning",
                "SECTION_PLAN_DUPLICATE_TABLE_SELECTOR",
                "A source table is referenced by multiple section build plan table selectors.",
                location=f"table:{source_table_id}",
                affected_ids=[source_table_id],
                detail={"selector_count": count},
            )

    @staticmethod
    def _add_issue(
        issues: list[dict[str, Any]],
        severity: str,
        code: str,
        message: str,
        *,
        location: str = "",
        affected_ids: list[str] | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        issue: dict[str, Any] = {
            "severity": severity,
            "code": code,
            "message": message,
            "location": location,
            "affected_ids": affected_ids or [],
        }
        if detail:
            issue["detail"] = detail
        issues.append(issue)
