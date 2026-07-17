"""
contracts/repair.py
=====================
Stage -0.5（结构损伤预修复）的输出契约。

设计原则（与项目计划书 5.1 一致）
--------------------------------
1. 不覆盖原始 grid_data：RawDocumentBundle 中替换的是修复后的副本，
   原始单元格内容通过 RepairAction.before 完整保留，可追溯。
2. 每条修复记录 rule_id / confidence / reason，不做无依据的静默修改。
3. 低置信度（< apply_threshold）不自动应用，进入 unresolved 列表，
   仅记录异常，不改变数据，交给人工复核。
4. 一份文档可以有 0..N 条修复，repairs 为空不代表没跑，是“跑过没发现问题”。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class RepairAction:
    """已自动应用的一条结构修复。"""

    rule_id: str                  # 如 "CROSS_PAGE_MERGE_SPLIT"
    source_table_id: str
    row_index: int                # 原始 grid_data 中的行号（0-based，含表头行）
    confidence: float
    reason: str
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)


@dataclass
class UnresolvedAnomaly:
    """检测到疑似损伤，但置信度不足，未自动修复，需人工复核。"""

    rule_id: str
    source_table_id: str
    row_index: int
    confidence: float
    reason: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class StructuralRepairReport:
    document_id: str
    repairs: list[RepairAction] = field(default_factory=list)
    unresolved: list[UnresolvedAnomaly] = field(default_factory=list)

    @property
    def repair_count(self) -> int:
        return len(self.repairs)

    @property
    def unresolved_count(self) -> int:
        return len(self.unresolved)
