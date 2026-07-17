"""
第8阶段：人类可读的问卷呈现器。
此阶段消耗第7阶段的评估蓝图，并使其可填写问卷文本。它不会改变蓝图结构，重新分类
节点或调用LLM。
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any


class QuestionnaireRenderer:
    """Render a human-readable questionnaire from an assessment blueprint."""

    schema_version = "1.0"

    def render(self, blueprint: dict[str, Any]) -> dict[str, Any]:
        sections = [self._render_section(section) for section in blueprint.get("sections") or []]
        question_count = sum(
            len(group.get("questions") or [])
            for section in sections
            for group in section.get("groups") or []
        )
        group_count = sum(len(section.get("groups") or []) for section in sections)
        meta = blueprint.get("meta") or {}

        if self._is_two_part_assessment_blueprint(blueprint):
            return self._render_sme_audit_view(
                blueprint=blueprint,
                rendered_sections=sections,
            )

        return {
            "meta": {
                "artifact_type": "assessment_questionnaire",
                "schema_version": self.schema_version,
                "document_id": meta.get("document_id", ""),
                "source_artifact_type": meta.get("artifact_type", ""),
                "source_schema_version": meta.get("schema_version", ""),
                "section_count": len(sections),
                "group_count": group_count,
                "question_count": question_count,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "renderer_version": "stage8-v0.1",
            },
            "sections": sections,
        }

    @staticmethod
    def _is_two_part_assessment_blueprint(blueprint: dict[str, Any]) -> bool:
        foundation_items = blueprint.get("foundation_items") or []
        if not foundation_items:
            return False
        for section in blueprint.get("sections") or []:
            for group in section.get("groups") or []:
                for question in group.get("questions") or []:
                    if question.get("question_type") == "maturity_scale":
                        return True
        return False

    def _render_sme_audit_view(
        self,
        *,
        blueprint: dict[str, Any],
        rendered_sections: list[dict[str, Any]],
    ) -> dict[str, Any]:
        meta = blueprint.get("meta") or {}
        operation_groups = self._sme_operation_groups(rendered_sections)
        scenario_count = sum(
            len(group.get("scenarios") or [])
            for key, group in operation_groups.items()
            if key not in {"title", "scoring_note"}
        )
        foundation_items = deepcopy(blueprint.get("foundation_items") or [])
        generated_at = datetime.now(timezone.utc).date().isoformat()

        return {
            "meta": {
                "artifact_type": "assessment_questionnaire",
                "schema_version": self.schema_version,
                "document_id": meta.get("document_id", ""),
                "title": meta.get("title") or meta.get("document_id") or "",
                "generated_at": generated_at,
                "source_artifact_type": meta.get("artifact_type", ""),
                "total_sections": 2,
                "total_questions": len(foundation_items),
                "operation_scenario_count": scenario_count,
                "readable_item_count": scenario_count + len(foundation_items),
                "renderer_version": "stage8-sme-v0.1",
            },
            "section_1_operations": operation_groups,
            "section_2_foundation": {
                "title": "数字化基础、管理及成效",
                "scoring_note": "满分100分，按权重计算",
                "items": foundation_items,
            },
        }

    def _sme_operation_groups(
        self,
        rendered_sections: list[dict[str, Any]],
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "title": "数字化经营",
            "scoring_note": "通过场景覆盖数量和各场景等级综合判定",
        }
        used_keys: set[str] = set()
        for section in rendered_sections:
            if self._is_reference_factor_section(section):
                continue
            scenarios = self._sme_scenarios_for_section(section)
            if not scenarios:
                continue
            key = self._sme_section_key(section, len(used_keys) + 1)
            if key in used_keys:
                key = f"{key}_{len(used_keys) + 1}"
            used_keys.add(key)
            result[key] = {
                "title": section.get("title", ""),
                "scenarios": scenarios,
            }
        return result

    def _sme_scenarios_for_section(self, section: dict[str, Any]) -> list[dict[str, Any]]:
        scenarios: list[dict[str, Any]] = []
        for group in section.get("groups") or []:
            for question in group.get("questions") or []:
                if question.get("question_type") != "maturity_scale":
                    continue
                options = question.get("options") or []
                if not options or self._is_reference_factor_question(question):
                    continue
                scenario = {
                    "scenario": question.get("title") or group.get("title", ""),
                    "constraint": self._is_required_scenario(question, group),
                    "levels": {
                        str(option.get("label") or option.get("level_label") or option.get("value")): option.get("text", "")
                        for option in options
                        if option.get("text")
                    },
                    "_debug": {
                        "question_id": question.get("question_id", ""),
                        "merge_group": question.get("merge_group", ""),
                        "source_node_ids": list(question.get("source_node_ids") or []),
                        "option_source_node_ids": [
                            option.get("source_node_id", "")
                            for option in options
                            if option.get("source_node_id")
                        ],
                    },
                }
                scenarios.append(scenario)
        return scenarios

    @staticmethod
    def _is_reference_factor_section(section: dict[str, Any]) -> bool:
        text = " ".join(
            [
                str(section.get("title", "")),
                *[
                    str(group.get("title", ""))
                    for group in section.get("groups") or []
                ],
            ]
        )
        return any(token in text for token in ("高炉煤气", "热力", "电力", "原煤", "万立方米", "百万千焦", "万千瓦时"))

    @staticmethod
    def _is_reference_factor_question(question: dict[str, Any]) -> bool:
        text = " ".join(
            str(option.get("text", ""))
            for option in question.get("options") or []
        )
        return "标准煤" in text or "吨标准煤" in text

    @staticmethod
    def _is_required_scenario(question: dict[str, Any], group: dict[str, Any]) -> bool:
        if "constraint" in question:
            return bool(question.get("constraint"))
        text = f"{question.get('title', '')}{group.get('title', '')}"
        return "*" in text or "必选" in text or "约束" in text

    @staticmethod
    def _sme_section_key(section: dict[str, Any], fallback_index: int) -> str:
        """板块 key 直接用 section 自带的 section_id——Stage 7 已经保证它
        稳定唯一，不需要另外把中文板块标题翻译成英文名。之前按具体标题
        文字维护一份 5 条映射表，换一份板块名字不同的两段式文档就会
        匹配不上、退化成清洗后的原始标题字面量，而不是真正稳定的 key。"""
        section_id = str(section.get("section_id") or "").strip()
        if section_id:
            return section_id
        return f"group_{fallback_index:02d}"

    def _render_section(self, section: dict[str, Any]) -> dict[str, Any]:
        return {
            "section_id": section.get("section_id", ""),
            "title": section.get("title", ""),
            "groups": [
                self._render_group(group)
                for group in section.get("groups") or []
            ],
        }

    def _render_group(self, group: dict[str, Any]) -> dict[str, Any]:
        return {
            "group_id": group.get("group_id", ""),
            "title": group.get("title", ""),
            "questions": [
                self._render_question(question)
                for question in group.get("questions") or []
            ],
            "rules": deepcopy(group.get("rules") or []),
            "scoring_bindings": deepcopy(group.get("scoring_bindings") or []),
        }

    def _render_question(self, question: dict[str, Any]) -> dict[str, Any]:
        question_type = str(question.get("question_type", ""))
        if question_type == "maturity_scale":
            return self._render_maturity_scale(question)
        if question_type == "binary_check":
            return self._render_binary_check(question)
        if question_type == "evidence_check":
            return self._render_evidence_check(question)
        return self._render_passthrough_question(question)

    def _render_maturity_scale(self, question: dict[str, Any]) -> dict[str, Any]:
        title = self._title(question)
        rendered = {
            "question_id": question.get("question_id", ""),
            "question_type": "maturity_scale",
            "title": title,
            "prompt": f"请选择“{title}”最符合当前实际情况的等级。",
            "response_type": "single_choice",
            "merge_group": question.get("merge_group", ""),
            "source_node_ids": list(question.get("source_node_ids") or []),
            "options": [
                self._render_maturity_option(option)
                for option in question.get("options") or []
            ],
        }
        if "constraint" in question:
            rendered["constraint"] = bool(question.get("constraint"))
            constraint_source = str(question.get("constraint_source") or "")
            if constraint_source:
                rendered["constraint_source"] = constraint_source
        return rendered

    def _render_maturity_option(self, option: dict[str, Any]) -> dict[str, Any]:
        level = option.get("level")
        level_label = str(option.get("level_label") or "")
        return {
            "value": level,
            "label": level_label or str(level or ""),
            "text": option.get("text", ""),
            "evidence_type": option.get("evidence_type", ""),
            "source_node_id": option.get("source_node_id", ""),
            "source_refs": deepcopy(option.get("source_refs") or []),
        }

    def _render_binary_check(self, question: dict[str, Any]) -> dict[str, Any]:
        title = self._title(question)
        text = str(question.get("text") or "").strip()
        prompt = f"是否满足“{title}”要求？"
        if text:
            prompt = f"{prompt} {text}"
        return {
            "question_id": question.get("question_id", ""),
            "question_type": "binary_check",
            "title": title,
            "prompt": prompt,
            "response_type": "single_choice",
            "answer_options": [
                {"value": "yes", "label": "是"},
                {"value": "no", "label": "否"},
            ],
            "text": question.get("text", ""),
            "source_node_id": question.get("source_node_id", ""),
            "source_refs": deepcopy(question.get("source_refs") or []),
            "evidence_type": question.get("evidence_type", ""),
        }

    def _render_evidence_check(self, question: dict[str, Any]) -> dict[str, Any]:
        title = self._title(question)
        evidence_type = str(question.get("evidence_type") or "").strip()
        text = str(question.get("text") or "").strip()
        evidence_hint = evidence_type or text or title
        return {
            "question_id": question.get("question_id", ""),
            "question_type": "evidence_check",
            "title": title,
            "prompt": f"请上传或说明“{title}”相关证据：{evidence_hint}",
            "response_type": "evidence",
            "evidence_type": question.get("evidence_type", ""),
            "text": question.get("text", ""),
            "source_node_id": question.get("source_node_id", ""),
            "source_refs": deepcopy(question.get("source_refs") or []),
        }

    def _render_passthrough_question(self, question: dict[str, Any]) -> dict[str, Any]:
        rendered = deepcopy(question)
        rendered.setdefault("prompt", self._title(question))
        rendered.setdefault("response_type", "unknown")
        return rendered

    @staticmethod
    def _title(question: dict[str, Any]) -> str:
        return str(
            question.get("title")
            or question.get("text")
            or question.get("question_id")
            or "未命名题目"
        )
