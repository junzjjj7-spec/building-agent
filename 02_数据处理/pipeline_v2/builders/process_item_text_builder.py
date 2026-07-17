from __future__ import annotations

import re
from collections import OrderedDict
from typing import Iterable

from contracts import GenericSection, SectionType
from text_extractors.criteria_extractor import TextCriterion
from utils.stable_id import stable_id


_NUMBER_PREFIX_RE = re.compile(r"^\s*\d+(?:\.\d+)*\s*")


class ProcessItemTextBuilder:
    """Build PROCESS_ITEM_LIST sections from text-extracted criteria."""

    def __init__(self, document_id: str, section_id: str):
        self._doc_id = document_id
        self._section_id = section_id

    def build(self, criteria: Iterable[TextCriterion]) -> GenericSection:
        domains: OrderedDict[str, dict] = OrderedDict()
        source_criteria_count = 0

        for criterion in criteria:
            source_criteria_count += 1
            domain_name = self._domain_name(criterion)
            process_item_name = self._process_item_name(criterion)

            if domain_name not in domains:
                domains[domain_name] = {
                    "name": domain_name,
                    "domain_id": stable_id(self._doc_id, domain_name, prefix="DOM"),
                    "subdomains": [],
                }

            domain = domains[domain_name]
            subdomain = self._find_subdomain(domain, process_item_name)
            if subdomain is None:
                subdomain = {
                    "name": process_item_name,
                    "subdomain_id": stable_id(
                        self._doc_id,
                        domain_name,
                        process_item_name,
                        prefix="SUB",
                    ),
                    "description": criterion.overview_text or "",
                    "requirements": [],
                }
                domain["subdomains"].append(subdomain)

            # 将同 heading_number + 同 level 的拆分 clause 合并为一条 requirement
            req_key = (criterion.heading_number, criterion.level_order)
            existing = self._find_requirement(subdomain, req_key)
            text = self._labelled_text(criterion)
            if existing is not None:
                existing["original_text"] = self._append_text(
                    existing.get("original_text", ""), text
                )
                existing["normalized_text"] = self._append_text(
                    existing.get("normalized_text", ""),
                    self._labelled_text(criterion, normalized=True),
                )
                if criterion.clause_label:
                    labels = [
                        item for item in (existing.get("clause", "") or "").split(",")
                        if item
                    ]
                    if criterion.clause_label not in labels:
                        labels.append(criterion.clause_label)
                    existing["clause"] = ",".join(labels)
                existing.setdefault("source_refs", []).append(dict(criterion.source))
            else:
                subdomain["requirements"].append(
                    {
                        "level": criterion.level_order,
                        "level_label": criterion.level_label,
                        "requirement_id": criterion.criterion_id,
                        "original_text": text,
                        "normalized_text": self._labelled_text(
                            criterion, normalized=True
                        ),
                        "clause": criterion.clause_label,
                        "source_ref": dict(criterion.source),
                        "source_refs": [dict(criterion.source)],
                        "_merge_key": req_key,
                    }
                )

        return GenericSection(
            section_id=self._section_id,
            section_type=SectionType.PROCESS_ITEM_LIST,
            raw_data={
                "domains": self._public_domains(domains.values()),
                "criteria_count": self._requirement_count(domains.values()),
                "source_criteria_count": source_criteria_count,
                "source": "text_extractors",
            },
        )

    @staticmethod
    def _find_subdomain(domain: dict, name: str) -> dict | None:
        for subdomain in domain["subdomains"]:
            if subdomain["name"] == name:
                return subdomain
        return None

    def _domain_name(self, criterion: TextCriterion) -> str:
        heading_path = criterion.source.get("heading_path") or []
        if heading_path:
            return self._strip_number_prefix(str(heading_path[0]))

        parts = criterion.heading_number.split(".")
        return parts[0] if parts else "未分组能力域"

    def _process_item_name(self, criterion: TextCriterion) -> str:
        heading_path = criterion.source.get("heading_path") or []
        target_prefix = ".".join(criterion.heading_number.split(".")[:2])

        for item in heading_path[1:]:
            text = str(item)
            compact = text.split(maxsplit=1)[0] if text.split() else ""
            if compact == target_prefix.replace(".", "") or text.startswith(target_prefix):
                return self._strip_number_prefix(text)

        if len(heading_path) >= 2:
            return self._strip_number_prefix(str(heading_path[-2]))

        parts = criterion.heading_number.split(".")
        return ".".join(parts[:2]) if len(parts) >= 2 else criterion.heading_number

    @staticmethod
    def _find_requirement(subdomain: dict, key: tuple) -> dict | None:
        for req in subdomain.get("requirements", []):
            if req.get("_merge_key") == key:
                return req
        return None

    @staticmethod
    def _labelled_text(criterion: TextCriterion, normalized: bool = False) -> str:
        text = criterion.normalized_text if normalized else criterion.original_text
        text = str(text or "").strip()
        if criterion.clause_label:
            return f"{criterion.clause_label}) {text}"
        return text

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

    @staticmethod
    def _public_domains(domains) -> list[dict]:
        result = []
        for domain in domains:
            public_domain = dict(domain)
            public_subdomains = []
            for subdomain in domain.get("subdomains", []):
                public_subdomain = dict(subdomain)
                public_subdomain["requirements"] = [
                    {
                        key: value
                        for key, value in requirement.items()
                        if key != "_merge_key"
                    }
                    for requirement in subdomain.get("requirements", [])
                ]
                public_subdomains.append(public_subdomain)
            public_domain["subdomains"] = public_subdomains
            result.append(public_domain)
        return result

    @staticmethod
    def _strip_number_prefix(text: str) -> str:
        cleaned = _NUMBER_PREFIX_RE.sub("", str(text or "")).strip()
        return cleaned or str(text or "").strip() or "未命名过程项"
