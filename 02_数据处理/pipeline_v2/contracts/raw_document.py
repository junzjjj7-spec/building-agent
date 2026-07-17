"""
contracts/raw_document.py
=========================
RawDocumentBundle — 管道的唯一输入契约。

所有 Stage -1 组件（MinerU Loader、HTML Flattener、
PDFEvidenceBuilder、ContentBlockExtractor）的输出必须
先汇聚成这个结构，Stage 0 只接受这个结构，不再适配旧格式。

字段说明
--------
document_id     : 文档级稳定 ID，由调用方提供，全局唯一
source_path     : 原始 PDF 路径（调试用）
flat_tables     : 来自 HTML Flattener 的原始表格列表
                  每项含 source_table_id / grid_data / source_page
raw_content     : 来自 MinerU 的原始正文段落列表
                  每项含 block_id / text / heading_level / page / bbox
pdf_evidence    : PDFEvidenceBuilder 的输出（字体、bbox、页码等）
document_meta   : 文档元信息（标题、来源、首页文字、章节编号列表）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# ── 原始表格（来自 HTML Flattener） ─────────────────────────────────────────

@dataclass
class RawTable:
    source_table_id: str          # 稳定 ID，格式：{document_id}_T{序号}
    grid_data: list[list[Any]]    # 原始单元格二维数组
    source_page: int              # 所在页码（从1开始）
    caption: str = ""             # 表题（若 MinerU 能抽取）
    section_path: list[str] = field(default_factory=list)
    # 例：["6 成熟度水平档次", "6.3 水平档次要求"]
    bbox: list[float] = field(default_factory=list)
    fragment_id: str = ""         # 若该表是跨页 fragment，记录原始 fragment_id
    logical_table_id: str = ""    # 合并后的逻辑表 ID（逻辑表组装后填入）


# ── 原始正文块（来自 ContentBlockExtractor） ────────────────────────────────

@dataclass
class RawContentBlock:
    block_id: str                 # 稳定 ID，格式：{document_id}_B{序号}
    text: str                     # 原始文本（含 OCR 噪声）
    page: int
    bbox: list[float] = field(default_factory=list)
    heading_level: int = 0        # 0=正文段落，1~6=标题级别
    heading_number: str = ""      # 如 "5.2.3.2"
    clause_label: str = ""        # 如 "a" "b" "1" "2"（条款编号）
    is_list_item: bool = False
    parent_block_id: str = ""     # 父标题的 block_id


# ── 文档元信息 ────────────────────────────────────────────────────────────────

@dataclass
class DocumentMeta:
    title: str = ""
    standard_number: str = ""     # 如 "T/AIITRE 10004—2023"
    publish_date: str = ""
    issuer: str = ""
    first_page_text: str = ""     # 首页全文（供 LLM 判断文档性质）
    heading_numbers: list[str] = field(default_factory=list)
    # 文档中所有章节编号，如 ["1", "2", "3", "4", "5", "5.1", ...]


# ── 管道入口 ─────────────────────────────────────────────────────────────────

@dataclass
class RawDocumentBundle:
    document_id: str              # 全局唯一，如 "T_AIITRE_10004_2023"
    source_path: str = ""
    raw_json_path: str = ""       # 原始 raw.json 路径（供后处理回读）
    flat_tables: list[RawTable] = field(default_factory=list)
    raw_content: list[RawContentBlock] = field(default_factory=list)
    pdf_evidence: dict = field(default_factory=dict)
    document_meta: DocumentMeta = field(default_factory=DocumentMeta)

    def get_table(self, source_table_id: str) -> RawTable | None:
        for t in self.flat_tables:
            if t.source_table_id == source_table_id:
                return t
        return None

    def get_block(self, block_id: str) -> RawContentBlock | None:
        for b in self.raw_content:
            if b.block_id == block_id:
                return b
        return None
