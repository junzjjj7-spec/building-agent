from __future__ import annotations

import re
from dataclasses import dataclass

from contracts import RawContentBlock
from text_extractors.ability_sections import AbilitySection
from utils.stable_id import stable_id


_INLINE_TAG_RE = re.compile(r"</?sub>")
_SPACE_RE = re.compile(r"\s+")
_CLAUSE_PREFIX_RE = re.compile(r"^([a-zA-Z]|\d+|[一二三四五六七八九十]+)\s*[)）\.、]\s*")

_LEVEL_LABELS = [
    (1, "初始级", ("initial",)),
    (2, "受管理级", ("managed",)),
    (3, "稳健级", ("robust", "defined")),
    (4, "量化管理级", ("quantitative",)),
    (5, "优化级", ("optimized", "optimised")),
]
_INTRO_TEXTS = {"能力等级标准如下"}


@dataclass
class TextCriterion:
    criterion_id: str
    document_id: str
    heading_number: str
    heading_text: str
    level_order: int
    level_label: str
    original_text: str
    normalized_text: str
    clause_label: str
    source: dict
    overview_text: str = ""


class CriteriaExtractor:
    def __init__(self, document_id: str):
        self._document_id = document_id

    def extract(self, sections: list[AbilitySection]) -> list[TextCriterion]:
        criteria: list[TextCriterion] = []

        for section in sections:
            current_level: tuple[int, str] | None = None
            for block in section.content_blocks:
                text = self._clean_text(block.text)
                if not text or text in _INTRO_TEXTS:
                    continue

                level = self._match_level_heading(text)
                if level is not None:
                    current_level = level
                    continue

                if current_level is None:
                    continue

                clause_label, original_text = self._strip_clause_label(text)
                if not original_text:
                    continue

                level_order, level_label = current_level
                criteria.append(
                    TextCriterion(
                        criterion_id=self._criterion_id(
                            section,
                            level_order,
                            block.block_id,
                            clause_label,
                            original_text,
                        ),
                        document_id=self._document_id,
                        heading_number=section.heading_number,
                        heading_text=section.heading_text,
                        level_order=level_order,
                        level_label=level_label,
                        original_text=original_text,
                        normalized_text=original_text,
                        clause_label=clause_label,
                        overview_text=section.overview_text,
                        source={
                            "source_type": "mineru_content",
                            "block_id": block.block_id,
                            "page": block.page,
                            "heading_number": section.heading_number,
                            "heading_path": list(section.heading_path),
                        },
                    )
                )

        return criteria

    def _criterion_id(
        self,
        section: AbilitySection,
        level_order: int,
        block_id: str,
        clause_label: str,
        original_text: str,
    ) -> str:
        return stable_id(
            self._document_id,
            section.heading_number,
            str(level_order),
            block_id,
            clause_label,
            original_text[:60],
            prefix="CRIT",
        )

    @staticmethod
    def _clean_text(text: str) -> str:
        cleaned = _INLINE_TAG_RE.sub("", str(text or ""))
        cleaned = cleaned.replace("，", " ")
        cleaned = cleaned.replace(",", " ")
        cleaned = cleaned.replace(":", " ")
        cleaned = cleaned.replace("：", " ")
        cleaned = cleaned.replace(";", " ")
        cleaned = cleaned.replace("；", " ")
        return _SPACE_RE.sub(" ", cleaned).strip()

    @staticmethod
    def _match_level_heading(text: str) -> tuple[int, str] | None:
        lowered = text.lower()
        for order, label, aliases in _LEVEL_LABELS:
            if label in text:
                return order, label
            if any(alias in lowered for alias in aliases):
                return order, label
        return None

    @staticmethod
    def _strip_clause_label(text: str) -> tuple[str, str]:
        match = _CLAUSE_PREFIX_RE.match(text)
        if not match:
            return "", text.strip()
        return match.group(1).lower(), text[match.end():].strip()
