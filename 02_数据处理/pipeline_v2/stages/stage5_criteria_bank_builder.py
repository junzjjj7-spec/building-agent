"""
Stage 5: criteria bank builder.

Builds an atomic criteria bank from a CanonicalSourceModel object. This stage is
a derived layer: it does not mutate canonical source text.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import Any, Iterable

from contracts import CanonicalSourceModel, SectionType, SourceRef


_MARKER_RE = re.compile(
    r"(?:^|[;；。:：]\s*)([a-zA-Z])\s*[)）]\s*"
)
_LEADING_MARKER_RE = re.compile(r"^([a-zA-Z])\s*[)）]\s*")
_MULTI_SPACE = re.compile(r"\s+")

_EVIDENCE_RULES = [
    (r"制度|规章|规定|机制|体系|流程|规范|标准|管理.*制度", "制度文件"),
    (r"系统|平台|软件|工具|信息化|数字化.*系统|应用.*系统", "系统截图或功能说明"),
    (r"数据|采集|监测|统计|分析|报表|指标|量化", "数据报表或系统记录"),
    (r"人员|岗位|职责|组织|团队|人才|培训|意识|文化", "岗位职责文件或培训记录"),
    (r"资金|预算|投入|费用", "财务凭证或预算文件"),
    (r"设备|设施|硬件|网络|服务器|存储", "设备清单或资产台账"),
    (r"安全|加密|备份|恢复|权限|审计", "安全策略或审计记录"),
    (r"检查|考核|评估|评审|验收|确认", "检查记录或评估报告"),
]


@dataclass(frozen=True)
class RequirementRecord:
    document_id: str
    section_id: str
    section_type: str
    parent_requirement_id: str
    original_text: str
    normalized_text: str
    path: list[str]
    source_refs: list[dict[str, Any]]
    clause_label: str = ""
    level: int | None = None
    level_label: str = ""
    source_clause: str = ""
    context: dict[str, Any] | None = None


def clean_text(text: str) -> str:
    cleaned = str(text or "").replace("\r", " ").replace("\n", " ")
    cleaned = _MULTI_SPACE.sub(" ", cleaned)
    return cleaned.strip().rstrip("；;。")


def split_clauses(text: str) -> list[tuple[str, str]]:
    cleaned = clean_text(text)
    if not cleaned:
        return []

    markers = [
        (match.group(1).lower(), match.start(), match.end())
        for match in _MARKER_RE.finditer(cleaned)
    ]
    if len(markers) < 2:
        return [("", cleaned)] if len(cleaned) >= 3 else []

    clauses: list[tuple[str, str]] = []
    for idx, (label, _start, end) in enumerate(markers):
        next_start = markers[idx + 1][1] if idx + 1 < len(markers) else len(cleaned)
        clause_text = clean_text(cleaned[end:next_start])
        if clause_text:
            clauses.append((label, clause_text))
    return clauses


def _strip_leading_clause_marker(text: str, clause_label: str) -> str:
    if not clause_label:
        return text
    match = _LEADING_MARKER_RE.match(text)
    if not match or match.group(1).lower() != clause_label.lower():
        return text
    return clean_text(text[match.end():])


def _leading_clause_label(text: str) -> str:
    match = _LEADING_MARKER_RE.match(text)
    return match.group(1).lower() if match else ""


def infer_evidence_type(text: str) -> str:
    for pattern, evidence_type in _EVIDENCE_RULES:
        if re.search(pattern, text):
            return evidence_type
    return "书面说明或现场核查"


def unique_criterion_id(base_id: str, seen_ids: set[str], record: RequirementRecord) -> str:
    if base_id not in seen_ids:
        seen_ids.add(base_id)
        return base_id

    fingerprint = "|".join(
        [
            record.section_id,
            record.section_type,
            " / ".join(record.path),
            str(record.level or ""),
            record.level_label,
            record.original_text,
            jsonable_source_refs(record.source_refs),
        ]
    )
    digest = hashlib.sha1(fingerprint.encode("utf-8")).hexdigest()[:8]
    candidate = f"{base_id}__{digest}"
    counter = 2
    while candidate in seen_ids:
        candidate = f"{base_id}__{digest}_{counter}"
        counter += 1
    seen_ids.add(candidate)
    return candidate


def jsonable_source_refs(source_refs: list[dict[str, Any]]) -> str:
    parts = []
    for ref in source_refs:
        parts.append(
            "|".join(
                str(ref.get(key, ""))
                for key in ("source_table_id", "row_index", "column_id", "block_id", "clause")
            )
        )
    return ";".join(parts)


def _source_ref_to_dict(source_ref: Any) -> dict[str, Any]:
    if isinstance(source_ref, dict):
        return dict(source_ref)
    if isinstance(source_ref, SourceRef):
        return {
            "source_type": source_ref.source_type.value,
            "page": source_ref.page,
            "bbox": source_ref.bbox,
            "source_table_id": source_ref.source_table_id,
            "row_index": source_ref.row_index,
            "column_id": source_ref.column_id,
            "block_id": source_ref.block_id,
            "heading_path": source_ref.heading_path,
            "clause": source_ref.clause,
        }
    return {}


def _source_refs_from_raw(req: dict[str, Any]) -> list[dict[str, Any]]:
    refs = req.get("source_refs")
    if isinstance(refs, list):
        return [_source_ref_to_dict(ref) for ref in refs if ref]
    ref = req.get("source_ref")
    return [_source_ref_to_dict(ref)] if ref else []


def _requirement_text_from_clause(requirement_clause: Any) -> tuple[str, str, list[dict[str, Any]], str]:
    requirement = requirement_clause.requirement
    return (
        requirement.original_text,
        requirement.normalized_text,
        [_source_ref_to_dict(ref) for ref in requirement.source_refs],
        requirement.clause_label or requirement_clause.clause_label,
    )


def iter_requirements(model: CanonicalSourceModel) -> Iterable[RequirementRecord]:
    for section in model.sections:
        section_type = section.section_type.value

        if section_type in (
            SectionType.DOMAIN_FIRST_HIERARCHY.value,
            SectionType.PROCESS_ITEM_LIST.value,
        ) and hasattr(section, "raw_data"):
            for domain in section.raw_data.get("domains", []):
                domain_name = str(domain.get("name", ""))
                for subdomain in domain.get("subdomains", []):
                    subdomain_name = str(subdomain.get("name", ""))
                    for req in subdomain.get("requirements", []):
                        yield RequirementRecord(
                            document_id=model.document_id,
                            section_id=section.section_id,
                            section_type=section_type,
                            parent_requirement_id=str(req.get("requirement_id", "")),
                            original_text=str(req.get("original_text", "")),
                            normalized_text=str(req.get("normalized_text", "")),
                            path=[domain_name, subdomain_name],
                            level=req.get("level"),
                            level_label=str(req.get("level_label", "")),
                            source_refs=_source_refs_from_raw(req),
                            clause_label=str(req.get("clause_label", "")),
                            context={"domain": domain_name, "subdomain": subdomain_name},
                        )

        elif section_type == SectionType.STAGE_FIRST_HIERARCHY.value and hasattr(section, "stages"):
            for stage in section.stages:
                for domain in stage.evaluation_domains:
                    for subdomain in domain.subdomains:
                        for req_clause in subdomain.requirements:
                            original, normalized, source_refs, clause_label = _requirement_text_from_clause(req_clause)
                            yield RequirementRecord(
                                document_id=model.document_id,
                                section_id=section.section_id,
                                section_type=section_type,
                                parent_requirement_id=req_clause.requirement.requirement_id,
                                original_text=original,
                                normalized_text=normalized,
                                path=[stage.stage_name, domain.name, subdomain.name],
                                level=stage.stage_order,
                                level_label=stage.stage_name,
                                source_refs=source_refs,
                                clause_label=clause_label,
                                source_clause=str(subdomain.source_clause or ""),
                                context={
                                    "stage_code": stage.stage_code,
                                    "source_clause": subdomain.source_clause,
                                },
                            )

        elif section_type == SectionType.COORDINATE_RECORDS.value and hasattr(section, "coordinates"):
            for coordinate in section.coordinates:
                path = [
                    coordinate.maturity_stage,
                    f"{coordinate.maturity_tier}档",
                    coordinate.coverage_breadth,
                    coordinate.coverage_depth,
                ]
                for req in coordinate.key_requirements:
                    yield RequirementRecord(
                        document_id=model.document_id,
                        section_id=section.section_id,
                        section_type=section_type,
                        parent_requirement_id=req.requirement_id,
                        original_text=req.original_text,
                        normalized_text=req.normalized_text,
                        path=path,
                        level=coordinate.maturity_tier,
                        level_label=coordinate.maturity_stage,
                        source_refs=[_source_ref_to_dict(ref) for ref in req.source_refs],
                        clause_label=req.clause_label,
                        context={"coordinate_id": coordinate.coordinate_id},
                    )

        elif section_type == SectionType.SCENARIO_MATRIX.value and hasattr(section, "raw_data"):
            for scenario in section.raw_data.get("scenarios", []):
                group_name = str(scenario.get("group_name", ""))
                scenario_name = str(scenario.get("scenario_name", ""))
                for req in scenario.get("level_requirements", []):
                    yield RequirementRecord(
                        document_id=model.document_id,
                        section_id=section.section_id,
                        section_type=section_type,
                        parent_requirement_id=str(req.get("requirement_id", "")),
                        original_text=str(req.get("original_text", "")),
                        normalized_text=str(req.get("normalized_text", "")),
                        path=[group_name, scenario_name],
                        level=req.get("level"),
                        level_label=str(req.get("level_label", "")),
                        source_refs=_source_refs_from_raw(req),
                        clause_label=str(req.get("clause_label", "")),
                        context={
                            "scenario_id": scenario.get("scenario_id", ""),
                            "is_required": scenario.get("is_required"),
                        },
                    )


class CriteriaBankBuilder:
    skipped_section_types = [SectionType.WEIGHTED_INDICATOR_TREE.value]

    def build(self, model: CanonicalSourceModel) -> dict[str, Any]:
        records = list(iter_requirements(model))
        criteria: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        for record in records:
            clauses = split_clauses(record.original_text)
            for idx, (clause_label, clause_text) in enumerate(clauses):
                effective_label = (
                    clause_label
                    or record.clause_label
                    or _leading_clause_label(clause_text)
                )
                effective_text = (
                    clause_text
                    if clause_label
                    else _strip_leading_clause_marker(clause_text, effective_label)
                )
                suffix = effective_label or str(idx)
                criterion_id = unique_criterion_id(
                    f"{record.parent_requirement_id}_{suffix}",
                    seen_ids,
                    record,
                )
                criterion = {
                    "criterion_id": criterion_id,
                    "parent_requirement_id": record.parent_requirement_id,
                    "document_id": record.document_id,
                    "section_id": record.section_id,
                    "section_type": record.section_type,
                    "path": record.path,
                    "level": record.level,
                    "level_label": record.level_label,
                    "clause_label": effective_label,
                    "source_clause": record.source_clause,
                    "original_text": record.original_text,
                    "atomic_text": effective_text,
                    "normalized_text": "",
                    "evidence_type": infer_evidence_type(effective_text),
                    "source_refs": record.source_refs,
                    "split_strategy": "rule_clause_marker" if clause_label else "whole_requirement",
                }
                # is_required 只在 context 里明确带了这个概念（如
                # scenario_matrix 的星号约束标记）时才写进去；没有这个
                # 概念的 section 类型（如 domain_first_hierarchy）不写这个
                # 键，跟"有约束标记但值是 False"区分开，不能静默当 False。
                if record.context is not None and record.context.get("is_required") is not None:
                    criterion["is_required"] = record.context["is_required"]
                criteria.append(criterion)

        return {
            "meta": {
                "document_id": model.document_id,
                "schema_version": "1.0",
                "source_requirement_count": len(records),
                "criterion_count": len(criteria),
                "skipped_section_types": self.skipped_section_types,
            },
            "criteria": criteria,
        }
