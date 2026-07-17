"""
builders/domain_first_hierarchy_builder.py
============================================
DomainFirstHierarchyBuilder

处理"能力域优先树"模式：能力域 → 子域 → 各等级要求。
覆盖 GB/T 43439、GB/T 39116 等成熟度模型标准。

输入
----
- 层级映射表：能力域 → 子域（2列，多行，前向填充）
- 等级要求矩阵表：子域 × N个等级（1列子域名 + N列要求文本）

输出
----
DomainFirstHierarchySection: domains → subdomains → requirements[{level, label, text}]
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict

from contracts import (
    AnnotatedTable, NormalizedTable, SectionType, GenericSection,
)
from utils.stable_id import stable_id
from utils.text_signals import is_garbled_name

logger = logging.getLogger(__name__)


def _clean(text: str) -> str:
    text = re.sub(r"[\n\r]+", " ", str(text or ""))
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _match_key(text: str) -> str:
    cleaned = _clean(text)
    cleaned = re.sub(r"^[a-zA-Z]\s*[)）.、]\s*", "", cleaned)
    cleaned = re.sub(r"^[0-9一二三四五六七八九十]+\s*[)）.、]\s*", "", cleaned)
    return re.sub(r"\s+", "", cleaned)


class DomainFirstHierarchyBuilder:
    """能力域优先树构建器。"""

    def __init__(self, document_id: str, section_id: str):
        self._doc_id = document_id
        self._section_id = section_id

    def build(
        self,
        annotated_tables: list[AnnotatedTable],
        normalized_tables: list[NormalizedTable],
    ) -> GenericSection:

        # 1. 找层级映射表（2列：域→子域）
        domain_map = self._build_domain_map(normalized_tables)

        # 2. 找等级要求矩阵表
        matrix_tables = [
            nt for nt in normalized_tables
            if nt.semantic_role == "level_requirement_matrix"
            and nt.normalization_status.value == "normalized"
        ]

        # 3. 从矩阵表读取子域名→等级要求，按域分组
        domains: dict[str, dict] = {}
        level_labels: list[str] = []
        seen_reqs: set[str] = set()
        seen_subdomain_keys: set[str] = set()
        ocr_damaged_rows: list[dict] = []

        for nt in matrix_tables:
            col_ids = [c.column_id for c in nt.columns]
            if len(col_ids) < 3:
                continue

            name_col = col_ids[0]       # 子域名
            content_cols = col_ids[1:]  # 等级要求列（如 C1..C5）

            # 读等级标签（从列头）
            if not level_labels:
                level_labels = [
                    _clean(nt.columns[int(cid[1:])].normalized_header)
                    if cid[1:].isdigit() else cid
                    for cid in content_cols
                ]

            for row in nt.rows:
                # 子域名
                name_cell = row.cells.get(name_col)
                subdomain_name = _clean(name_cell.raw_value if name_cell else "")
                if not subdomain_name:
                    continue

                if is_garbled_name(subdomain_name):
                    ocr_damaged_rows.append({
                        "source_table_id": nt.source_table_id,
                        "row_index": row.source_row_index,
                        "raw_name": subdomain_name,
                    })
                    continue

                # 查找子域所属的能力域
                subdomain_key = _match_key(subdomain_name)
                map_entry = domain_map.get(subdomain_key, {})
                domain_name = map_entry.get("domain", "")
                canonical_subdomain_name = map_entry.get(
                    "subdomain", subdomain_name
                )
                seen_subdomain_keys.add(subdomain_key)
                if not domain_name:
                    # 回退：用子域名本身作为域分组（无层级映射表时）
                    domain_name = "默认能力域"
                    canonical_subdomain_name = subdomain_name

                if domain_name not in domains:
                    domains[domain_name] = {
                        "name": domain_name,
                        "domain_id": stable_id(self._doc_id, domain_name, prefix="DOM"),
                        "subdomains": [],
                    }

                # 找或创建子域
                sub = next(
                    (s for s in domains[domain_name]["subdomains"]
                     if s["name"] == canonical_subdomain_name),
                    None,
                )
                if sub is None:
                    sub = {
                        "name": canonical_subdomain_name,
                        "subdomain_id": stable_id(
                            self._doc_id, domain_name,
                            canonical_subdomain_name, prefix="SUB"
                        ),
                        "requirements": [],
                    }
                    domains[domain_name]["subdomains"].append(sub)

                # 读取各等级要求
                for level_idx, lcol in enumerate(content_cols):
                    cell = row.cells.get(lcol)
                    req_text = _clean(cell.raw_value if cell else "")
                    if not req_text or len(req_text) < 3:
                        continue

                    req_key = f"{canonical_subdomain_name}|{level_idx}|{req_text[:50]}"
                    if req_key in seen_reqs:
                        continue
                    seen_reqs.add(req_key)

                    label = (
                        level_labels[level_idx]
                        if level_idx < len(level_labels)
                        else str(level_idx + 1)
                    )
                    sub["requirements"].append({
                        "level": level_idx + 1,
                        "level_label": label,
                        "requirement_id": stable_id(
                            self._doc_id, domain_name, canonical_subdomain_name,
                            str(level_idx + 1), prefix="REQ"
                        ),
                        "original_text": req_text,
                        "source_ref": {
                            "source_table_id": nt.source_table_id,
                            "page": row.source_page,
                            "row_index": row.source_row_index,
                        },
                    })

        expected_subdomain_keys = set(domain_map.keys())
        missing_subdomains = [
            entry["subdomain"]
            for key, entry in domain_map.items()
            if key not in seen_subdomain_keys
        ]

        domain_list = list(domains.values())
        total_subs = sum(len(d["subdomains"]) for d in domain_list)
        total_reqs = sum(
            len(s["requirements"])
            for d in domain_list
            for s in d["subdomains"]
        )

        logger.info(
            "[DomainFirstHierarchyBuilder] %s: %d 个能力域, %d 个子域, %d 条要求",
            self._doc_id, len(domain_list), total_subs, total_reqs,
        )

        if ocr_damaged_rows:
            logger.info(
                "[DomainFirstHierarchyBuilder] %s: %d 行因 OCR 乱码首列被排除在树外",
                self._doc_id, len(ocr_damaged_rows),
            )

        return GenericSection(
            section_id=self._section_id,
            section_type=SectionType.DOMAIN_FIRST_HIERARCHY,
            raw_data={
                "domains": domain_list,
                "level_labels": level_labels,
                "expected_subdomain_count": len(expected_subdomain_keys),
                "missing_subdomains": missing_subdomains,
                "ocr_damaged_rows": ocr_damaged_rows,
            },
        )

    # ── 层级映射表（domain → subdomain）───────────────────────────────────

    def _build_domain_map(self, normalized_tables) -> dict[str, dict[str, str]]:
        """从层级表读取 域→子域 映射。扫描所有 2列表，不限制角色。"""
        domain_map: dict[str, dict[str, str]] = {}

        for nt in normalized_tables:
            if nt.normalization_status.value not in ("normalized", "passthrough", "skipped"):
                continue

            col_ids = [c.column_id for c in nt.columns]
            if len(col_ids) != 2:
                continue

            headers = [
                _match_key(c.normalized_header or c.original_header)
                for c in nt.columns
            ]
            if not (
                ("域" in headers[0] or "能力域" in headers[0])
                and ("子域" in headers[1] or "能力子域" in headers[1])
            ):
                continue

            # 2列表：col0=域, col1=子域（前向填充）
            current_domain = ""
            for row in nt.rows:
                c0 = _clean(
                    row.cells.get(col_ids[0]).raw_value
                    if row.cells.get(col_ids[0]) else ""
                )
                c1 = _clean(
                    row.cells.get(col_ids[1]).raw_value
                    if row.cells.get(col_ids[1]) else ""
                )
                if c0:
                    current_domain = c0
                if c1 and current_domain:
                    domain_map[_match_key(c1)] = {
                        "domain": current_domain,
                        "subdomain": c1,
                    }

        logger.info(
            "[DomainFirstHierarchyBuilder] 层级映射: %d 个子域→域",
            len(domain_map),
        )
        return domain_map
