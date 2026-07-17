"""
Stage 6.5: semantic model validation.
"""

from __future__ import annotations

from typing import Any


class SemanticModelValidator:
    """Validate the minimal Stage 6 semantic model contract."""

    def validate(self, semantic_model: dict[str, Any]) -> dict[str, Any]:
        nodes = list(semantic_model.get("nodes") or [])
        relations = list(semantic_model.get("relations") or [])
        issues: list[dict[str, Any]] = []
        publish_blockers: list[dict[str, Any]] = []

        node_ids: set[str] = set()
        for index, node in enumerate(nodes):
            node_id = str(node.get("node_id", ""))
            location = f"nodes[{index}]"
            if not node_id:
                issues.append(self._issue("NODE_ID_MISSING", "node_id is required", location, "error"))
                continue
            if node_id in node_ids:
                issues.append(self._issue("NODE_ID_DUPLICATE", f"duplicate node_id: {node_id}", location, "error"))
            node_ids.add(node_id)

            if not node.get("node_type"):
                issues.append(self._issue("NODE_TYPE_MISSING", "node_type is required", location, "error"))
            if not node.get("source_refs"):
                issues.append(self._issue("SOURCE_REFS_MISSING", "source_refs is required", location, "error"))
            if node.get("node_type") == "scoring_rule" and node.get("questionable") is True:
                issues.append(
                    self._issue(
                        "SCORING_RULE_QUESTIONABLE",
                        "scoring_rule nodes must not be emitted as questions",
                        location,
                        "error",
                    )
                )
            if node.get("logic_operator") == "unknown":
                issue = self._issue(
                    "LOGIC_OPERATOR_UNKNOWN",
                    "unknown logic_operator requires review before release",
                    location,
                    "warning",
                )
                issues.append(issue)
                publish_blockers.append(issue)
            if node.get("classification_source") == "rule_fallback":
                issue = self._issue(
                    "CLASSIFICATION_FALLBACK",
                    "LLM classification fell back to rule result and requires review before publish",
                    location,
                    "warning",
                )
                issues.append(issue)
                publish_blockers.append(issue)
            try:
                confidence = float(node.get("confidence", 0.0))
            except (TypeError, ValueError):
                confidence = 0.0
            if confidence < 0.65:
                issue = self._issue(
                    "LOW_CONFIDENCE_CLASSIFICATION",
                    "classification confidence is below publish threshold",
                    location,
                    "warning",
                )
                issues.append(issue)
                publish_blockers.append(issue)

        for index, relation in enumerate(relations):
            location = f"relations[{index}]"
            if not relation.get("source_id") or not relation.get("target_id"):
                issues.append(self._issue("RELATION_ENDPOINT_MISSING", "relation endpoints are required", location, "error"))
            target_id = str(relation.get("target_id", ""))
            if target_id and target_id not in node_ids:
                issues.append(self._issue("RELATION_TARGET_MISSING", f"relation target does not exist: {target_id}", location, "error"))

        error_count = sum(1 for issue in issues if issue["severity"] == "error")
        warning_count = sum(1 for issue in issues if issue["severity"] == "warning")
        return {
            "status": "failed" if error_count else "passed",
            "publishable": error_count == 0 and not publish_blockers,
            "summary": {
                "node_count": len(nodes),
                "relation_count": len(relations),
                "error_count": error_count,
                "warning_count": warning_count,
                "publish_blocker_count": len(publish_blockers),
            },
            "publish_blockers": publish_blockers,
            "issues": issues,
        }

    @staticmethod
    def _issue(code: str, message: str, location: str, severity: str) -> dict[str, str]:
        return {
            "code": code,
            "message": message,
            "location": location,
            "severity": severity,
        }
