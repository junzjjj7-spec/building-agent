"""
builders/coordinate_records_builder.py
========================================
CoordinateRecordsBuilder

从 AnnotatedTable（坐标表）+ NormalizedTable 构建 CoordinateRecordsSection。

关键约束
--------
- coordinate_id 必须是四维联合键（stage+tier+breadth+depth）
- 不允许单列作为 ID
- 每条要求保留行级 source_ref
"""

from __future__ import annotations

import logging

from contracts import (
    AnnotatedTable, NormalizedTable,
    CoordinateRecordsSection, MaturityCoordinate,
    RequirementText, SourceRef, SourceRefType, SectionType,
    PlanType,
)
from utils.stable_id import coordinate_id, stable_id

logger = logging.getLogger(__name__)


class CoordinateRecordsBuilder:

    def __init__(self, document_id: str, section_id: str):
        self._doc_id = document_id
        self._section_id = section_id

    def build(
        self,
        annotated_tables: list[AnnotatedTable],
        normalized_tables: list[NormalizedTable],
    ) -> CoordinateRecordsSection:
        """
        从所有 maturity_coordinate_table 的标注结果构建坐标 section。
        """
        # 建立 normalized_table_id → NormalizedTable 的快速查找
        nt_map = {nt.normalized_table_id: nt for nt in normalized_tables}

        coordinates: list[MaturityCoordinate] = []
        seen_ids: set[str] = set()

        for at in annotated_tables:
            if at.semantic_role != "maturity_coordinate_table":
                continue

            nt = nt_map.get(at.normalized_table_id)
            if not nt:
                logger.warning(
                    "[CoordinateRecordsBuilder] 找不到 NormalizedTable: %s",
                    at.normalized_table_id,
                )
                continue

            # 从 structure_plan 获取列角色
            plan = at.structure_plan
            if not hasattr(plan, 'identity_columns'):
                logger.warning(
                    "[CoordinateRecordsBuilder] 表 %s 无 identity_columns，跳过",
                    at.source_table_id,
                )
                continue

            identity_cols = plan.identity_columns    # 如 ["C0","C1","C2","C3"]
            content_cols = plan.content_columns      # 如 ["C4"]

            # 获取列语义映射（用于推断哪列是 stage/tier/breadth/depth）
            csm = at.column_semantic_mapping
            stage_col = self._find_col_by_semantic(csm, "MaturityStage", identity_cols)
            tier_col = self._find_col_by_semantic(csm, "MaturityTier", identity_cols)
            breadth_col = self._find_col_by_semantic(csm, "CoverageBreadth", identity_cols)
            depth_col = self._find_col_by_semantic(csm, "CoverageDepth", identity_cols)

            # 兜底：按位置顺序分配（若语义映射不完整）
            if not all([stage_col, tier_col, breadth_col, depth_col]):
                if len(identity_cols) >= 4:
                    stage_col = stage_col or identity_cols[0]
                    tier_col = tier_col or identity_cols[1]
                    breadth_col = breadth_col or identity_cols[2]
                    depth_col = depth_col or identity_cols[3]

            for row in nt.rows:
                stage_val = row.cells.get(stage_col, None)
                tier_val = row.cells.get(tier_col, None)
                breadth_val = row.cells.get(breadth_col, None)
                depth_val = row.cells.get(depth_col, None)

                stage = stage_val.raw_value if stage_val else ""
                tier_str = tier_val.raw_value if tier_val else ""
                breadth = breadth_val.raw_value if breadth_val else ""
                depth = depth_val.raw_value if depth_val else ""

                if not all([stage, tier_str, breadth, depth]):
                    logger.debug(
                        "[CoordinateRecordsBuilder] 行 %s 维度不完整，跳过: "
                        "stage=%s tier=%s breadth=%s depth=%s",
                        row.row_id, stage, tier_str, breadth, depth,
                    )
                    continue

                # 解析档次编号（如 "1档" → 1）
                tier_num = self._parse_tier_number(tier_str)

                # 四维联合键
                cid = stable_id(
                    self._doc_id,
                    at.source_table_id,
                    stage,
                    str(tier_num),
                    breadth,
                    depth,
                    prefix="MC",
                )

                if cid in seen_ids:
                    logger.warning(
                        "[CoordinateRecordsBuilder] 重复坐标 ID: %s (stage=%s tier=%s)",
                        cid, stage, tier_str,
                    )
                    continue
                seen_ids.add(cid)

                # 构建关键要求列表
                key_requirements: list[RequirementText] = []
                for content_col in content_cols:
                    cell = row.cells.get(content_col)
                    if not cell or not cell.raw_value:
                        continue

                    items = cell.split_items if cell.split_items else [cell.raw_value]
                    for clause_idx, item_text in enumerate(items):
                        if not item_text.strip():
                            continue
                        req_id = stable_id(
                            self._doc_id, at.source_table_id, stage, str(tier_num),
                            breadth, depth, str(clause_idx),
                            prefix="KR",
                        )
                        key_requirements.append(RequirementText(
                            requirement_id=req_id,
                            original_text=item_text,
                            normalized_text=item_text.strip(),
                            source_refs=[SourceRef(
                                source_type=SourceRefType.MINERU_TABLE,
                                source_table_id=at.source_table_id,
                                page=row.source_page,
                                row_index=row.source_row_index,
                                column_id=content_col,
                            )],
                            clause_label=str(clause_idx + 1),
                            extraction_confidence=at.annotation_confidence,
                        ))

                coord = MaturityCoordinate(
                    coordinate_id=cid,
                    maturity_stage=stage,
                    maturity_tier=tier_num,
                    coverage_breadth=breadth,
                    coverage_depth=depth,
                    key_requirements=key_requirements,
                    source_refs=[SourceRef(
                        source_type=SourceRefType.MINERU_TABLE,
                        source_table_id=at.source_table_id,
                        page=row.source_page,
                        row_index=row.source_row_index,
                    )],
                )
                coordinates.append(coord)

        logger.info(
            "[CoordinateRecordsBuilder] %s: %d 个有效坐标记录",
            self._doc_id, len(coordinates),
        )

        return CoordinateRecordsSection(
            section_id=self._section_id,
            coordinates=coordinates,
        )

    @staticmethod
    def _find_col_by_semantic(
        csm: dict[str, str], semantic_type: str, identity_cols: list[str]
    ) -> str:
        """从列语义映射中找到对应语义类型的列 ID。"""
        for col_id, sem in csm.items():
            if sem == semantic_type and col_id in identity_cols:
                return col_id
        return ""

    @staticmethod
    def _parse_tier_number(tier_str: str) -> int:
        """从档次字符串中提取数字，如 '1档' → 1，'第3档' → 3。"""
        import re
        m = re.search(r"\d+", tier_str)
        return int(m.group()) if m else 0
