"""
Optional Stage 6 semantic classifiers.

Rule-based classification remains the default. These classifiers may override
only semantic fields and must not alter source text or source references.
"""

from __future__ import annotations

import json
from typing import Any, Protocol


_ALLOWED_NODE_TYPES = {
    "assessment_item",
    "level_description",
    "scoring_rule",
    "constraint_rule",
    "applicability_rule",
    "evidence_requirement",
    "calculation_formula",
    "explanatory_note",
}
_ALLOWED_OBLIGATION_LEVELS = {
    "required",
    "recommended",
    "permitted",
    "conditional",
    "informative",
    "unknown",
}
_ALLOWED_LOGIC_OPERATORS = {"all", "any", "at_least_n", "unknown"}


class SemanticClassifier(Protocol):
    def classify(
        self,
        *,
        criterion: dict[str, Any],
        rule_result: dict[str, Any],
        canonical_context: dict[str, Any],
    ) -> dict[str, Any]:
        ...


class LLMSemanticClassifier:
    """Classify one semantic node with an injected LLM client."""

    def __init__(self, llm_client: Any):
        self._llm = llm_client

    def classify(
        self,
        *,
        criterion: dict[str, Any],
        rule_result: dict[str, Any],
        canonical_context: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            response = self._llm.call(
                _SYSTEM_PROMPT,
                self._user_prompt(criterion, rule_result, canonical_context),
                expect_json=True,
            )
        except Exception:
            return self._fallback(rule_result, "llm_exception")

        if not response:
            return self._fallback(rule_result, "empty_llm_response")

        try:
            payload = json.loads(response)
        except json.JSONDecodeError:
            return self._fallback(rule_result, "invalid_llm_json")

        return self._sanitize(payload, rule_result)

    @staticmethod
    def _user_prompt(
        criterion: dict[str, Any],
        rule_result: dict[str, Any],
        canonical_context: dict[str, Any],
    ) -> str:
        compact_context = {
            "document_class": canonical_context.get("document_class", ""),
            "model_structures": canonical_context.get("model_structures", []),
            "assessment_policy": canonical_context.get("assessment_policy", {}),
        }
        compact_criterion = {
            "criterion_id": criterion.get("criterion_id", ""),
            "path": criterion.get("path", []),
            "level": criterion.get("level"),
            "level_label": criterion.get("level_label", ""),
            "atomic_text": criterion.get("atomic_text", ""),
            "normalized_text": criterion.get("normalized_text", ""),
            "parent_original_text": criterion.get("parent_original_text", ""),
            "leading_connector": criterion.get("leading_connector", ""),
        }
        return json.dumps(
            {
                "criterion": compact_criterion,
                "rule_result": rule_result,
                "canonical_context": compact_context,
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _sanitize(payload: dict[str, Any], rule_result: dict[str, Any]) -> dict[str, Any]:
        result = dict(rule_result)
        node_type = str(payload.get("node_type", ""))
        obligation_level = str(payload.get("obligation_level", ""))
        logic_operator = str(payload.get("logic_operator", ""))
        if node_type in _ALLOWED_NODE_TYPES:
            result["node_type"] = node_type
        if obligation_level in _ALLOWED_OBLIGATION_LEVELS:
            result["obligation_level"] = obligation_level
        if logic_operator in _ALLOWED_LOGIC_OPERATORS:
            result["logic_operator"] = logic_operator

        try:
            confidence = float(payload.get("confidence", result.get("confidence", 0.0)))
        except (TypeError, ValueError):
            confidence = float(result.get("confidence", 0.0))
        result["confidence"] = max(0.0, min(1.0, confidence))

        result["review_required"] = bool(
            payload.get(
                "review_required",
                result["confidence"] < 0.65 or result.get("logic_operator") == "unknown",
            )
        )
        if payload.get("reason"):
            result["classification_reason"] = str(payload["reason"])
        result["classification_source"] = "llm"
        return result

    @staticmethod
    def _fallback(rule_result: dict[str, Any], error: str) -> dict[str, Any]:
        result = dict(rule_result)
        result["classification_source"] = "rule_fallback"
        result["classification_error"] = error
        result["review_required"] = True
        result["confidence"] = min(float(result.get("confidence", 0.0)), 0.6)
        return result


_SYSTEM_PROMPT = """你是标准评测语义分类器。
只根据输入的原子要求和规则预判，返回 JSON。
允许字段：
{
  "node_type": "assessment_item | level_description | scoring_rule | constraint_rule | applicability_rule | evidence_requirement | calculation_formula | explanatory_note",
  "obligation_level": "required | recommended | permitted | conditional | informative | unknown",
  "logic_operator": "all | any | at_least_n | unknown",
  "confidence": 0.0,
  "review_required": true,
  "reason": "简短依据"
}
不得改写原文，不得生成题目，不得添加来源。
"""
