from __future__ import annotations

import argparse
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[dict[str, Any]]]] = []
        self._table: list[list[dict[str, Any]]] | None = None
        self._row: list[dict[str, Any]] | None = None
        self._cell: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag == "td" and self._row is not None:
            attr = {k: v for k, v in attrs}
            self._cell = {
                "text": "",
                "rowspan": int(attr.get("rowspan") or 1),
                "colspan": int(attr.get("colspan") or 1),
            }

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell["text"] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "td" and self._row is not None and self._cell is not None:
            self._cell["text"] = _clean_text(self._cell["text"])
            self._row.append(self._cell)
            self._cell = None
        elif tag == "tr" and self._table is not None and self._row is not None:
            self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None


def _clean_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    text = text.replace("； ", "；").replace("， ", "，")
    return text


def _norm(text: str) -> str:
    text = _clean_text(text)
    text = text.replace("（", "(").replace("）", ")")
    text = text.replace("，", ",").replace("；", ";").replace("。", ".").replace("、", ",")
    return re.sub(r"\s+", "", text).lower()


def _expand_table(raw_rows: list[list[dict[str, Any]]]) -> list[list[str]]:
    grid: list[list[str]] = []
    spans: dict[tuple[int, int], tuple[str, int, int]] = {}
    for r_idx, raw_row in enumerate(raw_rows):
        row: list[str] = []
        c_idx = 0
        for cell in raw_row:
            while (r_idx, c_idx) in spans:
                text, rowspan, colspan = spans[(r_idx, c_idx)]
                row.append(text)
                c_idx += 1
            text = cell["text"]
            rowspan = cell["rowspan"]
            colspan = cell["colspan"]
            for offset in range(colspan):
                row.append(text)
                if rowspan > 1:
                    for rr in range(r_idx + 1, r_idx + rowspan):
                        spans[(rr, c_idx + offset)] = (text, rowspan, colspan)
            c_idx += colspan
        while (r_idx, c_idx) in spans:
            text, rowspan, colspan = spans[(r_idx, c_idx)]
            row.append(text)
            c_idx += 1
        grid.append(row)
    return grid


def _parse_tables(md_text: str) -> list[list[list[str]]]:
    parser = _TableParser()
    parser.feed(md_text)
    return [_expand_table(table) for table in parser.tables]


def _source_requirements(md_path: Path) -> dict[str, dict[int, str]]:
    md = md_path.read_text(encoding="utf-8-sig")
    tables = _parse_tables(md)
    result: dict[str, dict[int, str]] = {}
    for table in tables:
        if not table:
            continue
        header = table[0]
        if not {"一级", "二级", "三级", "四级", "五级"}.issubset(set(header)):
            continue
        for row in table[1:]:
            if len(row) < 6:
                continue
            name = row[0]
            if not name or name == "能力域" or name == "能力子域":
                continue
            levels = {level: row[level] for level in range(1, min(6, len(row)))}
            result[name] = levels
    return result


def _golden_requirements(golden_path: Path) -> dict[str, dict[int, str]]:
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


def compare(md_path: Path, golden_path: Path) -> dict[str, Any]:
    source = _source_requirements(md_path)
    golden = _golden_requirements(golden_path)
    mismatches = []
    for name, source_levels in source.items():
        golden_levels = golden.get(name)
        if not golden_levels:
            mismatches.append({"subdomain": name, "code": "MISSING_SUBDOMAIN"})
            continue
        for level, source_text in source_levels.items():
            golden_text = golden_levels.get(level, "")
            if _norm(source_text) != _norm(golden_text):
                mismatches.append(
                    {
                        "subdomain": name,
                        "level": level,
                        "source": source_text,
                        "golden": golden_text,
                    }
                )
    return {
        "source_subdomains": len(source),
        "golden_subdomains": len(golden),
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
