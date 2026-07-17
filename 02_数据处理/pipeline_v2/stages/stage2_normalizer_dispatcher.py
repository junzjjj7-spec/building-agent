"""
stages/stage2_normalizer_dispatcher.py
========================================
Stage 2：TableNormalizerDispatcher

职责
----
- 按 semantic_role 严格互斥地分派 Normalizer
- 按 axis_group_id 分组，同组表批量处理
- 未注册角色输出 normalization_status=UNHANDLED（不静默通过）
- 一个源表可以输出多个 NormalizedTable（Normalizer 返回 list）

输入：RawDocumentBundle + DocumentUnderstanding
输出：list[NormalizedTable]
"""

from __future__ import annotations

import logging
from collections import defaultdict

from contracts import (
    RawDocumentBundle, NormalizedTable, NormalizationContext,
    NormalizationStatus, NormalizedTableLineage,
)
from contracts.document_understanding import DocumentUnderstanding, NormalizationPlan
from normalizers.coordinate_table import CoordinateTableNormalizer
from normalizers.level_matrix import LevelMatrixNormalizer
from normalizers.passthrough import PassthroughNormalizer
from normalizers.weighted_indicator import WeightedIndicatorNormalizer
from utils.stable_id import normalized_table_id

logger = logging.getLogger(__name__)

# ── Normalizer 注册表（semantic_role → Normalizer 类）────────────────────────
# 严格一一对应，不允许一个角色对应多个 Normalizer

_NORMALIZER_REGISTRY: dict[str, type] = {
    "maturity_coordinate_table":   CoordinateTableNormalizer,
    "level_requirement_matrix":    LevelMatrixNormalizer,
    "scoring_rule_table":          PassthroughNormalizer,
    "process_description_table":   PassthroughNormalizer,
    "reference_lookup_table":      PassthroughNormalizer,
    "skip":                        PassthroughNormalizer,
    # 待实现
    "weighted_indicator_table":    WeightedIndicatorNormalizer,
    "question_option_table":       PassthroughNormalizer,   # TODO: QuestionOptionNormalizer
}


class TableNormalizerDispatcher:
    """Stage 2 实现。"""

    def dispatch(
        self,
        bundle: RawDocumentBundle,
        understanding: DocumentUnderstanding,
        ghost_column_decisions_cache: dict[str, dict] | None = None,
    ) -> list[NormalizedTable]:
        """
        处理所有表，返回 NormalizedTable 列表。
        顺序：按 bundle.flat_tables 中的表顺序。

        ghost_column_decisions_cache：Task #51-C"候选标注+人工确认"机制的
        生产接入点——按 source_hash 索引的人工确认过的幽灵列方向决策
        （`normalizers/ghost_column_repair.py::load_ghost_column_decision_
        cache` 读出的格式）。只透传给 `LevelMatrixNormalizer`，其余
        Normalizer 不关心这个参数。默认 None，不影响任何现有调用方。
        """
        # 按 axis_group_id 分组（None 为各自独立）
        groups: dict[str | None, list[tuple]] = defaultdict(list)
        # tuple: (raw_table, TableSemanticAssignment)

        assignment_map = {
            a.source_table_id: a
            for a in understanding.table_assignments
        }

        for raw_table in bundle.flat_tables:
            assignment = assignment_map.get(raw_table.source_table_id)
            if assignment is None:
                # 没有分配记录：标记为 UNHANDLED
                logger.warning(
                    "[Stage2] 表 %s 无分配记录，标记为 UNHANDLED",
                    raw_table.source_table_id,
                )
                groups["__no_assignment__"].append((raw_table, None))
                continue

            role = assignment.semantic_role.value
            group_key = assignment.normalization_plan.axis_group_id or f"__solo_{raw_table.source_table_id}__"
            groups[group_key].append((raw_table, assignment))

        all_results: list[NormalizedTable] = []
        nt_seq = 0

        for group_key, items in groups.items():

            # 无分配记录的表
            if group_key == "__no_assignment__":
                for raw_table, _ in items:
                    all_results.append(self._make_unhandled(
                        raw_table, bundle.document_id, nt_seq, "no_assignment"
                    ))
                    nt_seq += 1
                continue

            # 同一 axis_group 内所有表的 semantic_role 应相同
            roles = {a.semantic_role.value for _, a in items}
            if len(roles) > 1:
                logger.warning(
                    "[Stage2] axis_group %s 内有多个 semantic_role: %s，"
                    "按首个处理",
                    group_key, roles,
                )

            first_assignment = items[0][1]
            role = first_assignment.semantic_role.value
            plan = first_assignment.normalization_plan

            normalizer_cls = _NORMALIZER_REGISTRY.get(role)

            if normalizer_cls is None:
                # 未注册的角色 → UNHANDLED
                for raw_table, _ in items:
                    logger.warning(
                        "[Stage2] 未注册 semantic_role: %s，表 %s 标记为 UNHANDLED",
                        role, raw_table.source_table_id,
                    )
                    all_results.append(self._make_unhandled(
                        raw_table, bundle.document_id, nt_seq,
                        f"no_normalizer_for_role_{role}"
                    ))
                    nt_seq += 1
                continue

            if normalizer_cls is LevelMatrixNormalizer:
                normalizer = normalizer_cls(
                    confirmed_decisions_cache=ghost_column_decisions_cache
                )
            else:
                normalizer = normalizer_cls()
            raw_tables = [t for t, _ in items]

            context = NormalizationContext(
                document_id=bundle.document_id,
                semantic_role=role,
                axis_group_id=plan.axis_group_id,
                expected_axis_labels=plan.expected_axis_labels,
                sibling_table_ids=[t.source_table_id for t in raw_tables],
            )

            try:
                if self._requires_per_table_plan(items):
                    batch_results = []
                    for raw_table, assignment in items:
                        per_context = NormalizationContext(
                            document_id=bundle.document_id,
                            semantic_role=role,
                            axis_group_id=plan.axis_group_id,
                            expected_axis_labels=plan.expected_axis_labels,
                            sibling_table_ids=[t.source_table_id for t in raw_tables],
                        )
                        batch_results.extend(
                            normalizer.normalize_batch(
                                [raw_table],
                                per_context,
                                assignment.normalization_plan,
                            )
                        )
                else:
                    batch_results = normalizer.normalize_batch(raw_tables, context, plan)
                # 修正 normalized_table_id（保证全局序号唯一）
                for nt in batch_results:
                    nt.normalized_table_id = normalized_table_id(
                        bundle.document_id, nt_seq
                    )
                    nt_seq += 1
                all_results.extend(batch_results)

            except Exception as e:
                logger.error(
                    "[Stage2] Normalizer %s 处理失败: %s",
                    normalizer_cls.__name__, e,
                )
                for raw_table, _ in items:
                    all_results.append(self._make_unhandled(
                        raw_table, bundle.document_id, nt_seq,
                        f"normalizer_exception: {e}"
                    ))
                    nt_seq += 1

        logger.info(
            "[Stage2] %s: %d 张源表 → %d 张归一化表 (NORMALIZED=%d, UNHANDLED=%d, PASSTHROUGH=%d)",
            bundle.document_id,
            len(bundle.flat_tables),
            len(all_results),
            sum(1 for t in all_results if t.normalization_status == NormalizationStatus.NORMALIZED),
            sum(1 for t in all_results if t.normalization_status == NormalizationStatus.UNHANDLED),
            sum(1 for t in all_results if t.normalization_status == NormalizationStatus.PASSTHROUGH),
        )
        return all_results

    @staticmethod
    def _requires_per_table_plan(items: list[tuple]) -> bool:
        if len(items) <= 1:
            return False
        hints = [
            tuple(sorted((assignment.normalization_plan.column_role_hints or {}).items()))
            for _, assignment in items
        ]
        return len(set(hints)) > 1

    @staticmethod
    def _make_unhandled(
        raw_table,
        document_id: str,
        seq: int,
        reason: str,
    ) -> NormalizedTable:
        return NormalizedTable(
            normalized_table_id=normalized_table_id(document_id, seq),
            source_table_id=raw_table.source_table_id,
            semantic_role="unknown",
            normalizer_used="none",
            normalization_status=NormalizationStatus.UNHANDLED,
            lineage=NormalizedTableLineage(
                source_table_ids=[raw_table.source_table_id]
            ),
            normalization_issues=[f"NO_NORMALIZER_REGISTERED: {reason}"],
            requires_review=True,
        )
