"""
演示版 Legacy 原子核检查清单导出器。
将criteria_bank.yaml转换为草稿式检查清单问卷。这是一个
派生层，而非项目计划中定义的第6阶段语义模型。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any
import re


_END_PUNCTUATION = "。；;？?"
_MULTI_SPACE = re.compile(r"\s+")
_ANSWER_LABELS = {
    "yes": "已具备",
    "partial": "部分具备",
    "no": "不具备",
    "not_applicable": "不适用",
}
_EVIDENCE_PROMPTS = [
    (("制度", "规章", "流程", "规范", "标准"), "请提供制度文件、流程文件或管理办法等证明材料。"),
    (("系统", "截图", "功能"), "请提供系统截图、功能说明或操作记录。"),
    (("数据", "报表", "记录"), "请提供数据报表、系统记录或台账。"),
    (("岗位", "职责", "培训", "人员"), "请提供岗位职责文件、培训记录或人员任命材料。"),
    (("财务", "预算", "资金"), "请提供预算文件、财务凭证或投入记录。"),
    (("设备", "资产"), "请提供设备清单、资产台账或现场照片。"),
    (("安全", "审计"), "请提供安全策略、权限配置或审计记录。"),
]


class AtomicChecklistExporter:
    """Build one draft assessment question for each atomic criterion."""

    def build(self, criteria_bank: dict[str, Any]) -> dict[str, Any]:
        bank = deepcopy(criteria_bank)
        meta = bank.get("meta", {})
        criteria = bank.get("criteria", [])
        questions = [
            self._question_from_criterion(idx, criterion)
            for idx, criterion in enumerate(criteria, start=1)
        ]

        return {
            "meta": {
                "document_id": meta.get("document_id", ""),
                "schema_version": "1.0",
                "source_schema_version": meta.get("schema_version", ""),
                "source_criterion_count": len(criteria),
                "question_count": len(questions),
                "scoring_included": False,
                "generation_note": "MVP问卷仅生成问题和证据要求，不包含评分公式。",
            },
            "answer_scale": [
                {"value": "yes", "label": "是"},
                {"value": "partial", "label": "部分满足"},
                {"value": "no", "label": "否"},
                {"value": "not_applicable", "label": "不适用"},
            ],
            "questions": questions,
        }

    def _question_from_criterion(
        self,
        index: int,
        criterion: dict[str, Any],
    ) -> dict[str, Any]:
        evidence_type = self._clean(criterion.get("evidence_type", "")) or "相关证明材料"
        question_text = self._build_question_text(criterion)
        return {
            "question_id": f"Q_{index:04d}",
            "criterion_id": criterion.get("criterion_id", ""),
            "parent_requirement_id": criterion.get("parent_requirement_id", ""),
            "document_id": criterion.get("document_id", ""),
            "section_id": criterion.get("section_id", ""),
            "section_type": criterion.get("section_type", ""),
            "dimension_path": list(criterion.get("path") or []),
            "level": criterion.get("level"),
            "level_label": criterion.get("level_label", ""),
            "question_text": question_text,
            "answer_type": "yes_partial_no_na_with_evidence",
            "required_evidence": f"请提供{evidence_type}。",
            "evidence_type": evidence_type,
            "original_requirement": criterion.get("original_text", ""),
            "atomic_text": criterion.get("atomic_text", ""),
            "normalized_text": criterion.get("normalized_text", ""),
            "source_refs": list(criterion.get("source_refs") or []),
            "presentation": self._build_presentation(
                criterion=criterion,
                question_text=question_text,
                evidence_type=evidence_type,
            ),
            "review_status": "draft",
        }

    def _build_question_text(self, criterion: dict[str, Any]) -> str:
        text = self._clean(
            criterion.get("normalized_text")
            or criterion.get("atomic_text")
            or criterion.get("original_text")
        )
        if not text:
            return "是否满足该项要求？"

        if text.endswith(("？", "?")):
            return text[:-1].strip() + "？"

        text = text.rstrip(_END_PUNCTUATION).strip()
        if text.startswith("是否"):
            return f"{text}？"

        if self._is_structured_long_requirement(text):
            return f"企业是否满足以下要求：{text}？"

        text = re.sub(r"^企业应", "", text).strip()
        text = re.sub(r"^应当?", "", text).strip()
        if text.startswith(("已", "具备", "实现", "形成", "建立", "制定", "开展", "完成")):
            return f"是否已{text[1:] if text.startswith('已') else text}？"
        return f"是否已{text}？"

    def _is_structured_long_requirement(self, text: str) -> bool:
        if len(text) >= 45 and "；" in text:
            return True
        return bool(re.match(r"^\d+\s*档[；;]", text))

    def _build_presentation(
        self,
        criterion: dict[str, Any],
        question_text: str,
        evidence_type: str,
    ) -> dict[str, Any]:
        path = [self._clean(part) for part in (criterion.get("path") or []) if self._clean(part)]
        level_label = self._clean(criterion.get("level_label", ""))
        topic = path[-1] if path else "该项要求"
        dimension = path[0] if path else ""
        title_parts = path + ([level_label] if level_label else [])

        source_text = self._clean(
            criterion.get("atomic_text")
            or criterion.get("normalized_text")
            or criterion.get("original_text")
        )
        return {
            "track": self._track_for(criterion),
            "title": " / ".join(title_parts) if title_parts else "评估问题",
            "context": {
                "dimension": dimension,
                "topic": topic,
                "level": criterion.get("level"),
                "level_label": level_label,
            },
            "prompt": self._presentation_prompt(source_text, question_text),
            "checklist": self._build_checklist(source_text, question_text),
            "answer_guide": {
                "type": "yes_partial_no_na_with_evidence",
                "labels": dict(_ANSWER_LABELS),
            },
            "evidence_prompt": self._evidence_prompt(evidence_type),
            "interviewer_hint": (
                f"重点围绕“{topic}”核实是否有正式材料、实际执行记录和负责人。"
            ),
            "source_requirement": source_text,
        }

    def _track_for(self, criterion: dict[str, Any]) -> str:
        section_type = str(criterion.get("section_type", ""))
        if section_type == "weighted_indicator_tree":
            return "evidence_collection"
        return "rating"

    def _build_checklist(self, source_text: str, question_text: str) -> list[str]:
        text = source_text.rstrip(_END_PUNCTUATION).strip()
        if not text:
            return [question_text]
        parts = [
            self._clean(part).rstrip(_END_PUNCTUATION).strip()
            for part in re.split(r"[；;。]", text)
            if self._clean(part).rstrip(_END_PUNCTUATION).strip()
        ]
        if len(parts) >= 2:
            return parts
        return [self._checklist_item_from_text(text)]

    def _presentation_prompt(self, source_text: str, question_text: str) -> str:
        if self._is_structured_long_requirement(source_text):
            return "企业是否满足以下要求？"
        return question_text

    def _checklist_item_from_text(self, text: str) -> str:
        item = self._clean(text).rstrip(_END_PUNCTUATION).strip()
        item = re.sub(r"^企业应", "", item).strip()
        item = re.sub(r"^应当?", "", item).strip()
        item = re.sub(r"^是否已?", "", item).strip()
        return item or "核实该项要求"

    def _evidence_prompt(self, evidence_type: str) -> str:
        for keywords, prompt in _EVIDENCE_PROMPTS:
            if any(keyword in evidence_type for keyword in keywords):
                return prompt
        return "请提供书面说明、现场记录或相关证明材料。"

    @staticmethod
    def _clean(text: Any) -> str:
        cleaned = str(text or "").replace("\r", " ").replace("\n", " ")
        cleaned = _MULTI_SPACE.sub(" ", cleaned).strip()
        return re.sub(r"^[)）]\s*", "", cleaned).strip()


QuestionnaireBuilder = AtomicChecklistExporter
