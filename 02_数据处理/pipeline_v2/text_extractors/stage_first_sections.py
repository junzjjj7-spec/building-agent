from __future__ import annotations

import re
from dataclasses import replace

from contracts import AnnotatedContentBlock, RawContentBlock
from utils.stable_id import requirement_id


_NUMBER_PREFIX_RE = re.compile(r"^\s*\d+(?:\.\d+)*\s*")
_CLAUSE_PREFIX_RE = re.compile(r"^\s*([a-zA-Z]|\d+|[一二三四五六七八九十]+)\s*[)）]\s*")
_INTRO_SUFFIXES = ("包括但不限于：", "包括但不限于:")
_TOP_LEVEL_STAGE = {
    "2": ("规范级", "level_1", 1),
    "3": ("场景级", "level_2", 2),
    "4": ("领域级", "level_3", 3),
    "5": ("平台级", "level_4", 4),
    "6": ("生态级", "level_5", 5),
}


class StageFirstRequirementAnnotator:
    """Annotate T/AIITRE-style stage-first body clauses for Stage 4."""

    def __init__(self, document_id: str):
        self._document_id = document_id

    def annotate(
        self,
        blocks: list[RawContentBlock],
        target_chapter: str = "5",
    ) -> list[AnnotatedContentBlock]:
        headings: dict[str, RawContentBlock] = {}
        current_heading = ""
        current_requirement: RawContentBlock | None = None
        results: list[AnnotatedContentBlock] = []

        for block in blocks:
            if block.heading_number:
                headings[block.heading_number] = block
                current_heading = block.heading_number
                current_requirement = None
                continue

            if not current_heading.startswith(f"{target_chapter}."):
                current_requirement = None
                continue

            if self._is_requirement_clause(block):
                annotated = self._make_annotated_block(block, current_heading, headings)
                if annotated is not None:
                    results.append(annotated)
                    current_requirement = block
                continue

            if current_requirement and self._is_continuation(block):
                current_requirement.text = f"{current_requirement.text}{block.text.strip()}"
                results[-1] = replace(
                    results[-1],
                    text=current_requirement.text,
                    node_id=self._requirement_node_id(
                        current_requirement,
                        current_heading,
                        headings,
                    ),
                )

        return results

    @staticmethod
    def _is_requirement_clause(block: RawContentBlock) -> bool:
        return bool(block.text.strip() and (
            block.clause_label or _CLAUSE_PREFIX_RE.match(block.text)
        ))

    @staticmethod
    def _is_continuation(block: RawContentBlock) -> bool:
        text = block.text.strip()
        if not text:
            return False
        if block.heading_level or block.heading_number or block.clause_label:
            return False
        if text.startswith("注"):
            return False
        if text.endswith(_INTRO_SUFFIXES):
            return False
        return True

    def _make_annotated_block(
        self,
        block: RawContentBlock,
        heading_number: str,
        headings: dict[str, RawContentBlock],
    ) -> AnnotatedContentBlock | None:
        stage = self._stage_for_heading(heading_number)
        domain_number = self._ancestor_heading_number(heading_number, 3)
        subdomain_number = self._ancestor_heading_number(heading_number, 4)
        domain_block = headings.get(domain_number)
        subdomain_block = headings.get(subdomain_number)

        if stage is None or domain_block is None or subdomain_block is None:
            return None

        stage_name, stage_code, _ = stage
        domain = self._strip_number_prefix(domain_block.text)
        subdomain = self._strip_number_prefix(subdomain_block.text)
        heading_path = [
            headings[number].text
            for number in self._heading_path_numbers(subdomain_number)
            if number in headings
        ]
        clause_label = self._clause_label(block)
        node_id = self._requirement_node_id(block, heading_number, headings)

        return AnnotatedContentBlock(
            block_id=block.block_id,
            block_type="requirement_clause",
            text=block.text,
            page=block.page,
            heading_number=heading_number,
            heading_path=heading_path,
            maturity_stage=stage_name,
            maturity_stage_code=stage_code,
            evaluation_domain=domain,
            evaluation_subdomain=subdomain,
            clause_label=clause_label,
            node_id=node_id,
            semantic_type="MaturityRequirement",
            annotation_confidence=0.95,
            annotation_issues=[],
        )

    def _requirement_node_id(
        self,
        block: RawContentBlock,
        heading_number: str,
        headings: dict[str, RawContentBlock],
    ) -> str:
        stage = self._stage_for_heading(heading_number)
        domain_number = self._ancestor_heading_number(heading_number, 3)
        subdomain_number = self._ancestor_heading_number(heading_number, 4)
        domain_block = headings.get(domain_number)
        subdomain_block = headings.get(subdomain_number)

        if stage is None or domain_block is None or subdomain_block is None:
            return block.block_id

        return requirement_id(
            self._document_id,
            stage[1],
            self._strip_number_prefix(domain_block.text),
            self._strip_number_prefix(subdomain_block.text),
            heading_number,
            self._clause_label(block) or block.block_id,
        )

    @staticmethod
    def _clause_label(block: RawContentBlock) -> str:
        if block.clause_label:
            return block.clause_label
        match = _CLAUSE_PREFIX_RE.match(block.text)
        return match.group(1).lower() if match else ""

    @staticmethod
    def _stage_for_heading(heading_number: str) -> tuple[str, str, int] | None:
        parts = heading_number.split(".")
        if len(parts) < 2 or parts[0] != "5":
            return None
        return _TOP_LEVEL_STAGE.get(parts[1])

    @staticmethod
    def _ancestor_heading_number(heading_number: str, depth: int) -> str:
        parts = heading_number.split(".")
        if len(parts) < depth:
            return ""
        return ".".join(parts[:depth])

    @staticmethod
    def _heading_path_numbers(heading_number: str) -> list[str]:
        parts = heading_number.split(".")
        return [".".join(parts[:idx]) for idx in range(3, len(parts) + 1)]

    @staticmethod
    def _strip_number_prefix(text: str) -> str:
        return _NUMBER_PREFIX_RE.sub("", str(text or "")).strip()
