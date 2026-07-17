from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from contracts.document_understanding import DocumentUnderstanding


def document_understanding_to_dict(
    understanding: DocumentUnderstanding,
) -> dict[str, Any]:
    """Convert Stage 1 output into stable JSON-compatible data."""
    return _json_ready(asdict(understanding))


def compare_document_understanding(
    expected: DocumentUnderstanding,
    actual: DocumentUnderstanding,
) -> dict[str, Any]:
    expected_data = document_understanding_to_dict(expected)
    actual_data = document_understanding_to_dict(actual)
    mismatches: list[dict[str, Any]] = []

    _append_if_different(
        mismatches,
        "document_class",
        expected_data.get("document_class"),
        actual_data.get("document_class"),
    )
    _append_if_different(
        mismatches,
        "model_structures",
        _structure_types(expected_data),
        _structure_types(actual_data),
    )
    _append_if_different(
        mismatches,
        "level_labels",
        expected_data.get("level_labels") or [],
        actual_data.get("level_labels") or [],
    )

    _compare_table_assignments(expected_data, actual_data, mismatches)
    _compare_section_build_plans(expected_data, actual_data, mismatches)

    return {
        "matched": not mismatches,
        "summary": {
            "mismatch_count": len(mismatches),
            "expected_table_count": len(expected_data.get("table_assignments") or []),
            "actual_table_count": len(actual_data.get("table_assignments") or []),
            "expected_section_count": len(expected_data.get("section_build_plans") or []),
            "actual_section_count": len(actual_data.get("section_build_plans") or []),
        },
        "mismatches": mismatches,
    }


def write_stage1_review_files(
    *,
    actual: DocumentUnderstanding,
    expected: DocumentUnderstanding | None,
    output_dir: str | Path,
) -> dict[str, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    actual_path = output / "document_understanding_llm.json"
    expected_path = output / "document_understanding_expected.json"
    compare_path = output / "document_understanding_compare.json"

    _write_json(actual_path, document_understanding_to_dict(actual))
    paths = {"actual": actual_path}

    if expected is not None:
        _write_json(expected_path, document_understanding_to_dict(expected))
        _write_json(compare_path, compare_document_understanding(expected, actual))
        paths["expected"] = expected_path
        paths["compare"] = compare_path

    return paths


def _json_ready(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return _json_ready(asdict(value))
    if isinstance(value, dict):
        return {str(k): _json_ready(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_ready(item) for item in value]
    return value


def _structure_types(data: dict[str, Any]) -> list[str]:
    return [
        str(item.get("type", ""))
        for item in data.get("model_structures") or []
    ]


def _compare_table_assignments(
    expected_data: dict[str, Any],
    actual_data: dict[str, Any],
    mismatches: list[dict[str, Any]],
) -> None:
    expected_by_id = {
        item.get("source_table_id"): item
        for item in expected_data.get("table_assignments") or []
    }
    actual_by_id = {
        item.get("source_table_id"): item
        for item in actual_data.get("table_assignments") or []
    }

    for table_id in sorted(set(expected_by_id) | set(actual_by_id)):
        expected = expected_by_id.get(table_id)
        actual = actual_by_id.get(table_id)
        if expected is None or actual is None:
            _append_if_different(
                mismatches,
                f"table_assignments.{table_id}",
                _presence(expected),
                _presence(actual),
            )
            continue

        _append_if_different(
            mismatches,
            f"table_assignments.{table_id}.semantic_role",
            expected.get("semantic_role"),
            actual.get("semantic_role"),
        )
        _append_if_different(
            mismatches,
            f"table_assignments.{table_id}.normalizer",
            (expected.get("normalization_plan") or {}).get("normalizer"),
            (actual.get("normalization_plan") or {}).get("normalizer"),
        )


def _compare_section_build_plans(
    expected_data: dict[str, Any],
    actual_data: dict[str, Any],
    mismatches: list[dict[str, Any]],
) -> None:
    expected_by_id = {
        item.get("section_id"): item
        for item in expected_data.get("section_build_plans") or []
    }
    actual_by_id = {
        item.get("section_id"): item
        for item in actual_data.get("section_build_plans") or []
    }

    for section_id in sorted(set(expected_by_id) | set(actual_by_id)):
        expected = expected_by_id.get(section_id)
        actual = actual_by_id.get(section_id)
        if expected is None or actual is None:
            _append_if_different(
                mismatches,
                f"section_build_plans.{section_id}",
                _presence(expected),
                _presence(actual),
            )
            continue

        _append_if_different(
            mismatches,
            f"section_build_plans.{section_id}.section_type",
            expected.get("section_type"),
            actual.get("section_type"),
        )
        _append_if_different(
            mismatches,
            f"section_build_plans.{section_id}.builder",
            expected.get("builder"),
            actual.get("builder"),
        )


def _append_if_different(
    mismatches: list[dict[str, Any]],
    path: str,
    expected: Any,
    actual: Any,
) -> None:
    if expected != actual:
        mismatches.append({
            "path": path,
            "expected": expected,
            "actual": actual,
        })


def _presence(value: Any) -> str:
    return "present" if value is not None else "missing"


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
