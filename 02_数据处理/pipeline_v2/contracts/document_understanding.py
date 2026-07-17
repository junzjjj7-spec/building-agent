"""
contracts/document_understanding.py
=====================================
DocumentUnderstanding — Stage 1（LLMDocumentUnderstanding）的输出。

Stage 1 在 Stage 0 的结构画像基础上，结合裁剪后的表格证据包
（表头 + caption + 章节路径 + 代表行），由 LLM 输出：
  - document_class / model_structures / scoring
  - 每张表的 semantic_role 和 normalization_plan
  - 正文的 section_build_plan
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


# ═══════════════════════════════════════════════════════════════════════════════
# 枚举定义（v1.0 冻结）
# ═══════════════════════════════════════════════════════════════════════════════

class DocumentClass(str, Enum):
    """文档大类。描述文档的业务用途，不描述内部结构模式。"""
    MATURITY_MODEL_STANDARD       = "maturity_model_standard"
    ASSESSMENT_INDICATOR          = "assessment_indicator"
    MANAGEMENT_SYSTEM_STANDARD    = "management_system_standard"
    IMPLEMENTATION_GUIDELINE      = "implementation_guideline"
    GENERIC_MATURITY              = "generic_maturity"           # 兜底


class ModelStructureType(str, Enum):
    """模型结构模式。描述内部组织方式，一个文档可有多个。"""
    STAGE_FIRST_HIERARCHY       = "stage_first_hierarchy"
    # 等级优先树：等级 → 评价域 → 子域 → 条款（T/AIITRE 10004 第5章）

    COORDINATE_RECORDS          = "coordinate_records"
    # 坐标记录集：多维度交叉定位（T/AIITRE 10004 第6章）

    DOMAIN_FIRST_HIERARCHY      = "domain_first_hierarchy"
    # 能力域优先树：能力域 → 子域 → 等级要求（GB/T 43439）

    WEIGHTED_INDICATOR_TREE     = "weighted_indicator_tree"
    # 带权重的指标树（中小企业指标 加权部分）

    SCENARIO_MATRIX             = "scenario_matrix"
    # 场景矩阵：场景组 → 场景 → 等级要求（中小企业指标 经营部分）

    PROCESS_ITEM_LIST           = "process_item_list"
    # 过程型能力项列表（DCMM GB/T 36073）

    MANAGEMENT_REQUIREMENTS     = "management_requirements"
    # 管理体系要求正文（GB/T 45988 主体）

    MULTI_SECTION_MULTI_MODEL   = "multi_section_multi_model"
    # 多附录多模型（GB/T 45988 附录）

    GRADING_RULE_TABLE          = "grading_rule_table"
    # 评分等级阈值表（如"一级(初始级) ≥20分...不少于6个应用场景"）

    UNKNOWN                     = "unknown"


class ScoringAvailability(str, Enum):
    PRESENT    = "present"      # 文档内有完整评分公式
    PARTIAL    = "partial"      # 文档内有部分评分说明
    ABSENT     = "absent"       # 文档内无评分规则
    EXTERNAL   = "external"     # 评分由配套文件提供


class SemanticRole(str, Enum):
    """每张表的语义角色（Stage 1 输出，Stage 3 确认）。"""
    MATURITY_COORDINATE_TABLE   = "maturity_coordinate_table"
    LEVEL_REQUIREMENT_MATRIX    = "level_requirement_matrix"
    WEIGHTED_INDICATOR_TABLE    = "weighted_indicator_table"
    QUESTION_OPTION_TABLE       = "question_option_table"
    SCORING_RULE_TABLE          = "scoring_rule_table"
    PROCESS_DESCRIPTION_TABLE   = "process_description_table"
    REFERENCE_LOOKUP_TABLE      = "reference_lookup_table"
    SKIP                        = "skip"
    UNKNOWN                     = "unknown"


# ═══════════════════════════════════════════════════════════════════════════════
# 评分声明
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class ScoringDeclaration:
    availability: ScoringAvailability
    method: str = ""              # 如 "weighted_plus_scenario_threshold"；absent时为空
    dependency: str = ""          # 外部依赖文件描述
    prohibited_inference: list[str] = field(default_factory=list)
    # 禁止系统自行推断的字段，如 ["domain_weights", "pass_thresholds"]


# ═══════════════════════════════════════════════════════════════════════════════
# 模型结构描述（平等并列，不分主次）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class ModelStructureEntry:
    type: ModelStructureType
    source_selectors: list[str] = field(default_factory=list)
    # 来源章节，如 ["chapter:5"] ["chapter:6"] ["appendix:A"]
    description: str = ""


# ═══════════════════════════════════════════════════════════════════════════════
# 归一化计划（Stage 1 为每张表输出，Stage 2 直接使用）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class NormalizationPlan:
    normalizer: str               # "CoordinateTableNormalizer" | "LevelMatrixNormalizer" | ...
    axis_group_id: str | None     # 同组 fragment 共享 canonical，None 表示独立处理
    expected_axis_type: str = ""  # 如 "MaturityLevel"
    expected_axis_labels: list[str] = field(default_factory=list)
    allow_cross_fragment_learning: bool = False
    column_role_hints: dict[str, str] = field(default_factory=dict)
    # key: 列标识（如 "C0"），value: 角色提示（如 "dimension_candidate" | "content_candidate"）
    # Stage 2 可据此选择处理动作，但不得将其作为最终 semantic_role


# ═══════════════════════════════════════════════════════════════════════════════
# 表格语义分配（Stage 1 对每张表的判断）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class TableSemanticAssignment:
    source_table_id: str
    semantic_role: SemanticRole
    normalization_plan: NormalizationPlan
    confidence: float = 1.0
    requires_review: bool = False
    review_reason: str = ""


# ═══════════════════════════════════════════════════════════════════════════════
# 章节构建计划（Stage 4 用，处理多模型文档）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class SectionBuildPlan:
    section_id: str               # 如 "stage_requirements" "maturity_coordinates"
    section_type: ModelStructureType
    builder: str                  # Builder 类名，如 "StageFirstHierarchyBuilder"
    source_selectors: list[str] = field(default_factory=list)
    # 告诉 Builder 去哪里找素材，如 ["chapter:5"] ["table:TABLE_001"]


# ═══════════════════════════════════════════════════════════════════════════════
# Stage 1 完整输出
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class DocumentUnderstanding:
    document_id: str
    schema_version: str = "1.0"

    document_class: DocumentClass = DocumentClass.GENERIC_MATURITY
    model_structures: list[ModelStructureEntry] = field(default_factory=list)
    scoring: ScoringDeclaration = field(
        default_factory=lambda: ScoringDeclaration(
            availability=ScoringAvailability.ABSENT
        )
    )

    # 正文是否需要章节抽取
    has_clause_body: bool = False
    clause_body_chapters: list[str] = field(default_factory=list)
    # 如 ["5"] 表示第5章正文需要抽取

    # 每张表的语义分配
    table_assignments: list[TableSemanticAssignment] = field(default_factory=list)

    # 章节构建计划（Stage 4 使用）
    section_build_plans: list[SectionBuildPlan] = field(default_factory=list)

    # 成熟度/等级体系命名（由 fixture 或 LLM 提供）
    # 例：["一级","二级","三级","四级","五级"] 或 ["规范级","场景级","领域级","平台级","生态级"]
    level_labels: list[str] = field(default_factory=list)
    # 等级顺序映射（用于排序），自动从 level_labels 推导
    level_order: dict[str, int] = field(default_factory=dict)

    # LLM 输出的原始推理摘要（调试用）
    llm_reasoning_summary: str = ""

    def get_assignment(self, source_table_id: str) -> TableSemanticAssignment | None:
        for a in self.table_assignments:
            if a.source_table_id == source_table_id:
                return a
        return None

    def get_section_plan(self, section_id: str) -> SectionBuildPlan | None:
        for p in self.section_build_plans:
            if p.section_id == section_id:
                return p
        return None
