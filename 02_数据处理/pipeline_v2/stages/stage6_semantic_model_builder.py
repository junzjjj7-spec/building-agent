"""
Stage 6: assessment semantic model builder.

This stage does not split source text again. It classifies atomic criteria into
typed assessment nodes and records the relationships needed by later blueprint,
question, scoring, and report stages.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from stages.stage6_semantic_classifier import SemanticClassifier


_SPACE_RE = re.compile(r"\s+")
_LEADING_NUMERIC_MARKER_RE = re.compile(r"^\s*(\d+)\s*[)）]")
_SCORING_RE = re.compile(
    r"评分|得分|分值|判定|计算|总分|门槛|阈值|不得高于|不应高于|"
    r"权重(?:列|值|为|占比|分值|系数)|按权重|加权"
)
_CONSTRAINT_RE = re.compile(r"不得高于|不应高于|前提|门槛|否决|约束|上限")
_APPLICABILITY_RE = re.compile(r"适用|不适用|必要时|如适用|视情况|满足.*条件|当.*时")


class SemanticModelBuilder:
    """Build a minimal typed semantic layer from Stage 4 and Stage 5 outputs."""

    schema_version = "1.0"

    def __init__(self, classifier: SemanticClassifier | None = None):
        self._classifier = classifier

    def build(
        self,
        *,
        canonical_source_model: dict[str, Any],
        criteria_bank: dict[str, Any],
    ) -> dict[str, Any]:
        criteria = list(criteria_bank.get("criteria") or [])
        path_counts = Counter(self._merge_key(criterion) for criterion in criteria)
        nodes = [
            self._node_from_criterion(criterion, path_counts, canonical_source_model)
            for criterion in criteria
        ]
        relations = self._relations_for_nodes(nodes)
        document_id = (
            criteria_bank.get("meta", {}).get("document_id")
            or canonical_source_model.get("document_id")
            or ""
        )

        return {
            "meta": {
                "artifact_type": "assessment_semantic_model",
                "schema_version": self.schema_version,
                "document_id": document_id,
                "source_schema_versions": {
                    "canonical_source_model": canonical_source_model.get("schema_version", ""),
                    "criteria_bank": criteria_bank.get("meta", {}).get("schema_version", ""),
                },
                "node_count": len(nodes),
                "relation_count": len(relations),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "builder_version": "stage6-v0.1",
            },
            "source_context": {
                "document_class": canonical_source_model.get("document_class", ""),
                "model_structures": canonical_source_model.get("model_structures", []),
                "assessment_policy": canonical_source_model.get("assessment_policy", {}),
                "generation_policy": canonical_source_model.get("generation_policy", {}),
            },
            "nodes": nodes,
            "relations": relations,
            "review_required": [
                node["node_id"]
                for node in nodes
                if node["confidence"] < 0.65 or node["logic_operator"] == "unknown"
            ],
        }

    def _node_from_criterion(
        self,
        criterion: dict[str, Any],
        path_counts: Counter[str],
        canonical_source_model: dict[str, Any],
    ) -> dict[str, Any]:
        node_id = str(criterion.get("criterion_id", ""))
        text = self._node_text(criterion)
        merge_key = self._merge_key(criterion)
        rule_result = self._rule_classification(criterion, text, path_counts[merge_key])
        if not node_id or not text:
            rule_result["confidence"] = 0.5
            rule_result["review_required"] = True
        classification = self._classify(criterion, rule_result, canonical_source_model)
        node_type = classification["node_type"]
        clause_label = self._clause_label(criterion)
        source_clause = str(criterion.get("source_clause", "") or "")

        node = {
            "node_id": node_id,
            "node_type": node_type,
            "document_id": criterion.get("document_id", ""),
            "section_id": criterion.get("section_id", ""),
            "section_type": criterion.get("section_type", ""),
            "path": list(criterion.get("path") or []),
            "merge_group": self._merge_group_id(criterion),
            "level": criterion.get("level"),
            "level_label": criterion.get("level_label", ""),
            "clause_label": clause_label,
            "source_clause": source_clause,
            "display_label": self._display_label(source_clause, clause_label),
            "obligation_level": classification["obligation_level"],
            "logic_operator": classification["logic_operator"],
            "questionable": node_type in {"assessment_item", "evidence_requirement"},
            "source_refs": list(criterion.get("source_refs") or []),
            "original_text": criterion.get("original_text", ""),
            "atomic_text": criterion.get("atomic_text", ""),
            "normalized_text": criterion.get("normalized_text", ""),
            "evidence_type": criterion.get("evidence_type", ""),
            "parent_requirement_id": criterion.get("parent_requirement_id", ""),
            "confidence": classification["confidence"],
            "review_required": classification["review_required"],
            "classification_source": classification["classification_source"],
            "classification_reason": classification.get("classification_reason", ""),
            "classification_error": classification.get("classification_error", ""),
        }
        # is_required 原样透传（Stage 5 从 canonical model 的星号约束标记
        # 传下来的）；没有这个概念的 criterion 不写这个键，不能静默当 False。
        if criterion.get("is_required") is not None:
            node["is_required"] = criterion["is_required"]
        return node

    def _rule_classification(
        self,
        criterion: dict[str, Any],
        text: str,
        path_count: int,
    ) -> dict[str, Any]:
        node_type = self._node_type(criterion, text, path_count)
        confidence = 0.9 if node_type in {"assessment_item", "level_description"} else 0.75
        logic_operator = self._logic_operator(criterion)
        return {
            "node_type": node_type,
            "obligation_level": self._obligation_level(text),
            "logic_operator": logic_operator,
            "confidence": confidence,
            "review_required": confidence < 0.65 or logic_operator == "unknown",
            "classification_source": "rule",
        }

    def _classify(
        self,
        criterion: dict[str, Any],
        rule_result: dict[str, Any],
        canonical_source_model: dict[str, Any],
    ) -> dict[str, Any]:
        if self._classifier is None:
            return dict(rule_result)
        result = self._classifier.classify(
            criterion=criterion,
            rule_result=dict(rule_result),
            canonical_context=canonical_source_model,
        )
        merged = dict(rule_result)
        merged.update(result)
        return merged

    def _node_type(self, criterion: dict[str, Any], text: str, path_count: int) -> str:
        section_type = str(criterion.get("section_type", ""))
        if criterion.get("level") is not None and path_count > 1:
            return "level_description"
        if _CONSTRAINT_RE.search(text):
            return "constraint_rule"
        if _SCORING_RE.search(text):
            return "scoring_rule"
        if _APPLICABILITY_RE.search(text):
            return "applicability_rule"
        if "证据" in text or "证明材料" in text:
            return "evidence_requirement"
        if section_type == "weighted_indicator_tree":
            return "assessment_item"
        return "assessment_item"

    def _relations_for_nodes(self, nodes: list[dict[str, Any]]) -> list[dict[str, str]]:
        relations: list[dict[str, str]] = []
        seen: set[tuple[str, str, str]] = set()
        for node in nodes:
            section_id = str(node.get("section_id", ""))
            if section_id:
                self._add_relation(relations, seen, section_id, "contains", node["node_id"])
            merge_group = str(node.get("merge_group", ""))
            if merge_group:
                relation_type = "has_level" if node["node_type"] == "level_description" else "groups"
                self._add_relation(relations, seen, merge_group, relation_type, node["node_id"])
            parent_id = str(node.get("parent_requirement_id", ""))
            if parent_id and parent_id != node["node_id"]:
                self._add_relation(relations, seen, parent_id, "derives", node["node_id"])
        return relations

    @staticmethod
    def _add_relation(
        relations: list[dict[str, str]],
        seen: set[tuple[str, str, str]],
        source_id: str,
        relation_type: str,
        target_id: str,
    ) -> None:
        key = (source_id, relation_type, target_id)
        if key in seen:
            return
        seen.add(key)
        relations.append({
            "source_id": source_id,
            "relation_type": relation_type,
            "target_id": target_id,
        })

    @staticmethod
    def _node_text(criterion: dict[str, Any]) -> str:
        return str(
            criterion.get("atomic_text")
            or criterion.get("normalized_text")
            or criterion.get("original_text")
            or ""
        ).strip()

    @staticmethod
    def _clause_label(criterion: dict[str, Any]) -> str:
        clause_label = str(criterion.get("clause_label", "") or "").strip()
        if clause_label:
            return clause_label
        source_clause = str(criterion.get("source_clause", "") or "").strip()
        if source_clause:
            return source_clause
        text = SemanticModelBuilder._node_text(criterion)
        match = _LEADING_NUMERIC_MARKER_RE.match(text)
        return match.group(1) if match else ""

    @staticmethod
    def _display_label(source_clause: str, clause_label: str) -> str:
        source_clause = str(source_clause or "").strip()
        clause_label = str(clause_label or "").strip()
        if source_clause and clause_label and source_clause != clause_label:
            return f"{source_clause} {clause_label})"
        if clause_label.isdigit():
            return f"{clause_label}）"
        return clause_label or source_clause

    @staticmethod
    def _merge_key(criterion: dict[str, Any]) -> str:
        path = [str(part).strip() for part in (criterion.get("path") or []) if str(part).strip()]
        return "\x1f".join(path) or str(criterion.get("parent_requirement_id", ""))

    def _merge_group_id(self, criterion: dict[str, Any]) -> str:
        path = [self._slug(part) for part in (criterion.get("path") or []) if self._slug(part)]
        if path:
            return "MG_" + "__".join(path)
        parent_id = str(criterion.get("parent_requirement_id", "")).strip()
        return f"MG_{parent_id}" if parent_id else ""

    @staticmethod
    def _slug(value: Any) -> str:
        text = _SPACE_RE.sub("_", str(value or "").strip())
        text = re.sub(r"[^\w\u4e00-\u9fff]+", "_", text)
        return text.strip("_")

    @staticmethod
    def _obligation_level(text: str) -> str:
        stripped = text.strip()
        if re.search(r"必要时|如适用|视情况|适用时|where applicable|if applicable", stripped, re.I):
            return "conditional"
        if re.search(r"^应|必须|不得|shall|must|is required", stripped, re.I):
            return "required"
        if re.search(r"^宜|建议|should|recommended", stripped, re.I):
            return "recommended"
        if re.search(r"^可|可以|may|permitted|allowed", stripped, re.I):
            return "permitted"
        if re.search(r"^注|说明|示例|note|example", stripped, re.I):
            return "informative"
        return "unknown"

    @staticmethod
    def _logic_operator(criterion: dict[str, Any]) -> str:
        parent_text = str(criterion.get("parent_original_text", ""))
        connector = str(criterion.get("leading_connector", "") or "")
        if "至少" in parent_text:
            return "at_least_n"
        if "或" in connector or "或者" in parent_text:
            return "any"
        if criterion.get("parent_requirement_id"):
            return "all"
        return "unknown"
