"""
Stage 8.7：评估交付聚合包构建器（AssessmentDeliveryBundleBuilder）。

聚合 canonical_source_model / criteria_bank / assessment_exam_pack /
scoring_spec 四份已有产物成一个交付大 JSON（assessment_delivery_bundle.json）。

职责边界：只做搬运、聚合、索引和一致性检查。不重新生成题目、不调 LLM
润色、不推断评分规则、不修改 canonical_source_model。

exam_pack.levels 和 exam_pack.foundation_indicators 原样透传，不摊平、
不裁剪——Stage 8.6 曾发生过 weighted_indicator_tree 内容被静默丢弃的
真实事故，这里刻意不重复实现建树/摘要逻辑，避免同样的遗漏再发生一次。
"""

from __future__ import annotations

from typing import Any


class AssessmentDeliveryBundleBuilder:
    """Aggregate canonical/criteria/exam-pack/scoring artifacts into one bundle."""

    schema_version = "1.0"

    def build(
        self,
        *,
        canonical_source_model: dict[str, Any],
        criteria_bank: dict[str, Any],
        exam_pack: dict[str, Any],
        scoring_spec: dict[str, Any],
    ) -> dict[str, Any]:
        document_id = (canonical_source_model.get("meta") or {}).get("document_id", "")

        requirement_to_source_ref = self._requirement_to_source_ref(criteria_bank)
        question_to_requirement = self._question_to_requirement(exam_pack)
        issues = self._check_consistency(question_to_requirement, requirement_to_source_ref)

        return {
            "meta": {
                "artifact_type": "assessment_delivery_bundle",
                "schema_version": self.schema_version,
                "document_id": document_id,
            },
            "source_model": self._summarize_source_model(canonical_source_model),
            "exam_pack": {
                "progression_policy": exam_pack.get("progression_policy") or {},
                "levels": exam_pack.get("levels") or [],
                "foundation_indicators": exam_pack.get("foundation_indicators") or [],
            },
            "scoring": {
                "mode": scoring_spec.get("mode", ""),
                "publishable": scoring_spec.get("publishable", False),
                "score_scale": scoring_spec.get("score_scale"),
                "foundation_scoring": scoring_spec.get("foundation_scoring") or {},
                "scenario_scoring": scoring_spec.get("scenario_scoring") or {},
            },
            "traceability": {
                "question_to_requirement": question_to_requirement,
                "requirement_to_source_ref": requirement_to_source_ref,
            },
            "evidence": {"enabled": False, "requirements": []},
            "issues": issues,
        }

    @staticmethod
    def _summarize_source_model(canonical_source_model: dict[str, Any]) -> dict[str, Any]:
        meta = canonical_source_model.get("meta") or {}
        sections = canonical_source_model.get("sections") or []
        return {
            "document_class": meta.get("document_class", ""),
            "model_structures": meta.get("model_structures") or [],
            "sections_summary": [
                {
                    "section_id": section.get("section_id", ""),
                    "section_type": section.get("section_type", ""),
                }
                for section in sections
            ],
        }

    @staticmethod
    def _requirement_to_source_ref(criteria_bank: dict[str, Any]) -> dict[str, list[Any]]:
        result: dict[str, list[Any]] = {}
        for criterion in criteria_bank.get("criteria") or []:
            requirement_id = criterion.get("parent_requirement_id")
            if not requirement_id or requirement_id in result:
                continue
            result[requirement_id] = criterion.get("source_refs") or []
        return result

    @classmethod
    def _question_to_requirement(cls, exam_pack: dict[str, Any]) -> dict[str, str]:
        result: dict[str, str] = {}
        for level_entry in exam_pack.get("levels") or []:
            for domain in level_entry.get("domains") or []:
                for question in cls._walk_questions(domain):
                    question_id = question.get("question_id")
                    requirement_id = question.get("requirement_id")
                    if question_id and requirement_id:
                        result[question_id] = requirement_id
        return result

    @classmethod
    def _walk_questions(cls, node: dict[str, Any]) -> list[dict[str, Any]]:
        if "questions" in node:
            return list(node["questions"])
        found: list[dict[str, Any]] = []
        for child in node.get("children") or []:
            found.extend(cls._walk_questions(child))
        return found

    @staticmethod
    def _check_consistency(
        question_to_requirement: dict[str, str],
        requirement_to_source_ref: dict[str, list[Any]],
    ) -> list[dict[str, str]]:
        issues = []
        for question_id, requirement_id in question_to_requirement.items():
            if requirement_id not in requirement_to_source_ref:
                issues.append(
                    {
                        "code": "orphan_requirement_reference",
                        "message": (
                            f"question {question_id} references requirement_id "
                            f"{requirement_id}，但 criteria_bank 里找不到对应条目"
                        ),
                    }
                )
        return issues
