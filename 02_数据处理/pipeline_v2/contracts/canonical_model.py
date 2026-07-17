"""
contracts/canonical_model.py
==============================
CanonicalSourceModel — Stage 4 的输出，管道的最终知识产物。

原则
----
1. 只保存标准原文事实，不保存为展示方便而产生的转置副本
2. 每条原文至少有 original_text + normalized_text + source_refs
3. 所有节点必须有稳定的 node_id（由 Stage 4 按固定规则生成，不靠 LLM）
4. assessment_policy 只保存标准文件中有据可查的事实
5. generation_policy 保存系统层面的生成策略（与标准事实分开）
6. sections 平等并列，section_type 决定 GraphConstructor 的遍历策略
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


# ═══════════════════════════════════════════════════════════════════════════════
# 来源引用（支持多来源，一条内容可能由多个 fragment 合并）
# ═══════════════════════════════════════════════════════════════════════════════

class SourceRefType(str, Enum):
    PDF_TEXT        = "pdf_text"
    MINERU_TABLE    = "mineru_table"
    MINERU_CONTENT  = "mineru_content"


@dataclass
class SourceRef:
    source_type: SourceRefType
    page: int = 0
    bbox: list[float] = field(default_factory=list)
    # 表格来源时使用
    source_table_id: str = ""
    row_index: int = -1
    column_id: str = ""
    # 正文来源时使用
    block_id: str = ""
    heading_path: list[str] = field(default_factory=list)
    clause: str = ""              # 如 "a" "5.2.3.2.a"


# ═══════════════════════════════════════════════════════════════════════════════
# 原文内容条目（双轨：original + normalized，多来源）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class RequirementText:
    """一条原文要求的完整记录，不允许 original_text 为空。"""
    requirement_id: str           # 稳定 ID
    original_text: str            # 标准原文（保留 OCR 噪声，供审计）
    normalized_text: str          # 规范化后（去噪、去硬换行）
    source_refs: list[SourceRef] = field(default_factory=list)
    clause_label: str = ""        # 如 "a" "b"
    extraction_confidence: float = 1.0
    normalization_confidence: float = 1.0
    requires_review: bool = False
    issues: list[str] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════════════
# section_type 与 GraphConstructor 的对应关系
# ═══════════════════════════════════════════════════════════════════════════════

class SectionType(str, Enum):
    STAGE_FIRST_HIERARCHY   = "stage_first_hierarchy"
    COORDINATE_RECORDS      = "coordinate_records"
    DOMAIN_FIRST_HIERARCHY  = "domain_first_hierarchy"
    WEIGHTED_INDICATOR_TREE = "weighted_indicator_tree"
    SCENARIO_MATRIX         = "scenario_matrix"
    PROCESS_ITEM_LIST       = "process_item_list"
    MANAGEMENT_REQUIREMENTS = "management_requirements"
    GRADING_RULE_TABLE      = "grading_rule_table"


# ═══════════════════════════════════════════════════════════════════════════════
# STAGE_FIRST_HIERARCHY 节点（T/AIITRE 10004 第5章）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class RequirementClause:
    node_id: str
    clause_label: str
    requirement: RequirementText


@dataclass
class EvaluationSubdomain:
    node_id: str                  # 含等级上下文，防止跨等级合并
    # 格式：stable_id(document_id, stage_code, domain_code, subdomain_norm, source_clause)
    name: str
    normalized_name: str
    source_clause: str            # 如 "5.2.3.2"
    requirements: list[RequirementClause] = field(default_factory=list)
    source_refs: list[SourceRef] = field(default_factory=list)


@dataclass
class EvaluationDomain:
    node_id: str
    name: str
    normalized_name: str
    subdomains: list[EvaluationSubdomain] = field(default_factory=list)


@dataclass
class MaturityStageEntry:
    node_id: str
    stage_name: str               # 如 "规范级"
    stage_code: str               # 如 "normative"
    stage_order: int              # 1~5
    evaluation_domains: list[EvaluationDomain] = field(default_factory=list)


@dataclass
class StageFirstHierarchySection:
    section_id: str
    section_type: SectionType = SectionType.STAGE_FIRST_HIERARCHY
    stages: list[MaturityStageEntry] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════════════
# COORDINATE_RECORDS（T/AIITRE 10004 第6章）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class MaturityCoordinate:
    coordinate_id: str
    # 稳定 ID = stable_id(document_id, stage, tier, breadth, depth)
    # 不允许只用 stage+tier，因为同一档次编号可能跨等级出现

    maturity_stage: str           # 如 "规范级"
    maturity_tier: int            # 档次编号，如 1
    coverage_breadth: str         # 如 "单点"
    coverage_depth: str           # 如 "信息技术应用"

    key_requirements: list[RequirementText] = field(default_factory=list)
    source_refs: list[SourceRef] = field(default_factory=list)


@dataclass
class CoordinateRecordsSection:
    section_id: str
    section_type: SectionType = SectionType.COORDINATE_RECORDS
    coordinates: list[MaturityCoordinate] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════════════
# 通用 Section 包装（其他 section_type 待后续扩展）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class GenericSection:
    """
    暂时未专门定义 schema 的 section 类型的兜底容器。
    Stage 4.5 Validator 会对 GENERIC 类型发出 warning。
    """
    section_id: str
    section_type: SectionType
    raw_data: dict = field(default_factory=dict)


# Section 联合类型
Section = StageFirstHierarchySection | CoordinateRecordsSection | GenericSection


# ═══════════════════════════════════════════════════════════════════════════════
# 评估政策声明（只记录标准文件中有据可查的事实）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class AssessmentPolicy:
    """
    严格只保存标准原文中有明确依据的评估规则。
    禁止系统推断的内容不得出现在此处。
    """
    official_scoring_available: bool
    source_status: str            # "present_in_document" | "absent_in_document" | "partial"
    external_dependency: str = "" # 外部依赖描述（如需配套评估方法文件）
    prohibited_inference: list[str] = field(default_factory=list)
    # 禁止系统自行推断的字段，如 ["domain_weights", "pass_thresholds", "aggregation_formula"]


# ═══════════════════════════════════════════════════════════════════════════════
# 生成策略（系统层面决策，与标准事实严格分开）
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class GenerationPolicy:
    """
    系统对"是否允许生成题库"等的策略声明。
    不是标准文件的规定，不应让用户误以为来自标准。
    """
    instrument_generation_allowed: bool = True
    normative_status: str = "non_normative"   # 生成产物的规范性状态
    generated_by: str = "system"
    disclaimer: str = "以下题目由系统辅助生成，不构成官方评估工具。"


# ═══════════════════════════════════════════════════════════════════════════════
# 抽取质量元数据
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class ExtractionQuality:
    coverage: str                 # "full" | "partial" | "failed"
    source_table_count: int = 0
    normalized_table_count: int = 0
    unhandled_table_count: int = 0
    unhandled_table_ids: list[str] = field(default_factory=list)
    source_requirement_count: int = 0
    model_requirement_count: int = 0
    issues: list[str] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════════════════
# Stage 4 完整输出
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class CanonicalSourceModel:
    document_id: str
    schema_version: str = "1.0"

    # 文档分类（来自 Stage 1，此处只传递）
    document_class: str = ""
    model_structures: list[dict] = field(default_factory=list)

    assessment_policy: AssessmentPolicy = field(
        default_factory=lambda: AssessmentPolicy(
            official_scoring_available=False,
            source_status="absent_in_document",
        )
    )
    generation_policy: GenerationPolicy = field(default_factory=GenerationPolicy)

    # 平等并列的 sections（不分主次）
    sections: list[Section] = field(default_factory=list)

    extraction_quality: ExtractionQuality = field(
        default_factory=lambda: ExtractionQuality(coverage="partial")
    )

    def get_section(self, section_id: str) -> Section | None:
        for s in self.sections:
            if s.section_id == section_id:
                return s
        return None

    def get_sections_by_type(self, section_type: SectionType) -> list[Section]:
        return [s for s in self.sections if s.section_type == section_type]
