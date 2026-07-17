from __future__ import annotations

import re
from collections import OrderedDict
from typing import Iterable

from contracts import AnnotatedContentBlock, GenericSection, SectionType
from utils.stable_id import stable_id


_NUMBER_PREFIX_RE = re.compile(r"^\s*\d+(?:\.\d+)*\s*")

# GB/T 1.1《标准化工作导则》规定"注"是对正文的解释性说明，属于非规范性
# 资料，不是要求条款本身——"注："/"注1："/"注2："等开头的段落要在提取
# 阶段就排除，不能混进 original_text（真实样本，GBT45988）。
_NOTE_PREFIX_RE = re.compile(r"^\s*注\d*\s*[:：]")


class ManagementRequirementsTextBuilder:
    """Build management_requirements sections from annotated body blocks."""

    def __init__(self, document_id: str, section_id: str):
        self._doc_id = document_id
        self._section_id = section_id

    def build(self, blocks: Iterable[AnnotatedContentBlock]) -> GenericSection:
        blocks = list(blocks)
        chapter_titles, inferred_titles = self._chapter_titles(blocks)
        domains: OrderedDict[str, dict] = OrderedDict()

        for block in blocks:
            if not self._is_requirement_block(block):
                continue
            text = str(block.text or "").strip()
            if not text:
                continue

            domain_name = self._domain_name(block, chapter_titles, inferred_titles)
            subdomain_name = self._subdomain_name(block)
            clause = self._source_clause(block)

            domain = domains.setdefault(
                domain_name,
                {
                    "name": domain_name,
                    "domain_id": stable_id(self._doc_id, domain_name, prefix="DOM"),
                    "subdomains": [],
                },
            )
            subdomain = self._find_subdomain(domain, subdomain_name)
            if subdomain is None:
                subdomain = {
                    "name": subdomain_name,
                    "subdomain_id": stable_id(
                        self._doc_id, domain_name, subdomain_name, prefix="SUB"
                    ),
                    "requirements": [],
                }
                domain["subdomains"].append(subdomain)

            requirement = self._find_requirement(subdomain, clause)
            labelled_text = self._labelled_text(block)
            source_ref = self._source_ref(block)
            if requirement is None:
                subdomain["requirements"].append(
                    {
                        "requirement_id": stable_id(
                            self._doc_id, domain_name, subdomain_name, clause,
                            prefix="MREQ",
                        ),
                        "clause": clause,
                        "original_text": labelled_text,
                        "normalized_text": labelled_text,
                        "source_refs": [source_ref],
                    }
                )
            else:
                requirement["original_text"] = self._append_text(
                    requirement.get("original_text", ""), labelled_text
                )
                requirement["normalized_text"] = self._append_text(
                    requirement.get("normalized_text", ""), labelled_text
                )
                requirement.setdefault("source_refs", []).append(source_ref)

        return GenericSection(
            section_id=self._section_id,
            section_type=SectionType.MANAGEMENT_REQUIREMENTS,
            raw_data={
                "domains": list(domains.values()),
                "criteria_count": self._requirement_count(domains.values()),
                "source": "annotated_content_blocks",
            },
        )

    @staticmethod
    def _is_requirement_block(block: AnnotatedContentBlock) -> bool:
        if block.block_type in {"section_heading", "other"}:
            return False
        if _NOTE_PREFIX_RE.match(str(block.text or "")):
            return False
        return bool(block.heading_path or block.heading_number)

    @classmethod
    def _domain_name(
        cls,
        block: AnnotatedContentBlock,
        chapter_titles: dict[str, str],
        inferred_titles: dict[str, str],
    ) -> str:
        path = block.heading_path or []
        clause = cls._source_clause(block)
        top = clause.split(".")[0] if clause else ""
        if top and top in chapter_titles:
            return chapter_titles[top]

        if path:
            current_heading = str(path[-1] or "").strip()
            if current_heading in inferred_titles:
                return inferred_titles[current_heading]

        chapter = cls._numbered_path_item(path, max_depth=1)
        if chapter:
            return chapter
        if path:
            return str(path[0]).strip()
        return top or "未分组管理要求"

    @staticmethod
    def _subdomain_name(block: AnnotatedContentBlock) -> str:
        path = block.heading_path or []
        if len(path) >= 2:
            return str(path[-1]).strip()
        if len(path) == 1:
            return str(path[0]).strip()
        number = str(block.heading_number or "").strip()
        return number or "未命名管理要求"

    @staticmethod
    def _numbered_path_item(path: list[str], max_depth: int) -> str:
        for item in path:
            text = str(item or "").strip()
            match = re.match(r"^(\d+(?:\.\d+)*)\s+", text)
            if not match:
                continue
            number = match.group(1)
            depth = number.count(".") + 1
            if depth <= max_depth:
                return text
        return ""

    @classmethod
    def _chapter_titles(
        cls,
        blocks: list[AnnotatedContentBlock],
    ) -> tuple[dict[str, str], dict[str, str]]:
        chapters: dict[str, str] = {}
        inferred_titles: dict[str, str] = {}
        missing_number_headings: list[tuple[int, str]] = []

        for idx, block in enumerate(blocks):
            if block.block_type != "section_heading":
                continue
            text = str(block.text or "").strip()
            match = re.match(r"^(\d+)\s+.+", text)
            if match:
                chapters.setdefault(match.group(1), text)
                continue
            if text:
                missing_number_headings.append((idx, text))

        for idx, text in missing_number_headings:
            if re.match(r"^[A-Z]\.\d+", text):
                continue
            previous_chapter = cls._nearest_chapter_number(blocks, idx, step=-1)
            next_chapter = cls._nearest_chapter_number(blocks, idx, step=1)
            if not previous_chapter or not next_chapter:
                continue
            try:
                inferred = str(int(previous_chapter) + 1)
            except ValueError:
                continue
            try:
                next_number = int(next_chapter)
            except ValueError:
                continue
            if next_number == int(previous_chapter) + 2 and inferred not in chapters:
                title = f"{inferred} {text}"
                chapters[inferred] = title
                inferred_titles[text] = title

        return chapters, inferred_titles

    @staticmethod
    def _nearest_chapter_number(
        blocks: list[AnnotatedContentBlock],
        index: int,
        step: int,
    ) -> str:
        cursor = index + step
        while 0 <= cursor < len(blocks):
            block = blocks[cursor]
            if block.block_type == "section_heading":
                text = str(block.text or "").strip()
                match = re.match(r"^(\d+)\s+.+", text)
                if match:
                    return match.group(1)
            cursor += step
        return ""

    @staticmethod
    def _source_clause(block: AnnotatedContentBlock) -> str:
        number = str(block.heading_number or "").strip()
        if number:
            return number
        subdomain = ManagementRequirementsTextBuilder._subdomain_name(block)
        match = re.match(r"^\s*(\d+(?:\.\d+)*)", subdomain)
        return match.group(1) if match else ""

    @staticmethod
    def _labelled_text(block: AnnotatedContentBlock) -> str:
        text = str(block.text or "").strip()
        label = str(block.clause_label or "").strip()
        if label:
            return f"{label}) {text}"
        return text

    @staticmethod
    def _source_ref(block: AnnotatedContentBlock) -> dict:
        return {
            "source_type": "mineru_content",
            "block_id": block.block_id,
            "page": block.page,
            "heading_number": block.heading_number,
            "heading_path": list(block.heading_path),
            "clause": block.clause_label,
        }

    @staticmethod
    def _find_subdomain(domain: dict, name: str) -> dict | None:
        for subdomain in domain["subdomains"]:
            if subdomain["name"] == name:
                return subdomain
        return None

    @staticmethod
    def _find_requirement(subdomain: dict, clause: str) -> dict | None:
        for requirement in subdomain.get("requirements", []):
            if requirement.get("clause", "") == clause:
                return requirement
        return None

    @staticmethod
    def _append_text(current: str, text: str) -> str:
        current = str(current or "").strip()
        text = str(text or "").strip()
        if not current:
            return text
        if not text:
            return current
        return f"{current}\n{text}"

    @staticmethod
    def _requirement_count(domains) -> int:
        count = 0
        for domain in domains:
            for subdomain in domain.get("subdomains", []):
                count += len(subdomain.get("requirements", []))
        return count
