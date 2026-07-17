"""
Stage 8.6：等级门禁试卷包构建器（LevelGatedExamPackBuilder）。

消耗 criteria_bank.yaml（已加载的 dict），产出 assessment_exam_pack.json：
level（等级门禁最外层分组）→ 按 criteria 的 path 字段递归建树（大类→
孩子→……，深度跟 path 本身走，不写死层数）→ 叶子节点挂 content（该节点
这一级的原文，clause 拆分出的多道题共享同一份 content）→ questions[]→
options[]。

每道题只保留试卷真正需要的字段，不摊平 criteria_bank 的内部记账字段
（split_strategy/normalization_status/normalization_error/normalized_text/
section_id/section_type/path 等）——path 已经用来建树，不需要在每道题上
再存一份。

weighted_indicator_tree（"数字化基础、管理及成效"）在 Stage 5 建
criteria_bank 时被显式跳过（不在 criteria 列表里），只存在于
assessment_blueprint.yaml 的 foundation_items——不是分级门禁结构（没有
level），传入可选的 blueprint 参数后，挂在跟 levels 平级的顶层字段
foundation_indicators 下，同样按 path（indicator_path 按 " > " 拆开）
建树。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

_POLISH_PROMPT_VERSION = "none"

# section_type 取值到 question_source 三档的映射——scenario_matrix 型条款
# 的 atomic_text 本身已经是可直接呈现的完整场景描述（SME 原文），其余
# section_type（domain_first_hierarchy/stage_first_hierarchy 等）是简短
# 规范性条文，需要套模板生成问题句。
_DOCUMENT_EXPLICIT_SECTION_TYPES = {"scenario_matrix"}

_REQUIREMENT_QUESTION_TEMPLATE = "是否满足以下要求：{text}"

# generated_from_requirement 题目没有原文自带选项，套用系统默认的四档
# 达标程度量表占位——具体内容化润色（结合条款原文写"较好满足/仅满足
# 某方面"这类描述）是单独一批 LLM 调用，今天只搭结构，不调 LLM。
_DEFAULT_FOUR_TIER_OPTIONS = [
    {"value": "fully_met", "label": "完全满足"},
    {"value": "partially_met", "label": "部分满足"},
    {"value": "minimally_met", "label": "少量满足"},
    {"value": "not_met", "label": "不满足"},
]

# document_explicit 题目是原文照用的场景描述（"是否符合下面这条描述"），
# 不是需要分级判断满足程度的规范性条文，跟 stage8_questionnaire_renderer.py
# 的 binary_check 用同一套是/否约定，不新造一套。
_DOCUMENT_EXPLICIT_OPTIONS = [
    {"value": "yes", "label": "是"},
    {"value": "no", "label": "否"},
]

# domains/foundation_indicators 是按 path 长度递归建的树，深度不固定
# （GBT39116/GBT36073/GBT43439/SME 是 1 层子节点即挂题，GBT45988/
# TAIITRE_10004 是 3 层）。写进 meta 自解释，避免消费方（前端/Stage 8.7
# 聚合层）假设固定深度、把 GBT45988/TAIITRE_10004 误判成空包。
_TREE_TRAVERSAL_NOTE = (
    "levels[].domains[] 和顶层 foundation_indicators[] 是按 path/"
    "indicator_path 递归建的树，深度不固定，不能假设固定层数。消费方必须"
    "沿 children[] 递归往下走，直到某个节点出现 questions 字段才是叶子——"
    "只读一两层就判断某份文档没有题目是错误的。"
)

_PROGRESSION_POLICY = {
    "mode": "level_gate",
    "source": "system_default",
    "passing_answer_values": ["fully_met", "partially_met", "yes"],
    "rule": "all_questions_in_current_level_must_pass",
}


class LevelGatedExamPackBuilder:
    """Build a level-gated exam pack from a criteria bank."""

    schema_version = "1.0"

    def build(
        self,
        criteria_bank: dict[str, Any],
        *,
        blueprint: dict[str, Any] | None = None,
        existing_exam_pack: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        criteria = list(criteria_bank.get("criteria") or [])
        bank_meta = criteria_bank.get("meta") or {}
        document_id = bank_meta.get("document_id", "")
        existing_by_question_id = self._index_existing_questions(existing_exam_pack)

        by_level: dict[int, list[dict[str, Any]]] = {}
        for criterion in criteria:
            by_level.setdefault(criterion.get("level"), []).append(criterion)

        levels = []
        for level in sorted(by_level):
            level_criteria = by_level[level]
            levels.append(
                {
                    "level": level,
                    "level_label": level_criteria[0].get("level_label", ""),
                    "domains": self._build_tree(
                        level_criteria, document_id, existing_by_question_id
                    ),
                }
            )

        foundation_items = list((blueprint or {}).get("foundation_items") or [])
        foundation_indicators = self._build_foundation_tree(
            foundation_items, existing_by_question_id
        )

        return {
            "meta": {
                "artifact_type": "assessment_exam_pack",
                "schema_version": self.schema_version,
                "document_id": bank_meta.get("document_id", ""),
                "tree_traversal_note": _TREE_TRAVERSAL_NOTE,
            },
            "progression_policy": dict(_PROGRESSION_POLICY),
            "levels": levels,
            "foundation_indicators": foundation_indicators,
        }

    def _build_tree(
        self,
        criteria: list[dict[str, Any]],
        document_id: str,
        existing_by_question_id: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
        order: list[tuple[str, ...]] = []
        for criterion in criteria:
            path = tuple(criterion.get("path") or [])
            if path not in groups:
                groups[path] = []
                order.append(path)
            groups[path].append(criterion)

        root: list[dict[str, Any]] = []
        node_by_prefix: dict[tuple[str, ...], dict[str, Any]] = {}

        for path in order:
            group_criteria = groups[path]
            siblings = root
            prefix: tuple[str, ...] = ()
            for depth, segment in enumerate(path):
                prefix = prefix + (segment,)
                node = node_by_prefix.get(prefix)
                if node is None:
                    node = {"name": segment}
                    node_by_prefix[prefix] = node
                    siblings.append(node)
                if depth == len(path) - 1:
                    node["content"] = group_criteria[0].get("original_text", "")
                    node["questions"] = [
                        self._build_question(
                            criterion,
                            document_id,
                            existing_by_question_id.get(criterion.get("criterion_id", "")),
                        )
                        for criterion in group_criteria
                    ]
                else:
                    node.setdefault("children", [])
                    siblings = node["children"]

        return root

    @staticmethod
    def _index_existing_questions(
        existing_exam_pack: dict[str, Any] | None,
    ) -> dict[str, dict[str, Any]]:
        if not existing_exam_pack:
            return {}

        def _walk(node: dict[str, Any]) -> list[dict[str, Any]]:
            if "questions" in node:
                return list(node["questions"])
            found: list[dict[str, Any]] = []
            for child in node.get("children") or []:
                found.extend(_walk(child))
            return found

        index: dict[str, dict[str, Any]] = {}
        for level_entry in existing_exam_pack.get("levels") or []:
            for domain in level_entry.get("domains") or []:
                for question in _walk(domain):
                    question_id = question.get("question_id")
                    if question_id:
                        index[question_id] = question
        for root in existing_exam_pack.get("foundation_indicators") or []:
            for question in _walk(root):
                question_id = question.get("question_id")
                if question_id:
                    index[question_id] = question
        return index

    def _build_foundation_tree(
        self,
        foundation_items: list[dict[str, Any]],
        existing_by_question_id: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """weighted_indicator_tree 内容（Stage 5 建 criteria_bank 时显式
        跳过，只存在于 blueprint.foundation_items）不是分级门禁结构——
        没有 level，跟 levels[] 平级挂在顶层。复用跟 criteria 一样的
        path 建树逻辑，path 用 indicator_path 按 " > " 拆开。"""
        groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
        order: list[tuple[str, ...]] = []
        for item in foundation_items:
            path = tuple(
                segment.strip()
                for segment in str(item.get("indicator_path") or "").split(">")
                if segment.strip()
            )
            if path not in groups:
                groups[path] = []
                order.append(path)
            groups[path].append(item)

        root: list[dict[str, Any]] = []
        node_by_prefix: dict[tuple[str, ...], dict[str, Any]] = {}

        for path in order:
            group_items = groups[path]
            siblings = root
            prefix: tuple[str, ...] = ()
            for depth, segment in enumerate(path):
                prefix = prefix + (segment,)
                node = node_by_prefix.get(prefix)
                if node is None:
                    node = {"name": segment}
                    node_by_prefix[prefix] = node
                    siblings.append(node)
                if depth == len(path) - 1:
                    node["questions"] = [
                        self._build_foundation_question(
                            item, existing_by_question_id.get(item.get("id", ""))
                        )
                        for item in group_items
                    ]
                else:
                    node.setdefault("children", [])
                    siblings = node["children"]

        return root

    def _build_foundation_question(
        self,
        item: dict[str, Any],
        existing_question: dict[str, Any] | None,
    ) -> dict[str, Any]:
        question = {
            "question_id": item.get("id", ""),
            "question_source": "document_explicit",
            "question_text": item.get("question", ""),
            "weight": item.get("weight", ""),
            "options": [
                {"value": str(index), "label": label}
                for index, label in enumerate(item.get("options") or [])
            ],
            "source_ref": item.get("source_ref") or {},
            "polish_status": "not_needed",
        }
        question["source_hash"] = self._foundation_source_hash(item)

        if existing_question is not None and existing_question.get("source_hash") == question["source_hash"]:
            return dict(existing_question)

        return question

    @staticmethod
    def _foundation_source_hash(item: dict[str, Any]) -> str:
        payload = {
            "id": item.get("id", ""),
            "indicator_path": item.get("indicator_path", ""),
            "weight": item.get("weight", ""),
            "question": item.get("question", ""),
            "options": item.get("options") or [],
            "source_ref": item.get("source_ref") or {},
        }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _build_question(
        self,
        criterion: dict[str, Any],
        document_id: str,
        existing_question: dict[str, Any] | None,
    ) -> dict[str, Any]:
        criterion_id = criterion.get("criterion_id", "")
        atomic_text = str(criterion.get("atomic_text") or "").strip()

        question: dict[str, Any] = {
            "question_id": criterion_id,
            "requirement_id": criterion.get("parent_requirement_id", ""),
            "evidence_type": criterion.get("evidence_type", ""),
            "source_refs": criterion.get("source_refs") or [],
        }

        if not atomic_text:
            question["question_source"] = "requires_review"
            question["requires_review"] = True
        else:
            section_type = criterion.get("section_type")
            if section_type in _DOCUMENT_EXPLICIT_SECTION_TYPES:
                question["question_source"] = "document_explicit"
                question["question_text"] = atomic_text
                question["options"] = [dict(option) for option in _DOCUMENT_EXPLICIT_OPTIONS]
                question["polish_status"] = "not_needed"
            else:
                question["question_source"] = "generated_from_requirement"
                question["question_text"] = _REQUIREMENT_QUESTION_TEMPLATE.format(text=atomic_text)
                question["options"] = [dict(option) for option in _DEFAULT_FOUR_TIER_OPTIONS]
                question["polish_status"] = "pending"

        question["source_hash"] = self._source_hash(
            criterion, document_id, question["question_source"]
        )

        if existing_question is not None and existing_question.get("source_hash") == question["source_hash"]:
            return dict(existing_question)

        return question

    @staticmethod
    def _source_hash(criterion: dict[str, Any], document_id: str, question_source: str) -> str:
        payload = {
            "document_id": document_id,
            "criterion_id": criterion.get("criterion_id", ""),
            "level": criterion.get("level"),
            "level_label": criterion.get("level_label", ""),
            "original_text": criterion.get("original_text", ""),
            "source_refs": criterion.get("source_refs") or [],
            "question_source": question_source,
            "polish_prompt_version": _POLISH_PROMPT_VERSION,
        }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
