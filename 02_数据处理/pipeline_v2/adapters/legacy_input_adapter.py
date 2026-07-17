"""
adapters/legacy_input_adapter.py
=================================
把现有管道的输入格式转换成 RawDocumentBundle。

现有输入格式
-----------
flat_json  : list[dict]，每个 dict 含 grid_data / source_page / table_id 等
raw_json   : list[dict]，MinerU 输出的 content_list，含 type/text/page_idx/bbox 等
pdf_evidence: dict，PDFEvidenceBuilder 的输出

转换原则
--------
- document_id 由调用方提供（通常从文件名派生）
- 尽量保留所有原始信息，不做语义判断
- 遇到格式不一致的字段用空值兜底，记录 warning
- source_table_id 统一为 {document_id}_T{序号:03d}
- block_id 统一为 {document_id}_B{序号:03d}
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from contracts import (
    RawTable, RawContentBlock, DocumentMeta, RawDocumentBundle,
)
from utils.stable_id import table_id, block_id

logger = logging.getLogger(__name__)

# MinerU content_list 中视为正文段落的 type
_TEXT_TYPES = {"text", "title", "paragraph", "interline_equation", "list"}
_HEADING_TYPES = {"title"}

# 章节编号正则（如 "5.2.3.2"）
_HEADING_NUMBER_RE = re.compile(r"^(\d+(?:\.\d+)*)\s+\S")
_COMPACT_HEADING_NUMBER_RE = re.compile(r"^(\d{2,4})\s+\S")
# 条款编号正则（如 "a)" "b）" "1)" "2）"）
_CLAUSE_RE = re.compile(r"^([a-zA-Z]|[一二三四五六七八九十]\d*|\d+)[)）]\s")


class LegacyInputAdapter:
    """
    将旧格式输入转换为 RawDocumentBundle。

    Parameters
    ----------
    document_id : 全局唯一标识，如 "SME_DIGITAL_2024"
    """

    def __init__(self, document_id: str):
        self.document_id = document_id
        self._warnings: list[str] = []

    # ── 主入口 ────────────────────────────────────────────────────────────────

    def convert(
        self,
        flat_data: list[dict],
        raw_data: list[dict],
        pdf_evidence: dict | None = None,
        source_path: str = "",
        raw_json_path: str = "",
    ) -> RawDocumentBundle:
        """
        Parameters
        ----------
        flat_data    : HTML Flattener 输出（表格）
        raw_data     : MinerU content_list（正文）
        pdf_evidence : PDFEvidenceBuilder 输出（可选）
        source_path  : 原始 PDF 路径（仅调试用）
        """
        self._warnings.clear()

        raw_section_paths = self._compute_raw_table_section_paths(raw_data)
        flat_tables = self._convert_tables(flat_data, raw_section_paths)
        raw_content = self._convert_content(raw_data)
        document_meta = self._extract_meta(raw_data)

        bundle = RawDocumentBundle(
            document_id=self.document_id,
            source_path=source_path,
            raw_json_path=raw_json_path,
            flat_tables=flat_tables,
            raw_content=raw_content,
            pdf_evidence=pdf_evidence or {},
            document_meta=document_meta,
        )

        if self._warnings:
            logger.warning(
                "[LegacyInputAdapter] %d 个转换警告:\n%s",
                len(self._warnings),
                "\n".join(f"  - {w}" for w in self._warnings),
            )

        logger.info(
            "[LegacyInputAdapter] %s → %d 张表, %d 个正文块",
            self.document_id, len(flat_tables), len(raw_content),
        )
        return bundle

    # ── 表格转换 ──────────────────────────────────────────────────────────────

    def _convert_tables(
        self,
        flat_data: list[dict],
        raw_section_paths: list[list[str]] | None = None,
    ) -> list[RawTable]:
        raw_section_paths = raw_section_paths or []
        tables: list[RawTable] = []
        for seq, item in enumerate(flat_data or []):
            if not isinstance(item, dict):
                self._warnings.append(f"flat_data[{seq}] 不是 dict，跳过")
                continue

            grid = item.get("grid_data")
            if not isinstance(grid, list):
                self._warnings.append(f"flat_data[{seq}] 缺少 grid_data，跳过")
                continue
            if not grid:
                # 空表：要么被 html_table_flattener.py 显式标记为
                # MISSING_TABLE（提取乱码/整页找不到表格），要么本身就
                # 没有内容。两种情况都不携带真实数据，不能构造零行
                # RawTable 传给下游（Stage 1 对零行表做代表行采样会越界）。
                # 这类缺口需要人工/LLM 视觉重新提取，此处仅记录警告。
                status = item.get("extraction_status", "")
                reason = item.get("missing_reason", "")
                detail = f"（{status}: {reason}）" if status else ""
                self._warnings.append(
                    f"flat_data[{seq}] grid_data 为空{detail}，跳过，"
                    f"source_page={item.get('source_page')}"
                )
                continue

            # 生成稳定 source_table_id
            # 优先保留调用方显式指定的 ID；否则兼容旧格式中的 table_id。
            explicit_source_id = str(item.get("source_table_id", "") or "").strip()
            legacy_id = (
                item.get("table_id")
                or item.get("logical_table_id")
                or item.get("fragment_id")
                or ""
            )
            if explicit_source_id:
                src_id = explicit_source_id
            elif legacy_id:
                src_id = f"{self.document_id}_T_{legacy_id}"
            else:
                src_id = table_id(self.document_id, seq)

            page = self._safe_int(item.get("source_page", 0))

            # 章节路径：优先用 flat 数据自带的 section_path/heading_path；
            # 都没有时，按 flat_data 与 raw_data 一致的文档顺序，回退到
            # 从 raw.json 标题序列计算出的路径（见 _compute_raw_table_section_paths）。
            section_path = item.get("section_path") or item.get("heading_path") or []
            if isinstance(section_path, str):
                section_path = [section_path]
            if not section_path and seq < len(raw_section_paths):
                section_path = raw_section_paths[seq]

            tables.append(RawTable(
                source_table_id=src_id,
                grid_data=grid,
                source_page=page,
                caption=str(item.get("caption", "") or ""),
                section_path=list(section_path),
                bbox=list(item.get("bbox") or []),
                fragment_id=str(item.get("fragment_id", "") or ""),
                logical_table_id=str(item.get("logical_table_id", "") or ""),
            ))

        return tables

    def _compute_raw_table_section_paths(self, raw_data: Any) -> list[list[str]]:
        """
        按 raw_data 的文档出现顺序遍历标题和表格，为每一张遇到的表格
        记录"此刻的标题栈"作为它的 section_path 候选。

        栈的维护规则：遇到新标题时，弹出所有深度 >= 新标题深度的栈帧，
        再把新标题压栈——同级或更浅的标题会正确地把更深层的标题挤出去
        （复用 Stage 3 AnnotationEngine._annotate_content_blocks 里已经
        验证过的同一套 context_stack 规则，保持两处逻辑一致）。

        深度优先用标题编号的点数推断（"7.5.1" → 3），没有编号时退化到
        MinerU 给出的 level 字段。

        返回值按"raw_data 中第 N 张表"的位置索引（0-based），与
        flat_data 中第 N 个表项一一对应——这依赖 flat_data 与 raw_data
        对表格的文档顺序一致，这个假设与 Stage 1 的
        _synthesize_hierarchy_table 中"按位置对齐"的假设完全相同。
        """
        stack: list[tuple[int, str]] = []
        section_paths: list[list[str]] = []

        for item, _fallback_page in self._iter_raw_items(raw_data):
            item_type = str(item.get("type", "")).lower()

            if item_type in _HEADING_TYPES:
                text = self._extract_item_text(item)
                if not text:
                    continue
                number = self._extract_heading_number(text)
                if number:
                    depth = number.count(".") + 1
                else:
                    depth = self._safe_int(
                        item.get("level", self._content_value(item, "level", 1)), 1
                    )
                stack = [entry for entry in stack if entry[0] < depth]
                stack.append((depth, text))

            elif item_type == "table":
                section_paths.append([text for _, text in stack])

        return section_paths

    # ── 正文块转换 ────────────────────────────────────────────────────────────

    def _convert_content(self, raw_data: list[dict]) -> list[RawContentBlock]:
        """
        MinerU content_list 中每个条目转为 RawContentBlock。
        只处理文本类型，表格类型（type=table）跳过（已由 flat_data 处理）。
        """
        blocks: list[RawContentBlock] = []
        seq = 0

        for item, fallback_page in self._iter_raw_items(raw_data):
            if not isinstance(item, dict):
                continue

            item_type = str(item.get("type", "")).lower()
            if item_type not in _TEXT_TYPES:
                continue

            text = self._extract_item_text(item)
            if not text:
                continue

            page = self._item_page(item, fallback_page)
            bbox = list(item.get("bbox") or [])

            # 判断标题级别
            heading_level = 0
            heading_number = ""
            if item_type in _HEADING_TYPES:
                heading_level = self._safe_int(
                    item.get("level", self._content_value(item, "level", 1))
                )
                if heading_level == 0:
                    heading_level = 1
                heading_number = self._extract_heading_number(text)
            else:
                # 非 title 类型也可能是带编号的章节（某些 MinerU 版本）
                m = _HEADING_NUMBER_RE.match(text)
                heading_number = self._extract_heading_number(text)
                if heading_number:
                    depth = heading_number.count(".") + 1
                    # 深度 <= 4 且文本较短时认为是标题
                    if depth <= 4 and len(text) <= 60:
                        heading_level = depth

            # 判断条款编号
            clause_label = ""
            is_list_item = False
            if not heading_level:
                m = _CLAUSE_RE.match(text)
                if m:
                    clause_label = m.group(1)
                    is_list_item = True

            bid = block_id(self.document_id, page, seq)
            blocks.append(RawContentBlock(
                block_id=bid,
                text=text,
                page=page,
                bbox=bbox,
                heading_level=heading_level,
                heading_number=heading_number,
                clause_label=clause_label,
                is_list_item=is_list_item,
                parent_block_id="",   # 由 Stage 0 的正文分析填入
            ))
            seq += 1

        return blocks

    # ── 文档元信息提取 ────────────────────────────────────────────────────────

    def _extract_meta(self, raw_data: list[dict]) -> DocumentMeta:
        """
        从 content_list 的前若干条目提取文档元信息。
        标准文档通常在前两页有标题和标准编号。
        """
        titles: list[str] = []
        first_page_texts: list[str] = []
        heading_numbers: list[str] = []
        standard_number = ""

        for item in (raw_data or [])[:200]:   # 只扫前200条
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type", "")).lower()
            text = str(item.get("text", "") or "").strip()
            page = self._safe_int(item.get("page_idx", item.get("page", 0)))

            if not text:
                continue

            # 收集标题
            if item_type in _HEADING_TYPES and len(text) <= 80:
                titles.append(text)

            # 首页文字（供 LLM 判断文档性质）
            if page <= 1:
                first_page_texts.append(text)

            # 章节编号
            m = _HEADING_NUMBER_RE.match(text)
            if m:
                num = m.group(1)
                if num not in heading_numbers:
                    heading_numbers.append(num)

            # 标准编号（如 "T/AIITRE 10004—2023"）
            if not standard_number:
                standard_number = self._extract_standard_number(text)

        # 文档标题：最长的前几个 title 条目中最可能的那个
        title = ""
        if titles:
            # 过滤掉章节标题（有章节编号的），取最长的
            non_chapter = [t for t in titles[:10]
                           if not _HEADING_NUMBER_RE.match(t)]
            if non_chapter:
                title = max(non_chapter, key=len)
            else:
                title = titles[0]

        return DocumentMeta(
            title=title,
            standard_number=standard_number,
            first_page_text="\n".join(first_page_texts[:50]),
            heading_numbers=heading_numbers,
        )

    # ── 辅助方法 ──────────────────────────────────────────────────────────────

    @staticmethod
    def _safe_int(val: Any, default: int = 0) -> int:
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    def _extract_meta(self, raw_data: Any) -> DocumentMeta:
        titles: list[str] = []
        first_page_texts: list[str] = []
        heading_numbers: list[str] = []
        standard_number = ""

        for item, fallback_page in list(self._iter_raw_items(raw_data))[:200]:
            item_type = str(item.get("type", "")).lower()
            text = self._extract_item_text(item)
            if not text:
                continue

            page = self._item_page(item, fallback_page)
            if item_type in _HEADING_TYPES and len(text) <= 80:
                titles.append(text)
            if page <= 1:
                first_page_texts.append(text)

            heading_number = self._extract_heading_number(text)
            if heading_number and heading_number not in heading_numbers:
                heading_numbers.append(heading_number)

            if not standard_number:
                standard_number = self._extract_standard_number(text)

        title = ""
        if titles:
            non_chapter = [
                title for title in titles[:10]
                if not self._extract_heading_number(title)
            ]
            title = max(non_chapter, key=len) if non_chapter else titles[0]

        return DocumentMeta(
            title=title,
            standard_number=standard_number,
            first_page_text="\n".join(first_page_texts[:50]),
            heading_numbers=heading_numbers,
        )

    @staticmethod
    def _iter_raw_items(raw_data: Any):
        if not isinstance(raw_data, list):
            return

        for page_index, entry in enumerate(raw_data):
            if isinstance(entry, dict):
                yield entry, 0
            elif isinstance(entry, list):
                for item in entry:
                    if isinstance(item, dict):
                        yield item, page_index

    @staticmethod
    def _content_value(item: dict, key: str, default: Any = None) -> Any:
        content = item.get("content")
        if isinstance(content, dict):
            return content.get(key, default)
        return default

    def _extract_item_text(self, item: dict) -> str:
        old_text = str(item.get("text", "") or "").strip()
        if old_text:
            return old_text

        content = item.get("content")
        if isinstance(content, str):
            return content.strip()
        if not isinstance(content, dict):
            return ""

        parts: list[str] = []
        for key in (
            "title_content",
            "paragraph_content",
            "text_content",
            "list_content",
            "equation_content",
        ):
            parts.extend(self._extract_text_parts(content.get(key)))

        if not parts:
            parts.extend(self._extract_text_parts(content))

        return " ".join(part for part in parts if part).strip()

    def _extract_text_parts(self, value: Any) -> list[str]:
        if isinstance(value, str):
            return [value.strip()] if value.strip() else []

        if isinstance(value, list):
            parts: list[str] = []
            for entry in value:
                parts.extend(self._extract_text_parts(entry))
            return parts

        if isinstance(value, dict):
            direct = value.get("content")
            if isinstance(direct, str) and direct.strip():
                return [direct.strip()]

            parts: list[str] = []
            for nested_key in (
                "text",
                "title_content",
                "paragraph_content",
                "text_content",
                "list_content",
            ):
                parts.extend(self._extract_text_parts(value.get(nested_key)))
            return parts

        return []

    def _item_page(self, item: dict, fallback_page: int) -> int:
        return self._safe_int(
            item.get("page_idx", item.get("page", fallback_page)),
            fallback_page,
        )

    def _extract_heading_number(self, text: str) -> str:
        dotted = _HEADING_NUMBER_RE.match(text)
        if dotted:
            number = dotted.group(1)
            if "." in number or len(number) == 1:
                return number
            if number.startswith(("19", "20")):
                return number
            return self._normalize_compact_heading_number(number)

        compact = _COMPACT_HEADING_NUMBER_RE.match(text)
        if not compact:
            return ""

        return self._normalize_compact_heading_number(compact.group(1))

    @staticmethod
    def _normalize_compact_heading_number(digits: str) -> str:
        if len(digits) == 2:
            return f"{digits[0]}.{digits[1]}"
        if len(digits) == 3:
            return f"{digits[0]}.{digits[1]}.{digits[2]}"
        if len(digits) == 4:
            return f"{digits[:2]}.{digits[2]}.{digits[3]}"
        return ".".join(digits)

    _STANDARD_NUMBER_RE = re.compile(
        r"((?:GB/T|GB|T/[A-Z]+|YD/T|DB)\s*[\d\.\-—/]+(?:—\d{4})?)"
    )

    def _extract_standard_number(self, text: str) -> str:
        m = self._STANDARD_NUMBER_RE.search(text)
        return m.group(1).strip() if m else ""

    # ── 从文件路径直接加载 ────────────────────────────────────────────────────

    @classmethod
    def from_files(
        cls,
        document_id: str,
        flat_json_path: str,
        raw_json_path: str,
        pdf_evidence_path: str | None = None,
    ) -> RawDocumentBundle:
        """便捷方法：直接从文件路径加载并转换。"""
        import json

        def load(path: str) -> Any:
            with open(path, encoding="utf-8") as f:
                return json.load(f)

        flat_data = load(flat_json_path)
        raw_data = load(raw_json_path)
        pdf_evidence = load(pdf_evidence_path) if pdf_evidence_path else {}

        adapter = cls(document_id)
        return adapter.convert(
            flat_data=flat_data,
            raw_data=raw_data,
            pdf_evidence=pdf_evidence,
            source_path=flat_json_path,
            raw_json_path=raw_json_path,
        )
