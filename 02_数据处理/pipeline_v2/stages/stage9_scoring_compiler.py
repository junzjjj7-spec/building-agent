"""
第九阶段：评分和评分规则编译器。
此阶段将评估蓝图中的明确评分数据编译为确定性评分规范。它不调用LLM，也不发明
源工件中缺少的权重、阈值或分级规则。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any


_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")


class ScoringCompiler:
    """Compile a Stage 7 blueprint into a scoring specification."""

    schema_version = "1.0"
    compiler_version = "stage9-v0.1"

    def compile(self, blueprint: dict[str, Any]) -> dict[str, Any]:
        meta = blueprint.get("meta") or {}
        issues: list[dict[str, Any]] = []
        publish_blockers: list[dict[str, Any]] = []

        foundation_scoring = self._compile_foundation_scoring(
            blueprint.get("foundation_items") or [],
            issues=issues,
            publish_blockers=publish_blockers,
        )
        scenario_scoring = self._compile_scenario_scoring(
            blueprint.get("sections") or [],
            blueprint.get("grading_rules") or [],
            publish_blockers=publish_blockers,
        )

        has_normative_component = (
            foundation_scoring["activation_state"] == "active"
            and bool(foundation_scoring["items"])
        )
        mode = "normative" if has_normative_component else "diagnostic"
        publishable = not publish_blockers

        return {
            "meta": {
                "artifact_type": "scoring_spec",
                "schema_version": self.schema_version,
                "document_id": meta.get("document_id", ""),
                "source_artifact_type": meta.get("artifact_type", ""),
                "source_schema_version": meta.get("schema_version", ""),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "compiler_version": self.compiler_version,
            },
            "mode": mode,
            "publishable": publishable,
            "activation_state": "active" if publishable else "frozen",
            "score_scale": {
                "min": 0,
                "max": 100,
            },
            "foundation_scoring": foundation_scoring,
            "scenario_scoring": scenario_scoring,
            "issues": issues,
            "publish_blockers": publish_blockers,
        }

    def _compile_foundation_scoring(
        self,
        foundation_items: list[dict[str, Any]],
        *,
        issues: list[dict[str, Any]],
        publish_blockers: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not foundation_items:
            publish_blockers.append(
                self._blocker(
                    "EXPLICIT_SCORING_MISSING",
                    "No explicit weight, score, or threshold data found in blueprint.",
                    {"component": "foundation_scoring"},
                )
            )
            return {
                "method": "none",
                "activation_state": "frozen",
                "total_weight": 0.0,
                "items": [],
                "reason": "No explicit foundation scoring data found in blueprint.",
            }

        compiled_items: list[dict[str, Any]] = []
        invalid_count = 0
        for item in foundation_items:
            weight_expression = str(item.get("weight") or "").strip()
            effective_weight = self._effective_weight(weight_expression)
            if effective_weight is None:
                invalid_count += 1
                issue = {
                    "code": "WEIGHT_EXPRESSION_INVALID",
                    "severity": "error",
                    "message": "Foundation item has no parseable percentage weight expression.",
                    "location": {
                        "question_id": item.get("id", ""),
                        "weight_expression": weight_expression,
                    },
                }
                issues.append(issue)
                continue

            compiled_items.append(
                {
                    "question_id": item.get("id", ""),
                    "indicator_path": item.get("indicator_path", ""),
                    "response_type": item.get("type", ""),
                    "question": item.get("question", ""),
                    "weight_expression": weight_expression,
                    "effective_weight": effective_weight,
                    "source_type": "document_explicit",
                    "source_ref": dict(item.get("source_ref") or {}),
                    "derivation": {
                        "operation": "percentage_product",
                        "factors": self._percentage_factors(weight_expression),
                    },
                }
            )

        if invalid_count:
            publish_blockers.append(
                self._blocker(
                    "FOUNDATION_WEIGHT_INVALID",
                    "One or more foundation weight expressions could not be compiled.",
                    {"invalid_count": invalid_count},
                )
            )
            return {
                "method": "weighted_sum",
                "activation_state": "frozen",
                "total_weight": self._sum_weights(compiled_items),
                "items": compiled_items,
                "reason": "Invalid weight expressions require manual review.",
            }

        total_weight = self._sum_weights(compiled_items)
        activation_state = "active"
        reason = ""
        if total_weight != 100.0:
            activation_state = "frozen"
            reason = "Compiled effective weights do not sum to 100."
            issues.append(
                {
                    "code": "WEIGHT_TOTAL_NOT_100",
                    "severity": "error",
                    "message": "Compiled foundation weights do not sum to 100.",
                    "location": {"total_weight": total_weight},
                }
            )
            publish_blockers.append(
                self._blocker(
                    "FOUNDATION_WEIGHT_TOTAL_INVALID",
                    "Compiled foundation weights do not sum to 100.",
                    {"total_weight": total_weight},
                )
            )

        return {
            "method": "weighted_sum",
            "activation_state": activation_state,
            "total_weight": total_weight,
            "items": compiled_items,
            "reason": reason,
        }

    def _compile_scenario_scoring(
        self,
        sections: list[dict[str, Any]],
        grading_rules: list[dict[str, Any]],
        *,
        publish_blockers: list[dict[str, Any]],
    ) -> dict[str, Any]:
        scenario_questions = self._scenario_questions(sections)
        if not scenario_questions:
            return {
                "method": "none",
                "activation_state": "active",
                "scenario_count": 0,
                "items": [],
                "reason": "No scenario maturity-scale questions found.",
            }

        if not grading_rules:
            publish_blockers.append(
                self._blocker(
                    "SCENARIO_THRESHOLDS_MISSING",
                    "Scenario maturity questions exist, but no explicit scenario grading thresholds were found.",
                    {"scenario_count": len(scenario_questions)},
                )
            )
            return {
                "method": "scenario_level_threshold",
                "activation_state": "frozen",
                "scenario_count": len(scenario_questions),
                "constraint_scenario_count": self._constraint_scenario_count(scenario_questions),
                "items": scenario_questions,
                "grading_rules": [],
                "reason": "No explicit scenario threshold rules found in blueprint.",
            }

        missing_constraint = [
            question
            for question in scenario_questions
            if "constraint" not in question
        ]
        if missing_constraint:
            publish_blockers.append(
                self._blocker(
                    "SCENARIO_CONSTRAINTS_MISSING",
                    "Scenario grading rules require constraint scenario markers, but one or more scenario questions have no constraint flag.",
                    {
                        "missing_count": len(missing_constraint),
                        "scenario_count": len(scenario_questions),
                    },
                )
            )
            return {
                "method": "scenario_level_threshold",
                "activation_state": "frozen",
                "scenario_count": len(scenario_questions),
                "constraint_scenario_count": self._constraint_scenario_count(scenario_questions),
                "items": scenario_questions,
                "grading_rules": grading_rules,
                "reason": "Scenario constraint markers are incomplete.",
            }

        constraint_count = self._constraint_scenario_count(scenario_questions)
        if constraint_count == 0 and any(
            int(rule.get("min_constraint_scenarios") or 0) > 0
            for rule in grading_rules
        ):
            publish_blockers.append(
                self._blocker(
                    "SCENARIO_CONSTRAINTS_MISSING",
                    "Scenario grading rules require constraint scenarios, but no constraint scenario marker was found.",
                    {"scenario_count": len(scenario_questions)},
                )
            )
            return {
                "method": "scenario_level_threshold",
                "activation_state": "frozen",
                "scenario_count": len(scenario_questions),
                "constraint_scenario_count": constraint_count,
                "items": scenario_questions,
                "grading_rules": grading_rules,
                "reason": "No constraint scenario markers found.",
            }

        return {
            "method": "scenario_level_threshold",
            "activation_state": "active",
            "scenario_count": len(scenario_questions),
            "constraint_scenario_count": constraint_count,
            "items": scenario_questions,
            "grading_rules": grading_rules,
            "reason": "",
        }

    @staticmethod
    def _constraint_scenario_count(scenario_questions: list[dict[str, Any]]) -> int:
        return sum(
            1 for question in scenario_questions
            if question.get("constraint") is True
        )

    @staticmethod
    def _scenario_questions(sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
        questions: list[dict[str, Any]] = []
        for section in sections:
            for group in section.get("groups") or []:
                for question in group.get("questions") or []:
                    if question.get("question_type") != "maturity_scale":
                        continue
                    questions.append(
                        ScoringCompiler._scenario_question_item(
                            section=section,
                            group=group,
                            question=question,
                        )
                    )
        return questions

    @staticmethod
    def _scenario_question_item(
        *,
        section: dict[str, Any],
        group: dict[str, Any],
        question: dict[str, Any],
    ) -> dict[str, Any]:
        item = {
            "section_id": section.get("section_id", ""),
            "section_title": section.get("title", ""),
            "group_id": group.get("group_id", ""),
            "group_title": group.get("title", ""),
            "question_id": question.get("question_id", ""),
            "title": question.get("title", ""),
            "level_count": len(question.get("options") or []),
            "source_type": "document_explicit_question",
        }
        if "constraint" in question:
            item["constraint"] = bool(question.get("constraint"))
            constraint_source = str(question.get("constraint_source") or "")
            if constraint_source:
                item["constraint_source"] = constraint_source
        return item

    @staticmethod
    def _effective_weight(expression: str) -> float | None:
        factors = ScoringCompiler._percentage_factors(expression)
        if not factors:
            return None

        value = Decimal("100")
        for factor in factors:
            value *= Decimal(str(factor)) / Decimal("100")
        return float(value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

    @staticmethod
    def _percentage_factors(expression: str) -> list[float]:
        factors: list[float] = []
        for match in _PERCENT_RE.finditer(str(expression or "")):
            factors.append(float(match.group(1)))
        return factors

    @staticmethod
    def _sum_weights(items: list[dict[str, Any]]) -> float:
        total = sum(
            (Decimal(str(item.get("effective_weight", 0))) for item in items),
            Decimal("0"),
        )
        return float(total.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))

    @staticmethod
    def _blocker(code: str, message: str, location: dict[str, Any]) -> dict[str, Any]:
        return {
            "code": code,
            "severity": "blocker",
            "message": message,
            "location": location,
        }
