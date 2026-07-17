from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


BAD_TEXT_FRAGMENTS = (
    "?",
    "\ufffd",
    "\u25a1",
    "需求标",
    "方案调度",
    "调度方案调度",
    "数据和有效执行",
    "系统集成现场",
    "省级配置",
    "应仿或",
    "并按照执行",
    "b) c) 调度",
    "a) 务分析",
)


TRUNCATED_OPENING_PREFIXES = (
    "持仪器",
    "划，实现",
    "单元；",
    "据的在线分析",
    "执行系统集成",
    "等知识库",
    "段，对主要能源",
    "给管 c)",
    "给管c)",
)


EXPECTED_COUNTS = {
    "GBT36073_2025": {"requirements": {5: 33}, "original_text": 165},
    "GBT39116_2020": {"requirements": {5: 20}, "original_text": 100},
    "GBT43439_2023": {"requirements": {5: 29}, "original_text": 145},
    "GBT45988_2025": {
        "requirements": {1: 31},
        "key_requirements": {1: 131},
        "original_text": 162,
    },
    "SME_2024": {"level_requirements": {4: 16}, "original_text": 64},
    "TAIITRE_10004_2023": {
        "requirements": {1: 9, 2: 31, 3: 25, 4: 38, 5: 11, 6: 1},
        "key_requirements": {2: 2, 3: 13},
        "original_text": 402,
    },
}


def _issue(code: str, path: str, message: str, **extra: Any) -> dict[str, Any]:
    item = {"code": code, "path": path, "message": message}
    item.update(extra)
    return item


def _walk_dicts(value: Any, path: str = "$"):
    if isinstance(value, dict):
        yield path, value
        for key, child in value.items():
            yield from _walk_dicts(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk_dicts(child, f"{path}[{index}]")


def _document_id(model: dict[str, Any], fallback: str) -> str:
    meta = model.get("meta") if isinstance(model.get("meta"), dict) else {}
    return str(meta.get("document_id") or model.get("document_id") or fallback)


def _model_structure_types(model: dict[str, Any]) -> set[str]:
    meta = model.get("meta") if isinstance(model.get("meta"), dict) else {}
    structures = meta.get("model_structures") or model.get("model_structures") or []
    return {str(item.get("type")) for item in structures if isinstance(item, dict) and item.get("type")}


def _count_original_text(model: dict[str, Any]) -> int:
    return sum(1 for _, node in _walk_dicts(model) if isinstance(node.get("original_text"), str))


def _group_count_distribution(model: dict[str, Any]) -> dict[str, dict[int, int]]:
    distribution: dict[str, dict[int, int]] = {}
    for _, node in _walk_dicts(model):
        for key in ("requirements", "level_requirements", "key_requirements", "weighted_indicators"):
            items = node.get(key)
            if isinstance(items, list):
                distribution.setdefault(key, {})
                distribution[key][len(items)] = distribution[key].get(len(items), 0) + 1
    return distribution


def _expected_level_sequence(doc_id: str, group_key: str, levels: list[int]) -> list[int] | None:
    if not levels:
        return None
    if doc_id == "SME_2024" and group_key == "level_requirements":
        return [1, 2, 3, 4]
    if doc_id in {"GBT36073_2025", "GBT39116_2020", "GBT43439_2023"} and group_key == "requirements":
        return [1, 2, 3, 4, 5]
    if group_key == "level_requirements" and set(levels).issubset({1, 2, 3, 4, 5}) and max(levels) == 5:
        return [1, 2, 3, 4, 5]
    return None


def _looks_like_maturity_requirement_path(path: str) -> bool:
    return ".requirements[" in path or ".level_requirements[" in path


def _section_type_for_path(model: dict[str, Any], path: str) -> str:
    match = re.match(r"^\$\.sections\[(\d+)\]", path)
    if not match:
        return ""
    sections = model.get("sections")
    if not isinstance(sections, list):
        return ""
    index = int(match.group(1))
    if index >= len(sections) or not isinstance(sections[index], dict):
        return ""
    return str(sections[index].get("section_type", ""))


def _looks_like_truncated_requirement_opening(text: str) -> bool:
    compact = re.sub(r"\s+", "", text or "")
    return any(compact.startswith(prefix.replace(" ", "")) for prefix in TRUNCATED_OPENING_PREFIXES)


def validate_golden_model(model: dict[str, Any], *, source_name: str = "") -> dict[str, Any]:
    doc_id = _document_id(model, fallback=Path(source_name).parent.name if source_name else "")
    issues: list[dict[str, Any]] = []

    if "meta" not in model:
        issues.append(_issue("MISSING_META", "$", "golden should use the current schema with top-level meta"))

    if not model.get("sections"):
        issues.append(_issue("SECTIONS_MISSING", "$.sections", "golden has no sections"))

    structures = _model_structure_types(model)
    if not structures:
        issues.append(_issue("MODEL_STRUCTURE_MISSING", "$.meta.model_structures", "model_structures is empty"))

    original_text_count = 0
    for path, node in _walk_dicts(model):
        if "original_text" not in node:
            continue
        original_text_count += 1
        text = node.get("original_text")
        if not isinstance(text, str) or not text.strip():
            issues.append(_issue("ORIGINAL_TEXT_EMPTY", path, "original_text is empty"))
            continue
        for fragment in BAD_TEXT_FRAGMENTS:
            if fragment in text:
                issues.append(
                    _issue(
                        "BAD_TEXT_FRAGMENT",
                        path,
                        f"original_text contains suspicious fragment: {fragment}",
                        fragment=fragment,
                        text=text,
                    )
                )
        if re.search(r"(^|[。；;]\s*)[a-z][)）]\s*($|[。；;])", text, re.IGNORECASE):
            issues.append(_issue("STANDALONE_CLAUSE_MARKER", path, "clause marker has no body", text=text))
        if re.search(r"[a-z][)）]\s*[。；;]?\s*[a-z][)）]", text, re.IGNORECASE):
            issues.append(_issue("ADJACENT_CLAUSE_MARKERS", path, "adjacent clause markers suggest missing text", text=text))
        if _looks_like_maturity_requirement_path(path) and _looks_like_truncated_requirement_opening(text):
            issues.append(
                _issue(
                    "TRUNCATED_REQUIREMENT_OPENING",
                    path,
                    "maturity requirement appears to start in the middle of a sentence",
                    text=text,
                )
            )

    for path, node in _walk_dicts(model):
        for group_key in ("requirements", "level_requirements"):
            items = node.get(group_key)
            if not isinstance(items, list) or not items:
                continue
            if _section_type_for_path(model, path) == "management_requirements":
                continue
            levels = [item.get("level") for item in items if isinstance(item, dict) and "level" in item]
            if not levels:
                continue
            if not all(isinstance(level, int) for level in levels):
                issues.append(_issue("LEVEL_NOT_INTEGER", path, f"{group_key} contains non-integer level", levels=levels))
                continue
            if len(set(levels)) != len(levels):
                issues.append(_issue("LEVEL_DUPLICATE", path, f"{group_key} contains duplicate levels", levels=levels))
            expected = _expected_level_sequence(doc_id, group_key, levels)
            if expected and sorted(levels) != expected:
                issues.append(
                    _issue(
                        "LEVEL_SEQUENCE_MISMATCH",
                        path,
                        f"{group_key} levels should be {expected}",
                        levels=levels,
                        expected=expected,
                    )
                )

    counts = {
        "original_text": original_text_count,
        "groups": _group_count_distribution(model),
    }
    expected_counts = EXPECTED_COUNTS.get(doc_id)
    if expected_counts:
        expected_original = expected_counts.get("original_text")
        if original_text_count != expected_original:
            issues.append(
                _issue(
                    "ORIGINAL_TEXT_COUNT_MISMATCH",
                    "$",
                    f"expected {expected_original} original_text nodes",
                    actual=original_text_count,
                    expected=expected_original,
                )
            )
        for key, expected_distribution in expected_counts.items():
            if key == "original_text":
                continue
            actual_distribution = counts["groups"].get(key, {})
            if actual_distribution != expected_distribution:
                issues.append(
                    _issue(
                        "GROUP_COUNT_DISTRIBUTION_MISMATCH",
                        "$",
                        f"{key} distribution mismatch",
                        group_key=key,
                        actual=actual_distribution,
                        expected=expected_distribution,
                    )
                )

    return {
        "document_id": doc_id,
        "source": source_name,
        "status": "passed" if not issues else "failed",
        "counts": counts,
        "issues": issues,
    }


def validate_golden_file(path: Path | str) -> dict[str, Any]:
    file_path = Path(path)
    model = json.loads(file_path.read_text(encoding="utf-8-sig"))
    return validate_golden_model(model, source_name=str(file_path))


def _normalize_for_evidence(text: str) -> str:
    text = str(text or "")
    replacements = {
        "（": "(",
        "）": ")",
        "，": ",",
        "；": ";",
        "：": ":",
        "。": ".",
        "、": ",",
        "—": "-",
        "－": "-",
        "％": "%",
        " ": "",
        "\u3000": "",
        "\n": "",
        "\r": "",
        "\t": "",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    text = re.sub(r"<[^>]+>", "", text)
    return text.lower()


def _source_text_for_doc(repo_root: Path, doc_id: str) -> str:
    prep = next(repo_root.glob("01_*"))
    patterns = {
        "GBT36073_2025": ["*36073*.md", "*36073*content_list_v2.json"],
        "GBT39116_2020": ["*39116*.md", "*39116*content_list_v2.json"],
        "GBT43439_2023": ["*43439*.md", "*43439*content_list_v2.json"],
        "GBT45988_2025": ["*45988*.md", "*45988*content_list_v2.json"],
        "TAIITRE_10004_2023": ["*10004*.md", "*10004*content_list_v2.json"],
        "SME_2024": ["*content_list_v2.json"],
    }
    chunks: list[str] = []
    for pattern in patterns.get(doc_id, []):
        for path in prep.rglob(pattern):
            if doc_id == "SME_2024" and "中小企业" not in str(path):
                continue
            try:
                chunks.append(path.read_text(encoding="utf-8-sig", errors="ignore"))
            except OSError:
                continue
    return "\n".join(chunks)


def _text_evidence_status(text: str, source_norm: str) -> tuple[str, dict[str, Any]]:
    norm = _normalize_for_evidence(text)
    if not norm:
        return "missing", {"reason": "empty"}
    if norm in source_norm:
        return "exact", {}

    # Long table cells are often manually repaired from OCR line fragments. Use
    # several distinctive windows as evidence instead of requiring one exact span.
    window_size = 24
    if len(norm) >= window_size:
        windows = []
        step = max(12, window_size // 2)
        for start in range(0, max(1, len(norm) - window_size + 1), step):
            window = norm[start : start + window_size]
            if len(window) >= 12:
                windows.append(window)
        hits = sum(1 for window in windows if window in source_norm)
        needed = max(1, min(3, (len(windows) + 2) // 3))
        if hits >= needed:
            return "partial", {"window_hits": hits, "window_total": len(windows), "window_needed": needed}

    return "missing", {"length": len(norm)}


def validate_source_coverage(golden_path: Path | str, repo_root: Path | str) -> dict[str, Any]:
    path = Path(golden_path)
    root = Path(repo_root)
    model = json.loads(path.read_text(encoding="utf-8-sig"))
    doc_id = _document_id(model, fallback=path.parent.name)
    source_norm = _normalize_for_evidence(_source_text_for_doc(root, doc_id))
    items = []
    for node_path, node in _walk_dicts(model):
        text = node.get("original_text")
        if not isinstance(text, str):
            continue
        status, detail = _text_evidence_status(text, source_norm)
        items.append(
            {
                "path": node_path,
                "requirement_id": node.get("requirement_id") or node.get("indicator_id") or node.get("id"),
                "status": status,
                "detail": detail,
                "text": text,
            }
        )
    counts: dict[str, int] = {}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {
        "document_id": doc_id,
        "source": str(path),
        "source_chars": len(source_norm),
        "counts": counts,
        "missing": [item for item in items if item["status"] == "missing"],
        "partial": [item for item in items if item["status"] == "partial"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="+", help="canonical_source_model_golden.json files or directories")
    parser.add_argument("--source-coverage", action="store_true", help="also compare original_text against source md/content_list text")
    parser.add_argument("--repo-root", default=".", help="repo root for source coverage")
    args = parser.parse_args()

    files: list[Path] = []
    for item in args.paths:
        path = Path(item)
        if path.is_dir():
            files.extend(sorted(path.glob("*/canonical_source_model_golden.json")))
        else:
            files.append(path)

    reports = [validate_golden_file(path) for path in files]
    result: dict[str, Any] = {
        "status": "passed" if all(r["status"] == "passed" for r in reports) else "failed",
        "reports": reports,
    }
    if args.source_coverage:
        root = Path(args.repo_root)
        result["source_coverage"] = [validate_source_coverage(path, root) for path in files]
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if all(report["status"] == "passed" for report in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
