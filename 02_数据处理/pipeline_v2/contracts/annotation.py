"""
contracts/annotation.py
========================
Stage 3（AnnotationEngine）的接口契约。

Stage 3 在 Stage 2 规范化结果的基础上，由 LLM 确认：
  - column_semantic_mapping（列的最终语义类型）
  - structure_plan（结构计划，替代旧的单一 hierarchy_plan）
  - identity_hint（节点 ID 建议，Stage 4 验证后生效）

Stage 3 边界规则
----------------
- 不修改 normalized_rows
- 不输出 document_class（已由 Stage 1 确定）
- 不做评分推断
- structure_plan 中 plan_type 决定 Stage 4 如何实体化节点
- identity_hint 只是建议，Stage 4 按 plan_type 的固定规则生成最终 node_id

正文块也经过 Stage 3 标注（ContentBlockAnnotation），
保证每条正文要求携带成熟度等级上下文。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


# ═══════════════════════════════════════════════════════════════════════════════
# structure_plan 枚举（替代旧的单一 hierarchy_plan）
# ═══════════════════════════════════════════════════════════════════════════════

class PlanType(str, Enum):
    COORDINATE_RECORD_PLAN  = "coordinate_record_plan"
    # 坐标表：多列联合身份，不建父子树
    # identity_columns: 所有维度列
    # content_columns: 内容列

    AXIS_MATRIX_PLAN        = "axis_matrix_plan"
    # 等级横表：行键列 + 有序等级列
    # row_key_column: 行键列 ID
    # ordered_axis.columns: 等级列 ID 列表

    HIERARCHY_PLAN          = "hierarchy_plan"
    # 层级树：多列构成父子链
    # hierarchy_columns: 按父→子顺序的列 ID 列表
    # content_columns: 叶子内容列

    QUESTION_PLAN           = "question_plan"
    # 题目选项表
    # question_column: 题干列 ID
    # option_columns: 选项列 ID 列表

    PASSTHROUGH_PLAN        = "passthrough_plan"
    # 合法直通，不做结构解析


# ═══════════════════════════════════════════════════════════════════════════════
# structure_plan 各子类型
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class CoordinateRecordPlan:
    plan_type: str = PlanType.COORDINATE_RECORD_PLAN
    identity_columns: list[str] = field(default_factory=list)  # 如 ["C0","C1","C2","C3"]
    content_columns: list[str] = field(default_factory=list)   # 如 ["C4"]


@dataclass
class OrderedAxis:
    axis_id: str
    columns: list[str] = field(default_factory=list)


@dataclass
class AxisMatrixPlan:
    plan_type: str = PlanType.AXIS_MATRIX_PLAN
    row_key_column: str = ""
    ordered_axis: OrderedAxis = field(default_factory=lambda: OrderedAxis(axis_id=""))


@dataclass
class HierarchyPlan:
    plan_type: str = PlanType.HIERARCHY_PLAN
    hierarchy_columns: list[str] = field(default_factory=list)
    content_columns: list[str] = field(default_factory=list)


@dataclass
class QuestionPlan:
    plan_type: str = PlanType.QUESTION_PLAN
    question_column: str = ""
    option_columns: list[str] = field(default_factory=list)
    score_column: str = ""


@dataclass
class PassthroughPlan:
    plan_type: str = PlanType.PASSTHROUGH_PLAN
    reason: str = ""


# StructurePlan 是上面几种的联合类型（用 dict 承载，plan_type 字段决定解释方式）
StructurePlan = CoordinateRecordPlan | AxisMatrixPlan | HierarchyPlan | QuestionPlan | PassthroughPlan


# ═══════════════════════════════════════════════════════════════════════════════
# 节点 ID 提示（Stage 3 输出，Stage 4 验证后采用）
# ═══════════════════════════════════════════════════════════════════════════════

class NodeIdPolicy(str, Enum):
    COMPOSITE_KEY   = "composite_key"   # 多列联合构成身份（坐标表）
    SINGLE_KEY      = "single_key"      # 单列构成身份（简单层级树）
    CONTEXT_SCOPED  = "context_scoped"  # 必须含父节点上下文（跨等级同名子域）


@dataclass
class IdentityHint:
    recommended_policy: NodeIdPolicy
    candidate_columns: list[str] = field(default_factory=list)
    context_scope_columns: list[str] = field(default_factory=list)
    # 当 policy == context_scoped 时，这些列构成上下文约束（如成熟度等级列）
    confidence: float = 1.0


# ═══════════════════════════════════════════════════════════════════════════════
# 表格标注结果（Stage 3 对每张 NormalizedTable 的输出）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class AnnotatedTable:
    normalized_table_id: str
    source_table_id: str
    semantic_role: str            # 来自 Stage 1，Stage 3 只确认不修改

    # 列语义映射：column_id → semantic_type（如 "MaturityStage", "KeyRequirement"）
    column_semantic_mapping: dict[str, str] = field(default_factory=dict)

    structure_plan: StructurePlan = field(
        default_factory=PassthroughPlan
    )
    identity_hint: IdentityHint = field(
        default_factory=lambda: IdentityHint(
            recommended_policy=NodeIdPolicy.SINGLE_KEY
        )
    )

    # 关系槽映射（供 GraphConstructor 使用）
    relation_slot_mapping: dict[str, str] = field(default_factory=dict)

    annotation_confidence: float = 1.0
    annotation_issues: list[str] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════════════
# 正文块标注结果（Stage 3 对每个 NormalizedContentBlock 的输出）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class AnnotatedContentBlock:
    """
    每条正文要求必须携带完整的成熟度等级上下文，
    不能只按标题名称去重（跨等级同名子域会被错误合并）。
    """
    block_id: str
    block_type: str               # "requirement_clause" | "process_description" |
                                  # "process_goal" | "section_heading" | "other"

    # 原始正文内容
    text: str = ""
    page: int = 0
    heading_number: str = ""      # 如 "6.1.4"

    # 完整标题路径（如 ["5 成熟度等级", "5.2 规范级要求", "5.2.3 新型能力"]）
    heading_path: list[str] = field(default_factory=list)

    # 成熟度等级上下文（从标题路径中解析）
    maturity_stage: str = ""      # 如 "规范级"
    maturity_stage_code: str = "" # 如 "normative"

    # 评价域上下文
    evaluation_domain: str = ""   # 如 "新型能力"
    evaluation_subdomain: str = "" # 如 "与价值创造的载体有关的能力"

    clause_label: str = ""        # 如 "a" "b" "1" "2"

    # 节点身份（含等级上下文，防止跨等级合并）
    # 格式：{document_id}|{stage_code}|{domain_code}|{subdomain_norm}|{clause}
    node_id: str = ""

    semantic_type: str = ""       # 如 "MaturityRequirement" "ProcessActivity"

    annotation_confidence: float = 1.0
    annotation_issues: list[str] = field(default_factory=list)