"""
normalizers/coordinate_table.py
=================================
CoordinateTableNormalizer：处理坐标记录表（如 T/AIITRE 10004 第6章表1）。

处理步骤
--------
1. 表头规范化（去空白、去换行）
2. 合并单元格前向填充（稀疏列 → 完整列）
3. 内容列按编号拆成原子条款
4. 联合键身份（所有维度列，禁止单列作为 ID）
5. 保留行级来源（page + row_index）

禁止
----
- 调用 canonical level 对齐逻辑
- 修改 semantic_role
- 输出 column_semantic_roles（Stage 3 的职责）
"""

from __future__ import annotations

import re
from contracts import (
    TableNormalizer, NormalizationContext, NormalizedTable,
    NormalizedColumn, NormalizedRow, NormalizedCell,
    NormalizedTableLineage, NormalizationStatus,
)
from contracts.document_understanding import NormalizationPlan
from utils.stable_id import normalized_table_id

# 条款编号正则：匹配 "1）" "2)" "a)" 等编号
_CLAUSE_LABEL_RE = re.compile(
    r"(?:([①②③④⑤⑥⑦⑧⑨⑩])|(\d+|[a-zA-Z])\s*[)）])\s*"
)
_TIER_RE = re.compile(r"^\s*(?:第\s*)?\d+\s*档?\s*$")


def _normalize_header(text: str) -> str:
    """去除换行和多余空白。"""
    return re.sub(r"\s+", "", str(text or "")).strip()


def _split_clauses(text: str) -> list[str]:
    """
    把含编号的长文本拆成原子条款列表。
    例：'1）实现…\n2）初步应用…' → ['实现…', '初步应用…']
    若无编号结构，返回 [text]（单条）。
    """
    text = text.strip()
    if not text:
        return []

    matches = []
    for match in _CLAUSE_LABEL_RE.finditer(text):
        if match.start() == 0 or text[match.start() - 1] in "\n;；。":
            matches.append(match)

    if not matches:
        return [text] if text else []

    cleaned = []
    for idx, match in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        item = text[match.end():end].strip()
        if item:
            cleaned.append(item)

    return cleaned if cleaned else [text]


class CoordinateTableNormalizer(TableNormalizer):

    @property
    def supported_semantic_role(self) -> str:
        return "maturity_coordinate_table"

    def normalize_batch(
        self,
        tables: list,
        context: NormalizationContext,
        normalization_plan: NormalizationPlan,
    ) -> list[NormalizedTable]:
        """坐标表每张独立处理（axis_group_id 应为 None）。"""
        results = []
        for seq, raw_table in enumerate(tables):
            result = self._normalize_one(raw_table, context, normalization_plan, seq)
            results.append(result)
        return results

    def _normalize_one(
        self,
        raw_table,
        context: NormalizationContext,
        plan: NormalizationPlan,
        seq: int,
    ) -> NormalizedTable:
        grid = raw_table.grid_data if hasattr(raw_table, "grid_data") else []
        issues: list[str] = []

        if not grid:
            return NormalizedTable(
                normalized_table_id=normalized_table_id(context.document_id, seq),
                source_table_id=raw_table.source_table_id,
                semantic_role=context.semantic_role,
                normalizer_used="CoordinateTableNormalizer",
                normalization_status=NormalizationStatus.FAILED,
                normalization_issues=["empty_grid"],
                requires_review=True,
            )

        header_row = grid[0]
        data_rows = grid[1:] if len(grid) > 1 else []

        # Step 1: 表头规范化
        raw_headers = [str(c).strip() if c is not None else "" for c in header_row]
        norm_headers = [_normalize_header(h) for h in raw_headers]
        col_count = len(norm_headers)

        columns = [
            NormalizedColumn(
                column_id=f"C{i}",
                original_indices=[i],
                original_header=raw_headers[i],
                normalized_header=norm_headers[i],
                role_hint=plan.column_role_hints.get(f"C{i}", ""),
            )
            for i in range(col_count)
        ]

        # 识别内容列（role_hint == content_candidate 或 avg_len 最大的列）
        content_col_ids = {
            cid for cid, hint in plan.column_role_hints.items()
            if hint == "content_candidate"
        }
        if not content_col_ids and col_count > 0:
            # 兜底：最后一列作为内容列
            content_col_ids = {f"C{col_count - 1}"}

        # Step 2: 前向填充（合并单元格）
        filled_rows = self._forward_fill(data_rows, col_count)

        # Step 3: 构建 NormalizedRow
        normalized_rows: list[NormalizedRow] = []
        for r_idx, row in enumerate(filled_rows):
            is_filled_row = r_idx < len(data_rows) and self._is_sparse_row(
                data_rows[r_idx], col_count
            )
            cells: dict[str, NormalizedCell] = {}
            for c_idx in range(col_count):
                col_id = f"C{c_idx}"
                raw_val = str(row[c_idx]).strip() if c_idx < len(row) else ""
                original_val = (
                    str(data_rows[r_idx][c_idx]).strip()
                    if r_idx < len(data_rows) and c_idx < len(data_rows[r_idx])
                    else raw_val
                )
                is_forward_filled = (original_val == "" and raw_val != "")

                # 内容列：拆分条款
                split_items: list[str] = []
                if col_id in content_col_ids and raw_val:
                    split_items = _split_clauses(raw_val)

                cells[col_id] = NormalizedCell(
                    column_id=col_id,
                    raw_value=raw_val,
                    split_items=split_items,
                    is_forward_filled=is_forward_filled,
                )

            normalized_rows.append(NormalizedRow(
                row_id=f"R{r_idx}",
                cells=cells,
                source_page=getattr(raw_table, "source_page", 0),
                source_row_index=r_idx + 1,
            ))

        if not normalized_rows:
            issues.append("no_data_rows")

        return NormalizedTable(
            normalized_table_id=normalized_table_id(context.document_id, seq),
            source_table_id=raw_table.source_table_id,
            semantic_role=context.semantic_role,
            normalizer_used="CoordinateTableNormalizer",
            normalization_status=NormalizationStatus.NORMALIZED,
            columns=columns,
            rows=normalized_rows,
            lineage=NormalizedTableLineage(
                source_table_ids=[raw_table.source_table_id]
            ),
            normalization_issues=issues,
            requires_review=len(issues) > 0,
        )

    # ── 辅助方法 ──────────────────────────────────────────────────────────────

    @staticmethod
    def _forward_fill(data_rows: list, col_count: int) -> list[list[str]]:
        """对稀疏列（合并单元格空位）做前向填充。"""
        filled: list[list[str]] = []
        last_values: list[str] = [""] * col_count

        for row in data_rows:
            row = CoordinateTableNormalizer._align_missing_leading_merge(
                row, col_count, last_values
            )
            new_row: list[str] = []
            for i in range(col_count):
                val = str(row[i]).strip() if i < len(row) and row[i] is not None else ""
                if val:
                    last_values[i] = val
                    new_row.append(val)
                else:
                    new_row.append(last_values[i])
            filled.append(new_row)

        return filled

    @staticmethod
    def _align_missing_leading_merge(
        row: list,
        col_count: int,
        last_values: list[str],
    ) -> list:
        if len(row) != col_count - 1:
            return row
        if not last_values or not str(last_values[0]).strip():
            return row
        first_value = str(row[0]).strip() if row else ""
        if not _TIER_RE.match(first_value):
            return row
        return [""] + list(row)

    @staticmethod
    def _is_sparse_row(row: list, col_count: int) -> bool:
        """判断一行是否是稀疏行（有空格的合并单元格行）。"""
        empty = sum(
            1 for i in range(col_count)
            if i >= len(row) or not str(row[i]).strip()
        )
        return empty > 0
