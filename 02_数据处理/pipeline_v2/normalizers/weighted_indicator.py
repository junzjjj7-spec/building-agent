"""
normalizers/weighted_indicator.py
===================================
WeightedIndicatorNormalizer

处理加权指标宽表。支持两种格式：

格式A（含权重）：
  行0: 一级指标名（重复）
  行1: 二级指标名 | 权重 | 二级指标名 | 权重 | ...

格式B（三级层级，无权重）：
  行0: 一级指标名（重复）
  行1: 二级指标名（重复）
  行2: 采集项名称

中小企业指标 T000 是格式B。
"""

from __future__ import annotations

import logging
import re

from contracts import (
    TableNormalizer, NormalizationContext, NormalizedTable,
    NormalizedColumn, NormalizedRow, NormalizedCell,
    NormalizedTableLineage, NormalizationStatus,
)
from contracts.document_understanding import NormalizationPlan
from utils.stable_id import normalized_table_id

logger = logging.getLogger(__name__)

_PERCENT_RE = re.compile(r"(\d+\.?\d*)\s*%")
_DECIMAL_RE = re.compile(r"^0?\.\d+$")

# 跳过这些无意义的列标签
_SKIP_LABELS = {"一级指标", "二级指标", "采集项", "指标", "序号", "编号", "权重", ""}


def _parse_weight(text: str) -> float | None:
    text = text.strip()
    m = _PERCENT_RE.search(text)
    if m:
        return round(float(m.group(1)) / 100, 4)
    if _DECIMAL_RE.match(text):
        return round(float(text), 4)
    return None


def _clean(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).strip()


class WeightedIndicatorNormalizer(TableNormalizer):

    @property
    def supported_semantic_role(self) -> str:
        return "weighted_indicator_table"

    def normalize_batch(
        self,
        tables: list,
        context: NormalizationContext,
        normalization_plan: NormalizationPlan,
    ) -> list[NormalizedTable]:
        results = []
        for seq, raw_table in enumerate(tables):
            result = self._normalize_one(raw_table, context, normalization_plan, seq)
            results.append(result)
        return results

    def _normalize_one(self, raw_table, context, plan, seq) -> NormalizedTable:
        grid = raw_table.grid_data if hasattr(raw_table, "grid_data") else []
        if not grid:
            return self._failed(raw_table, context, seq, ["empty_grid"])

        row_count = len(grid)

        if row_count == 2:
            # 格式A：行0=一级指标，行1=二级指标/权重交替
            columns, rows, issues = self._parse_two_row(grid, raw_table)
        elif row_count == 3:
            # 格式B：行0=一级，行1=二级，行2=采集项（三级层级）
            columns, rows, issues = self._parse_three_row(grid, raw_table)
        else:
            # 超过3行：尝试把前3行当格式B处理
            columns, rows, issues = self._parse_three_row(grid[:3], raw_table)
            issues.append(f"extra_rows_ignored: {row_count - 3}")

        return NormalizedTable(
            normalized_table_id=normalized_table_id(context.document_id, seq),
            source_table_id=raw_table.source_table_id,
            semantic_role=context.semantic_role,
            normalizer_used="WeightedIndicatorNormalizer",
            normalization_status=NormalizationStatus.NORMALIZED,
            columns=columns,
            rows=rows,
            lineage=NormalizedTableLineage(
                source_table_ids=[raw_table.source_table_id]
            ),
            normalization_issues=issues,
            requires_review=len(issues) > 0,
        )

    # ── 格式A：2行宽表（一级+二级/权重）────────────────────────────────────

    def _parse_two_row(self, grid, raw_table):
        """
        行0: 一级指标名（合并单元格，重复出现）
        行1: 二级指标名 | 权重值 | 二级指标名 | 权重值 | ...
        """
        issues = []
        cols = [
            NormalizedColumn("C_L1", [0], "一级指标", "一级指标"),
            NormalizedColumn("C_L2", [1], "二级指标", "二级指标"),
            NormalizedColumn("C_W",  [2], "权重",     "权重"),
            NormalizedColumn("C_WS", [3], "权重原文", "权重原文"),
        ]

        l1_row = [_clean(c) for c in grid[0]]
        l2_row = [_clean(c) for c in grid[1]]
        col_count = len(l1_row)

        # 前向填充一级指标
        current_l1 = ""
        l1_by_col = []
        for h in l1_row:
            if h and h not in _SKIP_LABELS:
                current_l1 = h
            l1_by_col.append(current_l1)

        rows = []
        seen = set()
        for col_idx in range(col_count):
            l1 = l1_by_col[col_idx]
            val = l2_row[col_idx] if col_idx < len(l2_row) else ""
            if not val or val in _SKIP_LABELS or not l1:
                continue

            w = _parse_weight(val)
            if w is not None:
                continue  # 这是权重值，不是指标名

            # 找右侧权重
            weight_val = None
            weight_src = ""
            if col_idx + 1 < col_count:
                right = l2_row[col_idx + 1] if col_idx + 1 < len(l2_row) else ""
                w2 = _parse_weight(right)
                if w2 is not None:
                    weight_val = w2
                    weight_src = right

            key = (l1, val)
            if key in seen:
                continue
            seen.add(key)

            rows.append(NormalizedRow(
                row_id=f"R{len(rows)}",
                cells={
                    "C_L1": NormalizedCell("C_L1", l1),
                    "C_L2": NormalizedCell("C_L2", val),
                    "C_W":  NormalizedCell("C_W",  str(weight_val) if weight_val is not None else ""),
                    "C_WS": NormalizedCell("C_WS", weight_src),
                },
                source_page=getattr(raw_table, "source_page", 0),
                source_row_index=1,
            ))

        return cols, rows, issues

    # ── 格式B：3行宽表（一级+二级+采集项）──────────────────────────────────

    def _parse_three_row(self, grid, raw_table):
        """
        行0: 一级指标名（合并单元格）
        行1: 二级指标名（合并单元格）
        行2: 采集项名称（每列独立）

        输出：每个采集项一行，含完整的三级路径
        权重标记为 absent_in_document（需从其他来源补充）
        """
        issues = []
        cols = [
            NormalizedColumn("C_L1",  [0], "一级指标", "一级指标"),
            NormalizedColumn("C_L2",  [1], "二级指标", "二级指标"),
            NormalizedColumn("C_L3",  [2], "采集项",   "采集项"),
            NormalizedColumn("C_W",   [3], "权重",     "权重"),
            NormalizedColumn("C_WS",  [4], "权重原文", "权重原文"),
        ]

        l1_row = [_clean(c) for c in grid[0]]
        l2_row = [_clean(c) for c in grid[1]]
        l3_row = [_clean(c) for c in grid[2]]
        col_count = len(l1_row)

        # 前向填充一级和二级
        current_l1, current_l2 = "", ""
        l1_by_col, l2_by_col = [], []
        for i in range(col_count):
            h1 = l1_row[i] if i < len(l1_row) else ""
            h2 = l2_row[i] if i < len(l2_row) else ""
            if h1 and h1 not in _SKIP_LABELS:
                current_l1 = h1
            if h2 and h2 not in _SKIP_LABELS:
                current_l2 = h2
            l1_by_col.append(current_l1)
            l2_by_col.append(current_l2)

        rows = []
        seen = set()
        for col_idx in range(col_count):
            l1 = l1_by_col[col_idx]
            l2 = l2_by_col[col_idx]
            l3 = l3_row[col_idx] if col_idx < len(l3_row) else ""

            if not l3 or l3 in _SKIP_LABELS or not l1:
                continue

            key = (l1, l2, l3)
            if key in seen:
                continue
            seen.add(key)

            rows.append(NormalizedRow(
                row_id=f"R{len(rows)}",
                cells={
                    "C_L1": NormalizedCell("C_L1", l1),
                    "C_L2": NormalizedCell("C_L2", l2),
                    "C_L3": NormalizedCell("C_L3", l3),
                    "C_W":  NormalizedCell("C_W",  ""),       # 权重待补充
                    "C_WS": NormalizedCell("C_WS", ""),
                },
                source_page=getattr(raw_table, "source_page", 0),
                source_row_index=2,
            ))

        if not rows:
            issues.append("three_row_table_no_items_extracted")
        else:
            issues.append(
                f"weight_absent: 权重未在本表中找到，"
                f"提取了 {len(rows)} 个采集项的三级层级关系"
            )

        logger.info(
            "[WeightedIndicatorNormalizer] 三级宽表: %d 个采集项（一级→二级→采集项）",
            len(rows),
        )
        return cols, rows, issues

    def _failed(self, raw_table, context, seq, issues) -> NormalizedTable:
        return NormalizedTable(
            normalized_table_id=normalized_table_id(context.document_id, seq),
            source_table_id=raw_table.source_table_id,
            semantic_role=context.semantic_role,
            normalizer_used="WeightedIndicatorNormalizer",
            normalization_status=NormalizationStatus.FAILED,
            normalization_issues=issues,
            requires_review=True,
        )