"""
contracts/validation.py
========================
ValidationReport — Stage 4.5（CanonicalModelValidator）的输出。

验证通过（passed）或有受控警告（warning）才能进入 Stage 5。
failed 时管道终止。

校验项
------
1. Schema 版本一致性
2. node_id 全局唯一
3. coordinate_id 联合键不重复（stage+tier+breadth+depth）
4. 所有父节点存在
5. source_refs 非空（original_text 非空）
6. 坐标表身份列为联合键（不允许单字段 ID）
7. 跨等级同名节点是否被错误合并（node_id 必须含等级上下文）
8. 同级官方权重合计（若存在权重字段）
9. unhandled 表格数量
10. 正文覆盖率（has_clause_body=True 时，至少有一个 stage_first_hierarchy section）
11. official_text 与 generated_text 未混用
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ValidationStatus(str, Enum):
    PASSED  = "passed"    # 无错误，可进入 Stage 5
    WARNING = "warning"   # 有警告但允许继续（需记录）
    FAILED  = "failed"    # 有错误，管道终止


class IssueSeverity(str, Enum):
    ERROR   = "error"     # 导致 FAILED
    WARNING = "warning"   # 导致 WARNING
    INFO    = "info"      # 仅记录


@dataclass
class ValidationIssue:
    severity: IssueSeverity
    code: str             # 如 "DUPLICATE_NODE_ID" "MISSING_SOURCE_REF"
    message: str
    location: str = ""    # 如 "sections[0].stages[1].domains[0].node_id"
    affected_ids: list[str] = field(default_factory=list)


@dataclass
class ValidationMetrics:
    source_table_count: int = 0
    normalized_table_count: int = 0
    unhandled_table_count: int = 0
    annotated_table_count: int = 0
    section_count: int = 0
    total_node_count: int = 0
    total_requirement_count: int = 0
    missing_original_text_count: int = 0
    duplicate_node_id_count: int = 0
    cross_stage_merge_suspected: int = 0
    # 疑似跨等级合并的节点数（同名且无等级上下文约束）


@dataclass
class ValidationReport:
    document_id: str
    schema_version: str = "1.0"
    status: ValidationStatus = ValidationStatus.FAILED
    issues: list[ValidationIssue] = field(default_factory=list)
    metrics: ValidationMetrics = field(default_factory=ValidationMetrics)

    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == IssueSeverity.ERROR]

    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == IssueSeverity.WARNING]

    def has_errors(self) -> bool:
        return any(i.severity == IssueSeverity.ERROR for i in self.issues)
