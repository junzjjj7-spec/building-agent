"""
normalizers/passthrough.py
===========================
PassthroughNormalizer：合法直通处理器。

用于 scoring_rule_table / process_description_table /
reference_lookup_table / skip 等暂时没有专用处理器的角色。
输出 normalization_status = PASSTHROUGH（不是静默通过）。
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

# 通用列语义识别：表头文字本身说明了这一列是什么，不依赖列在表里的
# 物理顺序/位置。这几个词是层级化指标表（一级/二级/采集项）的标准
# 表头写法，跟 normalizers/weighted_indicator.py 里 _SKIP_LABELS 已经
# 识别的是同一套词——那边用来"遇到就跳过不当内容读"，这里用来
# "遇到就标记这一列的角色"，是同一个识别，两种用途。
_COLUMN_ROLE_BY_HEADER: dict[str, str] = {
    "一级指标": "primary_indicator",
    "二级指标": "secondary_indicator",
    "采集项": "collection_item",
    "三级指标": "collection_item",
    "序号": "sequence",
    "编号": "sequence",
    "题目": "question_text",
    "问题": "question_text",
    "选项类型": "option_type",
    "题型": "option_type",
}


def _column_role_hint(header_text: str) -> str:
    cleaned = re.sub(r"\s+", "", str(header_text or ""))
    return _COLUMN_ROLE_BY_HEADER.get(cleaned, "")


class PassthroughNormalizer(TableNormalizer):

    @property
    def supported_semantic_role(self) -> str:
        return "*"   # 接受所有角色（作为兜底）

    def normalize_batch(
        self,
        tables: list,
        context: NormalizationContext,
        normalization_plan: NormalizationPlan,
    ) -> list[NormalizedTable]:
        results = []
        for seq, raw_table in enumerate(tables):
            grid = raw_table.grid_data if hasattr(raw_table, "grid_data") else []
            header_row = grid[0] if grid else []
            data_rows = grid[1:] if len(grid) > 1 else []

            columns = [
                NormalizedColumn(
                    column_id=f"C{i}",
                    original_indices=[i],
                    original_header=str(c).strip() if c is not None else "",
                    normalized_header=str(c).strip() if c is not None else "",
                    role_hint=_column_role_hint(c),
                )
                for i, c in enumerate(header_row)
            ]

            rows = [
                NormalizedRow(
                    row_id=f"R{r_idx}",
                    cells={
                        f"C{c_idx}": NormalizedCell(
                            column_id=f"C{c_idx}",
                            raw_value=str(cell).strip() if cell is not None else "",
                        )
                        for c_idx, cell in enumerate(row)
                    },
                    source_page=getattr(raw_table, "source_page", 0),
                    source_row_index=r_idx + 1,
                )
                for r_idx, row in enumerate(data_rows)
            ]

            status = (
                NormalizationStatus.SKIPPED
                if context.semantic_role == "skip"
                else NormalizationStatus.PASSTHROUGH
            )

            results.append(NormalizedTable(
                normalized_table_id=normalized_table_id(
                    context.document_id, seq
                ),
                source_table_id=raw_table.source_table_id,
                semantic_role=context.semantic_role,
                normalizer_used="PassthroughNormalizer",
                normalization_status=status,
                columns=columns,
                rows=rows,
                lineage=NormalizedTableLineage(
                    source_table_ids=[raw_table.source_table_id]
                ),
                normalization_issues=[],
                requires_review=status == NormalizationStatus.PASSTHROUGH,
            ))
        return results
