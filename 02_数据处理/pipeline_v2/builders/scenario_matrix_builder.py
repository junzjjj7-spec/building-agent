"""
builders/scenario_matrix_builder.py
=====================================
ScenarioMatrixBuilder

从 level_requirement_matrix 类型的 NormalizedTable 构建场景矩阵 section。
"""

from __future__ import annotations

import logging
import re

from contracts import (
    AnnotatedTable, NormalizedTable, SectionType,
    SourceRef, SourceRefType, GenericSection,
)
from utils.stable_id import stable_id, scenario_id

logger = logging.getLogger(__name__)


def _clean(text: str) -> str:
    """去除换行、合并空白、去首尾空格。"""
    text = re.sub(r"[\n\r]+", " ", str(text or ""))
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _norm_key(text: str) -> str:
    """用于比较的规范化：去所有空白。换行导致的'产品 生命周期'和'产品生命周期'视为相同。"""
    return re.sub(r"\s+", "", str(text or ""))


def _is_header_word(text: str) -> bool:
    """判断是否是误读的表头词。"""
    c = _clean(text)
    if not c:
        return True
    compact = re.sub(r"[\s()（）]+", "", c)
    if compact in {
        "一级指标",
        "二级指标",
        "业务场景",
        "二级指标业务场景",
        "指标",
        "场景",
        "序号",
        "编号",
    }:
        return True
    if len(c) <= 8 and any(kw in c for kw in ["指标", "场景", "序号", "编号"]):
        return True
    return False


def _is_reference_factor_table(nt: NormalizedTable) -> bool:
    headers = "".join(_clean(c.normalized_header or c.original_header) for c in nt.columns)
    if any(token in headers for token in ("折标准煤", "折标", "系数", "计量单位", "单位")):
        return True
    sample = " ".join(
        _clean(cell.raw_value)
        for row in nt.rows[:5]
        for cell in row.cells.values()
    )
    return "吨标准煤" in sample or "标准煤" in sample


class ScenarioMatrixBuilder:

    def __init__(self, document_id: str, section_id: str):
        self._doc_id = document_id
        self._section_id = section_id

    def build(
        self,
        annotated_tables: list[AnnotatedTable],
        normalized_tables: list[NormalizedTable],
    ) -> GenericSection:

        matrix_tables = [
            nt for nt in normalized_tables
            if nt.semantic_role == "level_requirement_matrix"
            and nt.normalization_status.value == "normalized"
            and not _is_reference_factor_table(nt)
        ]

        if not matrix_tables:
            logger.warning("[ScenarioMatrixBuilder] 无 normalized 场景矩阵表")
            return GenericSection(
                section_id=self._section_id,
                section_type=SectionType.SCENARIO_MATRIX,
                raw_data={"scenario_groups": [], "scenarios": []},
            )

        # 从主表检测等级列位置
        main_table = matrix_tables[0]
        level_cols = self._detect_level_columns(main_table)

        scenario_groups: dict[str, dict] = {}
        scenarios: list[dict] = []
        seen_scenarios: set[str] = set()
        seen_norm_keys: set[str] = set()
        current_group = ""
        current_group_id = ""

        for nt in matrix_tables:
            col_ids = [c.column_id for c in nt.columns]
            group_col = col_ids[0] if len(col_ids) > 0 else None
            scene_col = col_ids[1] if len(col_ids) > 1 else None
            # 续表可能没有等级列表头，按位置用 level_cols 对齐
            eff_level_cols = level_cols if level_cols else (col_ids[2:] if len(col_ids) > 2 else [])

            for row in nt.rows:
                # 场景组（前向填充，与所有已有组名做归一化比较）
                if group_col:
                    gv = _clean(row.cells.get(group_col, type('', (), {'raw_value': ''})()).raw_value if row.cells.get(group_col) else "")
                    gv = re.sub(r"\*$", "", gv).strip()
                    if gv and not _is_header_word(gv):
                        gv_norm = _norm_key(gv)
                        # 在已有组中查找归一化匹配
                        matched_group = None
                        for existing_gid, existing_g in scenario_groups.items():
                            if _norm_key(existing_g["group_name"]) == gv_norm:
                                matched_group = existing_g
                                break
                        if matched_group:
                            current_group = matched_group["group_name"]
                            current_group_id = existing_gid
                        elif gv_norm != _norm_key(current_group):
                            current_group = gv
                            current_group_id = stable_id(self._doc_id, gv, prefix="SG")
                            if current_group_id not in scenario_groups:
                                scenario_groups[current_group_id] = {
                                    "group_id": current_group_id,
                                    "group_name": gv,
                                    "scenario_ids": [],
                                }

                # 具体场景名称
                if scene_col:
                    sv_raw = row.cells.get(scene_col)
                    sv = _clean(sv_raw.raw_value if sv_raw else "")
                    sv = re.sub(r"\*$", "", sv).strip()
                else:
                    sv = ""

                # 过滤表头行和空行
                if _is_header_word(sv):
                    continue

                is_required = "*" in (
                    (row.cells.get(scene_col).raw_value if scene_col and row.cells.get(scene_col) else "") +
                    (row.cells.get(group_col).raw_value if group_col and row.cells.get(group_col) else "")
                )

                scn_id = scenario_id(self._doc_id, _clean(current_group), sv)
                sv_norm = _norm_key(sv)
                if scn_id in seen_scenarios or sv_norm in seen_norm_keys:
                    continue
                seen_scenarios.add(scn_id)
                seen_norm_keys.add(sv_norm)

                # 各等级要求
                level_requirements = []
                for level_idx, lcol in enumerate(eff_level_cols):
                    cell = row.cells.get(lcol)
                    req_text = _clean(cell.raw_value if cell else "")
                    if not req_text:
                        continue
                    req_id = stable_id(
                        self._doc_id, current_group, sv, str(level_idx + 1), prefix="SR"
                    )
                    level_requirements.append({
                        "level": level_idx + 1,
                        "level_label": self._level_labels[level_idx] if level_idx < len(self._level_labels) else str(level_idx + 1),
                        "requirement_id": req_id,
                        "original_text": req_text,
                        "source_ref": {
                            "source_table_id": nt.source_table_id,
                            "page": row.source_page,
                            "row_index": row.source_row_index,
                        },
                    })

                scenarios.append({
                    "scenario_id": scn_id,
                    "scenario_name": sv,
                    "group_id": current_group_id,
                    "group_name": current_group,
                    "is_required": is_required,
                    "level_requirements": level_requirements,
                })

                if current_group_id and current_group_id in scenario_groups:
                    if scn_id not in scenario_groups[current_group_id]["scenario_ids"]:
                        scenario_groups[current_group_id]["scenario_ids"].append(scn_id)

        logger.info(
            "[ScenarioMatrixBuilder] %s: %d 个场景组, %d 个具体场景",
            self._doc_id, len(scenario_groups), len(scenarios),
        )

        return GenericSection(
            section_id=self._section_id,
            section_type=SectionType.SCENARIO_MATRIX,
            raw_data={
                "scenario_groups": list(scenario_groups.values()),
                "scenarios": scenarios,
            },
        )

    def _detect_level_columns(self, nt: NormalizedTable) -> list[str]:
        """从归一化表列头读取等级列和等级标签。前两列是场景组+场景名，余下列为等级列。"""
        col_ids = [c.column_id for c in nt.columns]
        level_cols = col_ids[2:] if len(col_ids) > 2 else col_ids
        # 同时存储等级标签（从列头读取，归一化后应为"一级""二级"等）
        self._level_labels = [
            _clean(nt.columns[int(cid[1:])].normalized_header) if cid[1:].isdigit() else cid
            for cid in level_cols
        ] if level_cols else []
        return level_cols
