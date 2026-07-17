"""
stages/stage_neg0_5_structural_repair.py
==========================================
Stage -0.5：StructuralRepairStage（结构损伤预修复）

输入：RawDocumentBundle（Stage -1 的输出，可能带有上游抽取/展平引入的结构损伤）
输出：(修复后的 RawDocumentBundle, StructuralRepairReport)

原则（项目计划书 5.1）
----------------------
- 在 Stage 0（结构画像）之前运行，修复发生在最早的位置，
  避免下游所有阶段都构建在损伤数据之上。
- 不覆盖原始内容：仅在确认高置信度时才修改 bundle 副本，
  原始数据通过 RepairAction.before 保留。
- 低置信度异常只记录到 unresolved，不自动修改。
- 已接入规则：
    1. CROSS_PAGE_MERGE_SPLIT（跨页表格行合并）
    2. SUBSCRIPT_HEADING_NUMBER_DAMAGE（标题编号被 <sub> 标签污染，
       GBT36073_2025 回归样本，MinerU 3.4.0 把编号里的分隔符解析成了
       <sub> 标签）
    3. HEADING_NUMBER_SEPARATOR_LOSS（标题编号分隔符丢失，GBT36073_2025 回归样本）
    4. COMPLEX_TABLE_HTML_DAMAGE（complex_table HTML 重建损伤，
       GBT43439_2023 回归样本；仅 header_body_leak 的安全子集自动修复，
       其余损伤类型全部进 unresolved）
  后续 structural_consistency_checker 等规则按相同方式接入 _REPAIRERS
  或独立的 Stage 1.5。
"""

from __future__ import annotations

import logging

from contracts import RawDocumentBundle, StructuralRepairReport
from repair.complex_table_damage import ComplexTableDamageDetector, FlatTableOcrNoiseCleaner
from repair.table_structure_repair import CrossPageMergeRepairer, GarbledCellDetector
from repair.heading_number_repair import HeadingNumberRepairer
from repair.heading_number_repair_subtag import SubscriptHeadingNumberRepairer

logger = logging.getLogger(__name__)

# 已接入的修复器列表；新增规则时在此追加。
# 顺序：先修表格结构（CrossPageMergeRepairer 只动 flat_tables），
# 再修标题编号——SubscriptHeadingNumberRepairer 必须排在 HeadingNumberRepairer
# 前面：先把 <sub> 标签污染的编号前缀还原成干净数字串，
# HeadingNumberRepairer 的"压缩编号"/"编号丢失"判断才能拿到正确的输入，
# 不会把"3<sub>.</sub>2"误判成"编号整体丢失"。
# FlatTableOcrNoiseCleaner 排在最后：它跟 table_type 无关，对全部
# flat_tables 格子生效，放最后能顺带清理前面几个修复器（尤其
# ComplexTableDamageDetector 的 header_body_leak 合并）写回的新内容里
# 残留的噪音，不会因为顺序提前而清理到还没被结构修复过的旧内容。
_REPAIRERS = [
    CrossPageMergeRepairer(),
    GarbledCellDetector(),
    ComplexTableDamageDetector(),
    SubscriptHeadingNumberRepairer(),
    HeadingNumberRepairer(),
    FlatTableOcrNoiseCleaner(),
]


class StructuralRepairStage:
    """Stage -0.5 入口：依次运行所有已接入的结构修复规则。"""

    def repair(self, bundle: RawDocumentBundle) -> tuple[RawDocumentBundle, StructuralRepairReport]:
        report = StructuralRepairReport(document_id=bundle.document_id)
        current = bundle

        for repairer in _REPAIRERS:
            current, repairs, unresolved = repairer.repair_bundle(current, bundle.document_id)
            report.repairs.extend(repairs)
            report.unresolved.extend(unresolved)

        if report.repairs or report.unresolved:
            logger.info(
                "[StructuralRepairStage] %s: %d 处自动修复, %d 处待复核",
                bundle.document_id, report.repair_count, report.unresolved_count,
            )
        return current, report
