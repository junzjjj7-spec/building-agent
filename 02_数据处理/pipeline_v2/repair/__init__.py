"""
repair/
========
Stage -0.5（结构损伤预修复）规则集合。

每个规则模块导出一个 `repair_table(table, document_id) -> (new_table, actions, unresolved)`
风格的函数/类，由 stages/stage_neg0_5_structural_repair.py 统一调度。

当前已实现
----------
- table_structure_repair.CrossPageMergeRepairer
    检测并修复"跨页表格行合并"损伤（CROSS_PAGE_MERGE_SPLIT）。
- heading_number_repair.HeadingNumberRepairer
    检测并修复"标题编号分隔符丢失"损伤（HEADING_NUMBER_SEPARATOR_LOSS），
    以 GBT36073_2025 为黄金回归样本实测确认的真实损伤模式。
- complex_table_damage.ComplexTableDamageDetector
    诊断"complex_table HTML 重建损伤"（COMPLEX_TABLE_HTML_DAMAGE），
    以 GBT43439_2023 为黄金回归样本。阶段二 B-1：仅 header_body_leak 的
    安全子集自动修复（目标正文格必须存在且未被任何其他 damage record
    命中，否则保持 diagnosed_only）；ghost_enum_cell / cross_column_split /
    duplicated_row_col 恒只报告不修——ghost_enum_cell 曾在阶段二设计时
    误判为"删掉就好"，经真实样本核实后发现幽灵列有时承载被错位挪动的
    真实正文，删除方向无法机械确定，已改为 auto_fix_candidate=False。
- html_table_reflatten（阶段二 A 传导机制，非修复器）
    修复后的 HTML → span 展开重展平 → reflatten_and_swap 替换
    bundle.flat_tables 中该表的 grid_data（原 grid 留在 RepairAction.before）。
    ComplexTableDamageDetector 的 header_body_leak 修复经此传导到 Stage 2。

规划中（项目计划书 5.1，尚未实现）
----------------------------------
- structural_consistency_checker.py  结构一致性检查（不修复，仅报警，对应 Stage 1.5）
"""

from .complex_table_damage import ComplexTableDamageDetector
from .table_structure_repair import CrossPageMergeRepairer
from .heading_number_repair import HeadingNumberRepairer

__all__ = ["ComplexTableDamageDetector", "CrossPageMergeRepairer", "HeadingNumberRepairer"]
