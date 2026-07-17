"""
repair/html_table_reflatten.py
================================
complex_table 修复传导架构（Task #8 阶段二 A）。

数据路径
--------
    修复后的 HTML → `flatten_html_table`（span 展开重展平）
    → `reflatten_and_swap`（替换 bundle.flat_tables 中该表的 grid_data，
      原 grid 完整保留在 RepairAction.before）
    → Stage 2 起的所有下游阶段照常消费 bundle.flat_tables，无需感知修复。

可行性依据（2026-07-03 实验，已固化为
tests/test_complex_table_repair_view.py 的真实数据回归）：
GBT43439 全部 9 张无损伤 complex_table 上，本展平器与外部预展平器
逐格一致；被诊断出损伤的 11 张表必然不一致（外部展平器对损伤表
做过自己的部分搬运——修好 HTML 后重展平的结果比外部版本更干净）。

本模块只提供传导机制，不含任何修复规则；具体损伤的修复
（ghost_enum_cell 删格、header_body_leak 尾巴归位等）在阶段二 B 实现，
修复器产出修复后的 HTML 行后调用 `reflatten_and_swap` 完成传导。
"""

from __future__ import annotations

import copy
import re
from html.parser import HTMLParser
from typing import Any

from contracts import RepairAction

REPAIR_RULE_ID = "COMPLEX_TABLE_HTML_REPAIR"


class _SpanGridParser(HTMLParser):
    """把 <table> HTML 解析成 rowspan/colspan 展开（文本复制）的二维数组。

    展开语义与既有外部预展平工具一致：跨行/跨列单元格的文本
    复制到其覆盖的每一个格。
    """

    def __init__(self) -> None:
        super().__init__()
        self.grid: list[list[str]] = []
        self._pending: dict[tuple[int, int], str] = {}
        self._row_idx = -1
        self._col_cursor = 0
        self._cell: list[str] | None = None
        self._cell_attrs: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row_idx += 1
            self._col_cursor = 0
            self.grid.append([])
        elif tag in ("td", "th"):
            self._cell = []
            self._cell_attrs = dict(attrs)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            text = re.sub(r"\s+", " ", "".join(self._cell)).strip()
            rowspan = self._span(self._cell_attrs.get("rowspan"))
            colspan = self._span(self._cell_attrs.get("colspan"))
            row = self.grid[self._row_idx]
            self._drain_pending(row)
            for _ in range(colspan):
                row.append(text)
                for r in range(1, rowspan):
                    self._pending[(self._row_idx + r, self._col_cursor)] = text
                self._col_cursor += 1
            self._cell = None
            self._cell_attrs = {}
        elif tag == "tr" and self._row_idx >= 0:
            self._drain_pending(self.grid[self._row_idx])

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def _drain_pending(self, row: list[str]) -> None:
        while (self._row_idx, self._col_cursor) in self._pending:
            row.append(self._pending.pop((self._row_idx, self._col_cursor)))
            self._col_cursor += 1

    @staticmethod
    def _span(value) -> int:
        try:
            return max(1, int(str(value)))
        except (TypeError, ValueError):
            return 1


def flatten_html_table(html: str) -> list[list[str]]:
    parser = _SpanGridParser()
    parser.feed(html or "")
    return parser.grid


def reflatten_and_swap(
    bundle,
    source_table_id: str,
    repaired_html: str,
    *,
    confidence: float,
    reason: str,
    provenance: list[dict[str, Any]] | None = None,
) -> tuple[Any, RepairAction]:
    """用修复后的 HTML 重展平并替换 bundle 中该表的 grid_data。

    返回 (新 bundle, RepairAction)。原 bundle 与其余表对象不被修改；
    原始 grid 完整保留在 RepairAction.before（Stage -0.5 审计契约）。
    row_index=-1 表示整表替换，非单行修复。
    """
    target = bundle.get_table(source_table_id)
    if target is None:
        raise KeyError(f"bundle 中不存在表 {source_table_id}")

    new_grid = flatten_html_table(repaired_html)
    new_table = copy.copy(target)
    new_table.grid_data = new_grid

    new_bundle = copy.copy(bundle)
    new_bundle.flat_tables = [
        new_table if t.source_table_id == source_table_id else t
        for t in bundle.flat_tables
    ]

    action = RepairAction(
        rule_id=REPAIR_RULE_ID,
        source_table_id=source_table_id,
        row_index=-1,
        confidence=confidence,
        reason=reason,
        before={"grid_data": target.grid_data},
        after={
            "grid_data": new_grid,
            "repaired_html": repaired_html,
            "provenance": provenance or [],
        },
    )
    return new_bundle, action
