from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stages.stage5_criteria_bank_builder import (
    RequirementRecord,
    clean_text,
    infer_evidence_type,
    split_clauses,
    unique_criterion_id,
    _leading_clause_label,
    _strip_leading_clause_marker,
)
from stages.stage6_5_semantic_validator import SemanticModelValidator
from stages.stage6_semantic_model_builder import SemanticModelBuilder


OUTPUT_DIR = Path("output_all/TAIITRE_10004_2023")
GOLDEN = OUTPUT_DIR / "canonical_source_model_golden.json"


def _source_ref_to_dict(ref: Any) -> dict[str, Any]:
    if isinstance(ref, dict):
        return dict(ref)
    return {}


def _req_source_refs(req: dict[str, Any]) -> list[dict[str, Any]]:
    refs = req.get("source_refs")
    if isinstance(refs, list):
        return [_source_ref_to_dict(ref) for ref in refs if ref]
    return []


def _iter_records(model: dict[str, Any]) -> list[RequirementRecord]:
    records: list[RequirementRecord] = []
    doc_id = str(model.get("meta", {}).get("document_id") or model.get("document_id") or "TAIITRE_10004_2023")
    for section in model.get("sections", []):
        section_id = str(section.get("section_id", ""))
        section_type = str(section.get("section_type", ""))
        if section_type == "stage_first_hierarchy":
            for stage in section.get("stages", []):
                stage_name = str(stage.get("stage_name", ""))
                stage_order = stage.get("stage_order")
                for domain in stage.get("evaluation_domains", []):
                    domain_name = str(domain.get("name", ""))
                    for subdomain in domain.get("subdomains", []):
                        subdomain_name = str(subdomain.get("name", ""))
                        source_clause = str(subdomain.get("source_clause", ""))
                        for req in subdomain.get("requirements", []):
                            records.append(
                                RequirementRecord(
                                    document_id=doc_id,
                                    section_id=section_id,
                                    section_type=section_type,
                                    parent_requirement_id=str(req.get("node_id") or req.get("requirement_id") or ""),
                                    original_text=str(req.get("original_text", "")),
                                    normalized_text=str(req.get("normalized_text", "")),
                                    path=[stage_name, domain_name, subdomain_name],
                                    source_refs=_req_source_refs(req),
                                    clause_label=str(req.get("clause_label", "")),
                                    level=stage_order,
                                    level_label=stage_name,
                                    source_clause=source_clause,
                                    context={"stage_code": stage.get("stage_code", ""), "source_clause": source_clause},
                                )
                            )
        elif section_type == "coordinate_records":
            for coordinate in section.get("coordinates", []):
                path = [
                    str(coordinate.get("maturity_stage", "")),
                    f"{coordinate.get('maturity_tier')}档",
                    str(coordinate.get("coverage_breadth", "")),
                    str(coordinate.get("coverage_depth", "")),
                ]
                for req in coordinate.get("key_requirements", []):
                    records.append(
                        RequirementRecord(
                            document_id=doc_id,
                            section_id=section_id,
                            section_type=section_type,
                            parent_requirement_id=str(req.get("requirement_id") or req.get("node_id") or ""),
                            original_text=str(req.get("original_text", "")),
                            normalized_text=str(req.get("normalized_text", "")),
                            path=path,
                            source_refs=_req_source_refs(req),
                            clause_label=str(req.get("clause_label", "")),
                            level=coordinate.get("maturity_tier"),
                            level_label=str(coordinate.get("maturity_stage", "")),
                            source_clause=str(req.get("source_clause", "")),
                            context={"coordinate_id": coordinate.get("coordinate_id", "")},
                        )
                    )
    return records


def build_criteria_bank(model: dict[str, Any]) -> dict[str, Any]:
    records = _iter_records(model)
    criteria: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for record in records:
        clauses = split_clauses(record.original_text)
        for idx, (clause_label, clause_text) in enumerate(clauses):
            effective_label = clause_label or record.clause_label or _leading_clause_label(clause_text)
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
            criteria.append(
                {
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
                    "atomic_text": clean_text(effective_text),
                    "normalized_text": "",
                    "normalization_status": "skipped",
                    "normalization_error": "",
                    "evidence_type": infer_evidence_type(effective_text),
                    "source_refs": record.source_refs,
                    "split_strategy": "rule_clause_marker" if clause_label else "whole_requirement",
                }
            )

    return {
        "meta": {
            "document_id": model.get("meta", {}).get("document_id", "TAIITRE_10004_2023"),
            "schema_version": "1.0",
            "source_requirement_count": len(records),
            "criterion_count": len(criteria),
            "skipped_section_types": ["weighted_indicator_tree"],
        },
        "criteria": criteria,
    }


def _backup(output_dir: Path, archive_root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = archive_root / f"taiitre_stage5_6_before_rebuild_{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=False)
    for name in (
        "canonical_source_model.yaml",
        "criteria_bank.yaml",
        "assessment_semantic_model.yaml",
        "semantic_validation_report.json",
    ):
        source = output_dir / name
        if source.exists():
            shutil.copy2(source, backup_dir / name)
    return backup_dir


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default=str(OUTPUT_DIR))
    parser.add_argument("--archive-root", default=".archive")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    golden_path = output_dir / "canonical_source_model_golden.json"
    model = json.loads(golden_path.read_text(encoding="utf-8-sig"))
    backup_dir = _backup(output_dir, Path(args.archive_root))

    (output_dir / "canonical_source_model.yaml").write_text(
        yaml.dump(model, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )

    criteria_bank = build_criteria_bank(model)
    (output_dir / "criteria_bank.yaml").write_text(
        yaml.dump(criteria_bank, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )

    semantic_model = SemanticModelBuilder().build(
        canonical_source_model=model,
        criteria_bank=criteria_bank,
    )
    (output_dir / "assessment_semantic_model.yaml").write_text(
        yaml.dump(semantic_model, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )

    validation = SemanticModelValidator().validate(semantic_model)
    (output_dir / "semantic_validation_report.json").write_text(
        json.dumps(validation, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(
        json.dumps(
            {
                "backup_dir": str(backup_dir),
                "source_requirement_count": criteria_bank["meta"]["source_requirement_count"],
                "criterion_count": criteria_bank["meta"]["criterion_count"],
                "semantic_node_count": semantic_model["meta"]["node_count"],
                "semantic_validation": validation["status"],
                "publishable": validation["publishable"],
                "semantic_summary": validation["summary"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if validation["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
