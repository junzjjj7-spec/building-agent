from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


LEVEL_RE = re.compile(
    r"(?:^|\n)\s*(?:#+\s*)?(?:<[^>]+>\s*)*(?:[)）]\s*)?"
    r"(?:第\s*([一二三四五12345]?)\s*级\s*(?:<[^>]+>\s*)*[,，:：]?\s*"
    r"(初始级|受管理级|稳健级|量化管理级|优化级)?|([一二三四五])级)"
)
CAPABILITY_STANDARD_RE = re.compile(r"能力等级标准如下")

LEVEL_MAP = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "1": 1,
    "2": 2,
    "3": 3,
    "4": 4,
    "5": 5,
}
LEVEL_LABEL_MAP = {
    "初始级": 1,
    "受管理级": 2,
    "稳健级": 3,
    "量化管理级": 4,
    "优化级": 5,
}


def _strip_markup(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text or "")
    text = text.replace("\ufeff", "")
    return text


def _norm(text: str) -> str:
    text = _strip_markup(text)
    text = text.lower()
    text = re.sub(r"\s+", "", text)
    for abbreviation in ("cde", "sor", "crud", "etl"):
        text = text.replace(abbreviation, "")
    text = re.sub(r"[，。；：、,.;:（）()《》“”\"'—\-_/·]", "", text)
    return text


def _line_text(line: str) -> str:
    line = _strip_markup(line).strip()
    line = re.sub(r"^#+\s*", "", line)
    line = re.sub(r"^\d+[）)]", "", line).strip()
    return line


def _golden_items(golden_path: Path) -> dict[str, dict[int, str]]:
    model = json.loads(golden_path.read_text(encoding="utf-8-sig"))
    result: dict[str, dict[int, str]] = {}
    for section in model.get("sections", []):
        data = section.get("data") or {}
        for domain in data.get("domains", []):
            for subdomain in domain.get("subdomains", []):
                result[subdomain["name"]] = {
                    int(req["level"]): req.get("original_text", "")
                    for req in subdomain.get("requirements", [])
                }
    return result


def _source_items(md_path: Path, item_names: list[str]) -> dict[str, dict[int, str]]:
    text = md_path.read_text(encoding="utf-8-sig")
    body_start_match = re.search(r"^##\s+6\s+数据战略\s*$", text, re.MULTILINE)
    body_start = body_start_match.start() if body_start_match else 0
    title_positions: list[tuple[int, str]] = []
    for name in item_names:
        pattern = re.compile(rf"^##\s+(?:\d+(?:\.\d+)?\s*)?{re.escape(name)}\s*$", re.MULTILINE)
        for match in pattern.finditer(text):
            if match.start() < body_start:
                continue
            title_positions.append((match.start(), name))
    title_positions.sort()

    result: dict[str, dict[int, str]] = {}
    for idx, (start, name) in enumerate(title_positions):
        end = title_positions[idx + 1][0] if idx + 1 < len(title_positions) else len(text)
        block = text[start:end]
        standard = CAPABILITY_STANDARD_RE.search(block)
        if not standard:
            continue
        level_block = _strip_markup(block[standard.end() :])
        matches = list(LEVEL_RE.finditer(level_block))
        normalized_matches = []
        for idx_match, match in enumerate(matches):
            explicit_text = match.group(1) or match.group(3)
            label = match.group(2)
            if explicit_text or label:
                normalized_matches.append(match)
                continue
            level_position = len(normalized_matches) + 1
            if 1 <= level_position <= 5:
                normalized_matches.append(match)
        matches = normalized_matches
        levels: dict[int, str] = {}
        for level_index, match in enumerate(matches):
            level_text = match.group(1) or match.group(3)
            level_label = match.group(2)
            level = LEVEL_MAP.get(level_text) if level_text else LEVEL_LABEL_MAP.get(level_label or "")
            if not level:
                level = level_index + 1
            if not level:
                continue
            content_start = match.end()
            content_end = matches[level_index + 1].start() if level_index + 1 < len(matches) else len(level_block)
            lines = []
            for raw_line in level_block[content_start:content_end].splitlines():
                line = _line_text(raw_line)
                if not line:
                    continue
                if line.startswith("## ") or re.match(r"^\d+(?:\.\d+)*\s+", line):
                    break
                lines.append(line)
            levels[level] = "".join(lines)
        if levels:
            result[name] = levels
    return result


def compare(md_path: Path, golden_path: Path) -> dict[str, Any]:
    golden = _golden_items(golden_path)
    source = _source_items(md_path, list(golden.keys()))
    mismatches: list[dict[str, Any]] = []

    for name, golden_levels in golden.items():
        source_levels = source.get(name)
        if not source_levels:
            mismatches.append({"item": name, "code": "SOURCE_ITEM_MISSING"})
            continue
        if sorted(source_levels) != [1, 2, 3, 4, 5]:
            mismatches.append({"item": name, "code": "SOURCE_LEVELS_MISMATCH", "levels": sorted(source_levels)})
            continue
        for level, golden_text in golden_levels.items():
            source_text = source_levels.get(level, "")
            source_norm = _norm(source_text)
            golden_norm = _norm(golden_text)
            if source_norm == golden_norm:
                continue
            if golden_norm and golden_norm in source_norm:
                continue
            if source_norm and source_norm in golden_norm:
                continue
            mismatches.append(
                {
                    "item": name,
                    "level": level,
                    "code": "TEXT_MISMATCH",
                    "source": source_text,
                    "golden": golden_text,
                }
            )

    return {
        "source_items": len(source),
        "golden_items": len(golden),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("md_path")
    parser.add_argument("golden_path")
    args = parser.parse_args()
    report = compare(Path(args.md_path), Path(args.golden_path))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["mismatch_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
