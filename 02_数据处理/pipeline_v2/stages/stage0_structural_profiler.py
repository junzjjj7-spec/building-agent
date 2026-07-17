"""
stages/stage0_structural_profiler.py
======================================
Stage 0：DeterministicStructuralProfiler

输入：RawDocumentBundle
输出：StructuralProfile

原则
----
- 纯程序化，不调 LLM
- 可以读表头文字和文本形态特征，但不输出语义结论
- 输出候选结构类型（带置信度），不是最终判断
- 所有判断基于统计量和形态特征，与文档内容无关
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Any

from contracts import (
    RawDocumentBundle, RawTable, RawContentBlock,
    StructuralPattern, StructuralPatternCandidate,
    ColumnStats, TableHeaderSignature, TableStructuralProfile,
    DocumentTextSignals, ContentStructuralProfile,
    StructuralProfile,
)

logger = logging.getLogger(__name__)

# ── 等级 token 正则（不含文档特定词，只匹配通用等级格式）────────────────────
_LEVEL_TOKEN_PATTERNS = [
    re.compile(r"^第?[一二三四五六七八九十]+级$"),
    re.compile(r"^[Ll]\s*\d+$"),
    re.compile(r"^Level\s*\d+$", re.IGNORECASE),
    re.compile(r"^\d+\s*级$"),
    re.compile(r"^\d+$"),
    # 非数字前缀的"X级"命名：规范级/场景级/起步级/职能级/初始级/受管理级...
    re.compile(r"^[^\d\s]{1,6}级$"),
]

# 百分比
_PERCENT_RE = re.compile(r"\d+\.?\d*\s*%")
# 复选框
_CHECKBOX_RE = re.compile(r"[□☐☑✓✗✕]")
# 条款编号（行首）
_CLAUSE_RE = re.compile(r"^([a-zA-Z]|\d+)[)）]\s")
# 章节编号
_HEADING_NUM_RE = re.compile(r"^(\d+(?:\.\d+)*)\s+\S")
# 档次类词（形态检测，不依赖特定文档）
_TIER_AXIS_RE = re.compile(r"[档次水平]+|tier|level\s*\d", re.IGNORECASE)
# 权重值（0.xx 或 xx%）
_WEIGHT_RE = re.compile(r"\b0\.\d+\b|\d{1,3}%")


def _is_level_token(text: str) -> bool:
    t = text.strip()
    return any(p.match(t) for p in _LEVEL_TOKEN_PATTERNS)


def _cell_str(cell: Any) -> str:
    return str(cell).strip() if cell is not None else ""


def _normalize_header(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


class DeterministicStructuralProfiler:
    """Stage 0 实现。"""

    def profile(self, bundle: RawDocumentBundle) -> StructuralProfile:
        table_profiles = [
            self._profile_table(t)
            for t in bundle.flat_tables
        ]
        doc_signals = self._profile_document(bundle)
        content_profile = self._profile_content(bundle.raw_content)

        result = StructuralProfile(
            document_id=bundle.document_id,
            document_signals=doc_signals,
            table_profiles=table_profiles,
            content_profile=content_profile,
        )
        logger.info(
            "[Stage0] %s: %d 张表, heading_depth=%d",
            bundle.document_id,
            len(table_profiles),
            content_profile.max_heading_depth,
        )
        return result

    # ── 单张表的结构画像 ──────────────────────────────────────────────────────

    def _profile_table(self, table: RawTable) -> TableStructuralProfile:
        grid = table.grid_data
        if not grid:
            return self._empty_profile(table)

        header_row = grid[0]
        data_rows = grid[1:] if len(grid) > 1 else []

        raw_headers = [_cell_str(c) for c in header_row]
        norm_headers = [_normalize_header(h) for h in raw_headers]
        col_count = len(raw_headers)

        header_sig = TableHeaderSignature(
            raw_headers=raw_headers,
            normalized_headers=norm_headers,
            header_col_count=col_count,
            has_multi_row_header=self._detect_multi_row_header(grid),
        )

        col_stats = [
            self._compute_col_stats(i, data_rows, col_count)
            for i in range(col_count)
        ]

        candidates = self._detect_patterns(
            col_stats, header_sig, data_rows, col_count
        )
        top = max(candidates, key=lambda c: c.confidence) if candidates else None

        return TableStructuralProfile(
            source_table_id=table.source_table_id,
            source_page=table.source_page,
            col_count=col_count,
            row_count=len(data_rows),
            header_signature=header_sig,
            column_stats=col_stats,
            pattern_candidates=candidates,
            top_pattern=top.pattern if top else StructuralPattern.UNKNOWN,
            top_pattern_confidence=top.confidence if top else 0.0,
        )

    def _compute_col_stats(
        self, col_idx: int, data_rows: list, col_count: int
    ) -> ColumnStats:
        values = []
        for row in data_rows:
            if col_idx < len(row):
                values.append(_cell_str(row[col_idx]))
            else:
                values.append("")

        non_empty = [v for v in values if v]
        total = len(values)
        non_empty_count = len(non_empty)

        if non_empty_count == 0:
            return ColumnStats(
                col_index=col_idx,
                unique_ratio=0.0, avg_len=0.0, max_len=0,
                null_ratio=1.0, has_numeric=False, has_percent=False,
                has_checkbox=False, has_level_tokens=False,
                has_numbered_clauses=False, is_sparse=True,
                inferred_role="unknown",
            )

        unique_ratio = len(set(non_empty)) / non_empty_count
        avg_len = sum(len(v) for v in non_empty) / non_empty_count
        max_len = max(len(v) for v in non_empty)
        null_ratio = (total - non_empty_count) / total if total > 0 else 1.0

        has_numeric = any(re.search(r"\d", v) for v in non_empty)
        has_percent = any(_PERCENT_RE.search(v) for v in non_empty)
        has_checkbox = any(_CHECKBOX_RE.search(v) for v in non_empty)
        has_level_tokens = any(_is_level_token(v) for v in non_empty)
        has_numbered_clauses = any(_CLAUSE_RE.match(v) for v in non_empty)
        is_sparse = null_ratio > 0.5

        # 推断列角色（仅作提示，不是最终语义）
        if unique_ratio < 0.15 and avg_len < 10:
            inferred_role = "dimension"
        elif avg_len > 20 and unique_ratio > 0.5:
            inferred_role = "content"
        elif has_numeric and avg_len < 10:
            inferred_role = "value"
        elif unique_ratio > 0.8 and avg_len < 20:
            inferred_role = "key"
        else:
            inferred_role = "unknown"

        return ColumnStats(
            col_index=col_idx,
            unique_ratio=round(unique_ratio, 3),
            avg_len=round(avg_len, 1),
            max_len=max_len,
            null_ratio=round(null_ratio, 3),
            has_numeric=has_numeric,
            has_percent=has_percent,
            has_checkbox=has_checkbox,
            has_level_tokens=has_level_tokens,
            has_numbered_clauses=has_numbered_clauses,
            is_sparse=is_sparse,
            inferred_role=inferred_role,
        )

    # ── 结构模式检测 ──────────────────────────────────────────────────────────

    def _detect_patterns(
        self,
        col_stats: list[ColumnStats],
        header_sig: TableHeaderSignature,
        data_rows: list,
        col_count: int,
    ) -> list[StructuralPatternCandidate]:
        candidates = []

        c = self._try_coordinate_record(col_stats, header_sig, data_rows)
        if c:
            candidates.append(c)

        c = self._try_level_matrix(col_stats, header_sig, data_rows)
        if c:
            candidates.append(c)

        c = self._try_weighted_hierarchy(col_stats, header_sig)
        if c:
            candidates.append(c)

        c = self._try_question_option(col_stats, header_sig, data_rows)
        if c:
            candidates.append(c)

        c = self._try_key_value(col_stats)
        if c:
            candidates.append(c)

        if not candidates:
            candidates.append(StructuralPatternCandidate(
                pattern=StructuralPattern.UNKNOWN,
                confidence=0.0,
                evidence=["no_pattern_matched"],
            ))

        return sorted(candidates, key=lambda c: c.confidence, reverse=True)

    def _try_coordinate_record(
        self,
        col_stats: list[ColumnStats],
        header_sig: TableHeaderSignature,
        data_rows: list,
    ) -> StructuralPatternCandidate | None:
        """
        坐标记录表特征：
        - 多列（≥3）unique_ratio 低（维度列）
        - 最后一列或某列 avg_len 显著更长（内容列）
        - 前几列有合并单元格（稀疏）
        """
        if len(col_stats) < 3:
            return None

        evidence = []
        score = 0.0

        # 统计低 unique_ratio 的列数（候选维度列）
        dim_cols = [cs for cs in col_stats if cs.unique_ratio < 0.25 and cs.avg_len < 15]
        content_cols = [cs for cs in col_stats if cs.avg_len > 25 and cs.unique_ratio > 0.4]

        if len(dim_cols) >= 3:
            score += 0.40
            evidence.append(f"{len(dim_cols)}_low_unique_ratio_columns")

        if content_cols:
            score += 0.25
            evidence.append("long_content_column_present")

        # 稀疏列（合并单元格前向填充后才完整）
        sparse_cols = [cs for cs in col_stats if cs.is_sparse]
        if sparse_cols and len(dim_cols) >= 2:
            score += 0.20
            evidence.append(f"{len(sparse_cols)}_sparse_columns_suggest_merged_cells")

        # 列数在合理范围
        if 3 <= len(col_stats) <= 8:
            score += 0.10
            evidence.append("reasonable_column_count_for_coordinate_table")

        # 表头多行暗示坐标表或等级矩阵
        if header_sig.has_multi_row_header:
            score += 0.05
            evidence.append("multi_row_header")

        if score >= 0.45:
            return StructuralPatternCandidate(
                pattern=StructuralPattern.COORDINATE_RECORD,
                confidence=min(score, 0.99),
                evidence=evidence,
            )
        return None

    def _try_level_matrix(
        self,
        col_stats: list[ColumnStats],
        header_sig: TableHeaderSignature,
        data_rows: list,
    ) -> StructuralPatternCandidate | None:
        """
        等级横表特征：
        - 列数 ≥ 4
        - 表头中有 ≥ 3 个等级 token
        - 第一列是行键（unique_ratio 高，非等级 token）
        - 后续列含长文本要求
        """
        if len(col_stats) < 4:
            return None

        evidence = []
        score = 0.0

        norm_headers = header_sig.normalized_headers
        level_header_count = sum(1 for h in norm_headers if _is_level_token(h))

        if level_header_count >= 3:
            score += 0.50
            evidence.append(f"{level_header_count}_level_token_headers")
        elif level_header_count >= 2:
            score += 0.25
            evidence.append(f"{level_header_count}_level_token_headers")

        # 第一列行键
        if col_stats and col_stats[0].unique_ratio > 0.3:
            score += 0.20
            evidence.append("first_col_has_high_unique_ratio_key")

        # 后续列含长文本
        content_like = [cs for cs in col_stats[1:] if cs.avg_len > 15]
        if content_like:
            score += 0.20
            evidence.append(f"{len(content_like)}_content_like_columns")

        # 列数合理（等级矩阵通常 4~8 列）
        if 4 <= len(col_stats) <= 8:
            score += 0.10
            evidence.append("column_count_matches_level_matrix")

        if score >= 0.55:
            return StructuralPatternCandidate(
                pattern=StructuralPattern.LEVEL_MATRIX,
                confidence=min(score, 0.99),
                evidence=evidence,
            )
        return None

    def _try_weighted_hierarchy(
        self,
        col_stats: list[ColumnStats],
        header_sig: TableHeaderSignature,
    ) -> StructuralPatternCandidate | None:
        """
        加权指标表特征：
        - 存在数值列（含百分比）
        - 存在多列行键（层级）
        - 行键列 unique_ratio 较低
        """
        evidence = []
        score = 0.0

        percent_cols = [cs for cs in col_stats if cs.has_percent]
        if percent_cols:
            score += 0.45
            evidence.append(f"{len(percent_cols)}_columns_with_percent_values")

        # 层级行键：多列 unique_ratio 低，avg_len 中等
        hier_cols = [
            cs for cs in col_stats
            if cs.unique_ratio < 0.4 and 3 < cs.avg_len < 25
            and not cs.has_percent
        ]
        if len(hier_cols) >= 2:
            score += 0.30
            evidence.append(f"{len(hier_cols)}_hierarchy_key_columns")

        if score >= 0.55:
            return StructuralPatternCandidate(
                pattern=StructuralPattern.WEIGHTED_HIERARCHY,
                confidence=min(score, 0.99),
                evidence=evidence,
            )
        return None

    def _try_question_option(
        self,
        col_stats: list[ColumnStats],
        header_sig: TableHeaderSignature,
        data_rows: list,
    ) -> StructuralPatternCandidate | None:
        """
        题目选项表特征：
        - 含复选框字符
        - 或行数 >> 列数（竖向题目列表）
        """
        evidence = []
        score = 0.0

        checkbox_cols = [cs for cs in col_stats if cs.has_checkbox]
        if checkbox_cols:
            score += 0.50
            evidence.append(f"{len(checkbox_cols)}_columns_with_checkbox_chars")

        clause_cols = [cs for cs in col_stats if cs.has_numbered_clauses]
        if clause_cols:
            score += 0.25
            evidence.append(f"{len(clause_cols)}_columns_with_numbered_clauses")

        if len(data_rows) > len(col_stats) * 4 and len(col_stats) <= 3:
            score += 0.20
            evidence.append("row_count_much_greater_than_col_count")

        if score >= 0.50:
            return StructuralPatternCandidate(
                pattern=StructuralPattern.QUESTION_OPTION,
                confidence=min(score, 0.99),
                evidence=evidence,
            )
        return None

    def _try_key_value(
        self,
        col_stats: list[ColumnStats],
    ) -> StructuralPatternCandidate | None:
        """键值对表：恰好两列，key 列 unique_ratio 高。"""
        if len(col_stats) != 2:
            return None

        if col_stats[0].unique_ratio > 0.7:
            return StructuralPatternCandidate(
                pattern=StructuralPattern.KEY_VALUE,
                confidence=0.70,
                evidence=["two_columns", "high_unique_ratio_key_column"],
            )
        return None

    # ── 文档级信号 ────────────────────────────────────────────────────────────

    def _profile_document(self, bundle: RawDocumentBundle) -> DocumentTextSignals:
        all_text = " ".join(b.text for b in bundle.raw_content)

        has_numbered_headings = any(
            b.heading_number for b in bundle.raw_content
        )
        has_clause_lists = any(
            b.is_list_item for b in bundle.raw_content
        )
        heading_depth = max(
            (b.heading_level for b in bundle.raw_content if b.heading_level),
            default=0,
        )

        # 形态检测（不依赖特定词汇，只检测是否存在档次/水平等形态）
        has_maturity_tier_axis = bool(_TIER_AXIS_RE.search(all_text))
        has_weight_values = bool(_WEIGHT_RE.search(all_text))

        return DocumentTextSignals(
            has_numbered_headings=has_numbered_headings,
            has_clause_lists=has_clause_lists,
            heading_depth=heading_depth,
            table_count=len(bundle.flat_tables),
            max_table_col_count=max(
                (len(t.grid_data[0]) for t in bundle.flat_tables if t.grid_data),
                default=0,
            ),
            has_maturity_tier_axis=has_maturity_tier_axis,
            has_weight_values=has_weight_values,
        )

    def _profile_content(self, blocks: list[RawContentBlock]) -> ContentStructuralProfile:
        heading_blocks = [b for b in blocks if b.heading_level > 0]
        clause_blocks = [b for b in blocks if b.is_list_item]
        max_depth = max((b.heading_level for b in heading_blocks), default=0)

        # 章节编号格式推断
        numbered = [b.heading_number for b in heading_blocks if b.heading_number]
        if numbered:
            max_dots = max(n.count(".") for n in numbered)
            pattern = ".".join(["N"] * (max_dots + 1))
        else:
            pattern = ""

        return ContentStructuralProfile(
            block_count=len(blocks),
            heading_block_count=len(heading_blocks),
            clause_block_count=len(clause_blocks),
            max_heading_depth=max_depth,
            heading_number_pattern=pattern,
        )

    # ── 空表兜底 ──────────────────────────────────────────────────────────────

    def _empty_profile(self, table: RawTable) -> TableStructuralProfile:
        from contracts.structural_profile import DocumentTextSignals
        return TableStructuralProfile(
            source_table_id=table.source_table_id,
            source_page=table.source_page,
            col_count=0,
            row_count=0,
            header_signature=TableHeaderSignature(
                raw_headers=[], normalized_headers=[],
                header_col_count=0, has_multi_row_header=False,
            ),
            column_stats=[],
            pattern_candidates=[StructuralPatternCandidate(
                pattern=StructuralPattern.UNKNOWN,
                confidence=0.0,
                evidence=["empty_grid"],
            )],
            top_pattern=StructuralPattern.UNKNOWN,
            top_pattern_confidence=0.0,
        )

    def _detect_multi_row_header(self, grid: list) -> bool:
        if len(grid) < 2:
            return False
        row1 = [_cell_str(c) for c in grid[0]]
        row2 = [_cell_str(c) for c in grid[1]]
        level_count_r1 = sum(1 for h in row1 if _is_level_token(h))
        level_count_r2 = sum(1 for h in row2 if _is_level_token(h))
        return level_count_r2 > level_count_r1
