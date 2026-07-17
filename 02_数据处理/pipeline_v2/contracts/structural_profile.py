"""
contracts/structural_profile.py
================================
StructuralProfile — Stage 0（DeterministicStructuralProfiler）的输出。

Stage 0 只做统计分析和文本形态检测，不输出语义结论。
每张表输出一个 TableStructuralProfile，含：
  - 列级统计
  - 文本形态特征
  - 候选结构类型（可多个，带置信度）

Stage 1（LLMDocumentUnderstanding）以此为输入，
结合表头签名和代表行证据，输出最终语义结论。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


# ── 结构模式枚举（v1.0，按版本演进，不随意扩展）────────────────────────────

class StructuralPattern(str, Enum):
    # 多列低 unique_ratio（维度列）+ 末列高 unique_ratio 长文本
    COORDINATE_RECORD   = "coordinate_record"
    # 第一列是行键，后续多列 unique_ratio 极低且有序
    LEVEL_MATRIX        = "level_matrix"
    # 存在数值列（含 % 或 0-1 小数）+ 层级行键列
    WEIGHTED_HIERARCHY  = "weighted_hierarchy"
    # 多个内容相近的短文本列，行数 > 列数 × 3
    QUESTION_OPTION     = "question_option"
    # 仅两列，key 列 unique_ratio 高，value 列混合类型
    KEY_VALUE           = "key_value"
    # 不满足以上任何条件
    UNKNOWN             = "unknown"


# ── 列级统计 ─────────────────────────────────────────────────────────────────

@dataclass
class ColumnStats:
    col_index: int
    unique_ratio: float           # 非空唯一值数 / 非空行数
    avg_len: float                # 平均字符长度
    max_len: int
    null_ratio: float             # 空值比例（含合并单元格空位）
    has_numeric: bool             # 是否含纯数字或百分比
    has_percent: bool             # 是否含 % 符号
    has_checkbox: bool            # 是否含 □ ☐ 等复选符号
    has_level_tokens: bool        # 是否含 "一级""二级" 等等级 token
    has_numbered_clauses: bool    # 是否含 "a)" "1）" 等条款编号
    is_sparse: bool               # null_ratio > 0.5
    inferred_role: str            # "dimension" | "content" | "key" | "value" | "unknown"


# ── 文本形态特征（文档级） ────────────────────────────────────────────────────

@dataclass
class DocumentTextSignals:
    has_numbered_headings: bool   # 文档是否有 "5.2.3" 类编号标题
    has_clause_lists: bool        # 文档是否有 a) b) 1) 2) 条款列表
    heading_depth: int            # 最深标题层级（如 5.2.3.2 = 4）
    table_count: int
    max_table_col_count: int
    has_maturity_tier_axis: bool  # 是否存在档次/水平档次类词（形态检测）
    has_weight_values: bool       # 是否存在权重百分比（如 50%、0.3）


# ── 表格结构候选 ─────────────────────────────────────────────────────────────

@dataclass
class StructuralPatternCandidate:
    pattern: StructuralPattern
    confidence: float             # 0.0 ~ 1.0
    evidence: list[str] = field(default_factory=list)
    # 证据描述，如 ["four_low_unique_ratio_columns", "last_column_long_text"]


# ── 表头签名（Stage 0 允许读取的文本特征） ────────────────────────────────────

@dataclass
class TableHeaderSignature:
    """
    Stage 0 可以读取表头文字，但只用于识别结构性信号，
    不输出任何语义结论（不输出 semantic_role、document_class 等）。
    """
    raw_headers: list[str]              # 原始表头（含换行）
    normalized_headers: list[str]       # 去空白后的表头
    header_col_count: int
    has_multi_row_header: bool          # 是否双行表头


# ── 单张表的结构画像 ─────────────────────────────────────────────────────────

@dataclass
class TableStructuralProfile:
    source_table_id: str
    source_page: int
    col_count: int
    row_count: int                      # 不含表头
    header_signature: TableHeaderSignature
    column_stats: list[ColumnStats]
    pattern_candidates: list[StructuralPatternCandidate]
    # 置信度最高的候选（方便快速访问）
    top_pattern: StructuralPattern = StructuralPattern.UNKNOWN
    top_pattern_confidence: float = 0.0

    def best_candidate(self) -> StructuralPatternCandidate | None:
        if not self.pattern_candidates:
            return None
        return max(self.pattern_candidates, key=lambda c: c.confidence)


# ── 正文结构信号（Stage 0 对 raw_content 的统计） ────────────────────────────

@dataclass
class ContentStructuralProfile:
    block_count: int
    heading_block_count: int
    clause_block_count: int
    max_heading_depth: int
    heading_number_pattern: str   # 如 "N.N.N.N"（描述章节编号格式）


# ── Stage 0 完整输出 ─────────────────────────────────────────────────────────

@dataclass
class StructuralProfile:
    document_id: str
    schema_version: str = "1.0"
    document_signals: DocumentTextSignals = field(
        default_factory=lambda: DocumentTextSignals(
            has_numbered_headings=False,
            has_clause_lists=False,
            heading_depth=0,
            table_count=0,
            max_table_col_count=0,
            has_maturity_tier_axis=False,
            has_weight_values=False,
        )
    )
    table_profiles: list[TableStructuralProfile] = field(default_factory=list)
    content_profile: ContentStructuralProfile = field(
        default_factory=lambda: ContentStructuralProfile(
            block_count=0,
            heading_block_count=0,
            clause_block_count=0,
            max_heading_depth=0,
            heading_number_pattern="",
        )
    )

    def get_table_profile(self, source_table_id: str) -> TableStructuralProfile | None:
        for tp in self.table_profiles:
            if tp.source_table_id == source_table_id:
                return tp
        return None
