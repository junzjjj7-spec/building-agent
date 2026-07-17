"""
contracts/normalization.py
===========================
Stage 2（TableNormalizerDispatcher）的接口契约。

每张表有且仅有一个 Normalizer 处理（严格互斥）。
一个源表可以输出零个、一个或多个 NormalizedTable（含 lineage）。

Stage 2 边界规则
----------------
- 可以消费 NormalizationPlan.column_role_hints 来选择物理处理动作
- 不得自行推断新的业务语义
- 不得修改 semantic_role（那是 Stage 1 确定的）
- 不得输出最终的 column_semantic_roles（那是 Stage 3 的职责）
- 不得使用隐藏的全局状态；跨 fragment 共享状态必须通过 NormalizationContext 显式传递
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


# ── 归一化状态枚举 ────────────────────────────────────────────────────────────

class NormalizationStatus(str, Enum):
    NORMALIZED  = "normalized"    # 正常处理完成
    PASSTHROUGH = "passthrough"   # 显式声明的合法直通（如 reference_lookup_table）
    SKIPPED     = "skipped"       # semantic_role = skip，有意跳过
    UNHANDLED   = "unhandled"     # 没有注册对应 Normalizer，需要人工审查
    FAILED      = "failed"        # 处理过程抛出异常


# ── 归一化后的列描述 ──────────────────────────────────────────────────────────

@dataclass
class NormalizedColumn:
    column_id: str                # 稳定列 ID，如 "C0" "C1"
    original_indices: list[int]   # 来源列索引（合并列时可能有多个）
    original_header: str          # 原始表头（含换行等噪声）
    normalized_header: str        # 规范化后的表头
    role_hint: str = ""           # 来自 NormalizationPlan.column_role_hints
    # "dimension_candidate" | "content_candidate" | "key_candidate" | ""


# ── 归一化后的单元格 ──────────────────────────────────────────────────────────

@dataclass
class NormalizedCell:
    column_id: str
    raw_value: str                # 物理清洗后的原始值（已去除噪声但未解释）
    split_items: list[str] = field(default_factory=list)
    # 当 role_hint == "content_candidate" 且含编号条款时，拆分后的原子条款列表
    # 如 ["实现单点数据的信息技术辅助收集、录入和处理", "初步应用信息技术手段…"]
    is_forward_filled: bool = False
    # True 表示该值由合并单元格前向填充得到（不是原始值）


# ── 归一化后的行 ──────────────────────────────────────────────────────────────

@dataclass
class NormalizedRow:
    row_id: str                   # 如 "R0" "R1"（在本表内唯一）
    cells: dict[str, NormalizedCell]   # column_id → NormalizedCell
    source_page: int = 0
    source_row_index: int = -1    # 在原始 grid_data 中的行索引


# ── 来源溯源 ─────────────────────────────────────────────────────────────────

@dataclass
class NormalizedTableLineage:
    source_table_ids: list[str]   # 可能来自多个源表（续表拼接）
    split_reason: str = ""        # 如 "embedded_subtables"（若一个源表拆出多个）
    merge_reason: str = ""        # 如 "cross_page_continuation"（若多表合并）


# ── 归一化后的表 ─────────────────────────────────────────────────────────────

@dataclass
class NormalizedTable:
    normalized_table_id: str      # 如 "{document_id}_NT{序号}"
    source_table_id: str          # 主来源表 ID
    semantic_role: str            # 来自 Stage 1，此处只传递不修改
    normalizer_used: str          # 实际使用的 Normalizer 类名
    normalization_status: NormalizationStatus

    columns: list[NormalizedColumn] = field(default_factory=list)
    rows: list[NormalizedRow] = field(default_factory=list)
    lineage: NormalizedTableLineage = field(
        default_factory=lambda: NormalizedTableLineage(source_table_ids=[])
    )
    normalization_issues: list[str] = field(default_factory=list)
    requires_review: bool = False

    def get_column(self, column_id: str) -> NormalizedColumn | None:
        for c in self.columns:
            if c.column_id == column_id:
                return c
        return None


# ── 跨 fragment 共享的归一化上下文 ───────────────────────────────────────────

@dataclass
class NormalizationContext:
    """
    允许同一 axis_group_id 内的多张表共享受控状态。
    禁止使用类变量或全局变量存储跨表状态。
    """
    document_id: str
    semantic_role: str
    axis_group_id: str | None         # None 表示每张表独立处理
    expected_axis_labels: list[str]   # 期望的等级/维度标签序列
    sibling_table_ids: list[str] = field(default_factory=list)
    # 同组的所有表 ID，供 LevelMatrixNormalizer 联合学习 canonical


# ── Normalizer 抽象接口 ───────────────────────────────────────────────────────

from abc import ABC, abstractmethod

class TableNormalizer(ABC):
    """所有 Normalizer 必须实现此接口。"""

    @abstractmethod
    def normalize_batch(
        self,
        tables: list[Any],         # list[RawTable]，避免循环导入用 Any
        context: NormalizationContext,
        normalization_plan: "NormalizationPlan",  # noqa: F821
    ) -> list[NormalizedTable]:
        """
        处理同一 axis_group_id 内的一批表。
        单表 Normalizer 返回 len(tables) 个结果；
        坐标表等每张表独立，也按批接口实现（批大小=1）。
        """
        ...

    @property
    @abstractmethod
    def supported_semantic_role(self) -> str:
        """返回本 Normalizer 负责的 semantic_role。"""
        ...
