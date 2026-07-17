"""
utils/canonical_model_io.py
==============================
canonical_source_model.yaml 的反序列化——把 pipeline.py::_model_to_dict()
产出的 dict（或从磁盘读回的同结构 dict）还原成 CanonicalSourceModel 对象。

这是 rebuild_from_canonical() 的前置能力：canonical_source_model.yaml
此前只能写、不能读回，意味着"从一份（可能经用户编辑的）canonical model
出发重跑 Stage 5-9"完全没有入口。

跟 _model_to_dict() 严格对称——那边怎么摊平，这里就怎么摊平回去，
字段名/结构一一对应，不新增/不猜测字段含义。
"""

from __future__ import annotations

from typing import Any

from contracts import (
    AssessmentPolicy,
    CanonicalSourceModel,
    CoordinateRecordsSection,
    EvaluationDomain,
    EvaluationSubdomain,
    ExtractionQuality,
    GenerationPolicy,
    GenericSection,
    MaturityCoordinate,
    MaturityStageEntry,
    RequirementClause,
    RequirementText,
    SectionType,
    SourceRef,
    SourceRefType,
    StageFirstHierarchySection,
)


def _safe_int(value: Any, field_name: str, default: int = 0) -> int:
    """反序列化 canonical model 时的整数转换。

    前端 JSON/YAML 编辑器可能把整数写成 1.0，这种整数型 float 可以安全
    接受；但 1.5 这类非整数 float 不能静默 int(1.5) -> 1，否则
    rebuild_from_canonical() 会悄悄吞掉用户编辑引入的数据退化。
    """
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer, got boolean {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        raise ValueError(f"{field_name} must be an integer, got {value!r}")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        try:
            numeric = float(text) if any(ch in text for ch in ".eE") else int(text)
        except ValueError as exc:
            raise ValueError(f"{field_name} must be an integer, got {value!r}") from exc
        return _safe_int(numeric, field_name, default=default)
    raise ValueError(f"{field_name} must be an integer, got {value!r}")


def _source_ref_from_dict(d: dict[str, Any]) -> SourceRef:
    return SourceRef(
        source_type=SourceRefType(d.get("source_type", SourceRefType.PDF_TEXT.value)),
        page=_safe_int(d.get("page"), "source_ref.page"),
        bbox=list(d.get("bbox") or []),
        source_table_id=str(d.get("source_table_id", "") or ""),
        row_index=_safe_int(d.get("row_index"), "source_ref.row_index", default=-1),
        column_id=str(d.get("column_id", "") or ""),
        block_id=str(d.get("block_id", "") or ""),
        heading_path=list(d.get("heading_path") or []),
        clause=str(d.get("clause", "") or ""),
    )


def _stage_first_section_from_dict(s: dict[str, Any], section_type: SectionType) -> StageFirstHierarchySection:
    stages = []
    for stage_d in s.get("stages", []):
        domains = []
        for domain_d in stage_d.get("evaluation_domains", []):
            subdomains = []
            for sub_d in domain_d.get("subdomains", []):
                requirements = []
                for req_d in sub_d.get("requirements", []):
                    requirements.append(RequirementClause(
                        node_id=str(req_d.get("node_id", "")),
                        clause_label=str(req_d.get("clause_label", "")),
                        requirement=RequirementText(
                            requirement_id=str(req_d.get("node_id", "")),
                            original_text=str(req_d.get("original_text", "")),
                            normalized_text=str(req_d.get("normalized_text", "")),
                            source_refs=[
                                _source_ref_from_dict(sr)
                                for sr in req_d.get("source_refs", []) or []
                            ],
                        ),
                    ))
                subdomains.append(EvaluationSubdomain(
                    node_id=str(sub_d.get("node_id", "")),
                    name=str(sub_d.get("name", "")),
                    normalized_name=str(sub_d.get("name", "")),
                    source_clause=str(sub_d.get("source_clause", "")),
                    requirements=requirements,
                ))
            domains.append(EvaluationDomain(
                node_id=str(domain_d.get("node_id", "")),
                name=str(domain_d.get("name", "")),
                normalized_name=str(domain_d.get("name", "")),
                subdomains=subdomains,
            ))
        stages.append(MaturityStageEntry(
            node_id=str(stage_d.get("node_id", "")),
            stage_name=str(stage_d.get("stage_name", "")),
            stage_code=str(stage_d.get("stage_code", "")),
            stage_order=_safe_int(stage_d.get("stage_order"), "stage_order"),
            evaluation_domains=domains,
        ))
    return StageFirstHierarchySection(
        section_id=str(s.get("section_id", "")),
        section_type=section_type,
        stages=stages,
    )


def _coordinate_records_section_from_dict(s: dict[str, Any], section_type: SectionType) -> CoordinateRecordsSection:
    coordinates = []
    for c in s.get("coordinates", []):
        key_requirements = [
            RequirementText(
                requirement_id=str(r.get("requirement_id", "")),
                original_text=str(r.get("original_text", "")),
                normalized_text=str(r.get("original_text", "")),
                clause_label=str(r.get("clause_label", "")),
                source_refs=[
                    _source_ref_from_dict(sr) for sr in r.get("source_refs", []) or []
                ],
            )
            for r in c.get("key_requirements", [])
        ]
        coordinates.append(MaturityCoordinate(
            coordinate_id=str(c.get("coordinate_id", "")),
            maturity_stage=str(c.get("maturity_stage", "")),
            maturity_tier=_safe_int(c.get("maturity_tier"), "maturity_tier"),
            coverage_breadth=str(c.get("coverage_breadth", "")),
            coverage_depth=str(c.get("coverage_depth", "")),
            key_requirements=key_requirements,
            source_refs=[
                _source_ref_from_dict(sr) for sr in c.get("source_refs", []) or []
            ],
        ))
    return CoordinateRecordsSection(
        section_id=str(s.get("section_id", "")),
        section_type=section_type,
        coordinates=coordinates,
    )


def _section_from_dict(
    s: dict[str, Any],
) -> StageFirstHierarchySection | CoordinateRecordsSection | GenericSection:
    section_type = SectionType(s["section_type"])
    if "stages" in s:
        return _stage_first_section_from_dict(s, section_type)
    if "coordinates" in s:
        return _coordinate_records_section_from_dict(s, section_type)
    # 其余所有 section_type（domain_first_hierarchy/process_item_list/
    # weighted_indicator_tree/scenario_matrix/management_requirements）
    # 都用 GenericSection 摊平成 "data" 键，原样存回 raw_data，不需要
    # 逐字段重建——这些类型本来就没有专门的 dataclass 子结构。
    return GenericSection(
        section_id=str(s.get("section_id", "")),
        section_type=section_type,
        raw_data=dict(s.get("data") or {}),
    )


def canonical_model_from_dict(data: dict[str, Any]) -> CanonicalSourceModel:
    """把 _model_to_dict() 产出的 dict 还原成 CanonicalSourceModel 对象。"""
    meta = data.get("meta") or {}
    ap = data.get("assessment_policy") or {}
    gp = data.get("generation_policy") or {}
    eq = data.get("extraction_quality") or {}

    return CanonicalSourceModel(
        document_id=str(meta.get("document_id", "")),
        schema_version=str(meta.get("schema_version", "1.0")),
        document_class=str(meta.get("document_class", "")),
        model_structures=list(meta.get("model_structures") or []),
        assessment_policy=AssessmentPolicy(
            official_scoring_available=bool(ap.get("official_scoring_available", False)),
            source_status=str(ap.get("source_status", "absent_in_document")),
            external_dependency=str(ap.get("external_dependency", "")),
            prohibited_inference=list(ap.get("prohibited_inference") or []),
        ),
        generation_policy=GenerationPolicy(
            instrument_generation_allowed=bool(gp.get("instrument_generation_allowed", True)),
            normative_status=str(gp.get("normative_status", "non_normative")),
            disclaimer=str(gp.get(
                "disclaimer", "以下题目由系统辅助生成，不构成官方评估工具。"
            )),
        ),
        sections=[_section_from_dict(s) for s in data.get("sections", []) or []],
        extraction_quality=ExtractionQuality(
            coverage=str(eq.get("coverage", meta.get("coverage", "partial"))),
            source_table_count=_safe_int(eq.get("source_table_count"), "source_table_count"),
            unhandled_table_count=_safe_int(eq.get("unhandled_table_count"), "unhandled_table_count"),
            unhandled_table_ids=list(eq.get("unhandled_table_ids") or []),
            source_requirement_count=_safe_int(eq.get("source_requirement_count"), "source_requirement_count"),
            issues=list(eq.get("issues") or []),
        ),
    )
