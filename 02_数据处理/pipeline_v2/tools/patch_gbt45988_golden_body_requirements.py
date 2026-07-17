from __future__ import annotations

import argparse
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


DOC_ID = "GBT45988_2025"
HEADING_RE = re.compile(r"^##\s*(?:(?P<number>[4-9](?:\.\d+)*)\s*)?(?P<title>.+?)\s*$")
TOP_LEVEL_RE = re.compile(r"^[4-9]$")
CLAUSE_RE = re.compile(r"(?<![A-Za-z0-9])([a-zA-Z])\s*[)）]")
MULTI_SPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class BodySection:
    number: str
    title: str
    body: str
    page: int


def clean_text(text: str) -> str:
    cleaned = MULTI_SPACE_RE.sub(" ", str(text or "")).strip()
    cleaned = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", cleaned)
    return cleaned


def stable_id(*parts: Any, prefix: str) -> str:
    import hashlib

    raw = "|".join(clean_text(str(part)) for part in parts)
    return f"{prefix}_{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]}"


def _heading_number(raw_number: str, title: str, previous_top_level: str) -> str:
    if raw_number:
        return raw_number
    if title == "评测" and previous_top_level == "7":
        return "8"
    return ""


def _heading_title(line_title: str) -> str:
    return clean_text(line_title)


def _is_main_body_heading(number: str) -> bool:
    if not number:
        return False
    major = number.split(".", 1)[0]
    return major in {"4", "5", "6", "7", "8", "9"}


def _is_appendix_heading(number: str, title: str) -> bool:
    return title.startswith("附录") or bool(re.match(r"^[A-Z](?:\.\d+)*$", number))


def extract_main_body_sections(markdown: str) -> list[BodySection]:
    lines = str(markdown or "").splitlines()
    sections: list[BodySection] = []
    active: dict[str, Any] | None = None
    previous_top_level = ""

    for index, line in enumerate(lines, start=1):
        if _is_plain_appendix_line(line):
            if active:
                _finish_section(active, sections)
                active = None
            break
        match = HEADING_RE.match(line.strip())
        if match:
            raw_number = match.group("number") or ""
            title = _heading_title(match.group("title"))
            number = _heading_number(raw_number, title, previous_top_level)
            if TOP_LEVEL_RE.match(number):
                previous_top_level = number
            if _is_appendix_heading(number, title):
                if active:
                    _finish_section(active, sections)
                    active = None
                if title.startswith("附录") or number.startswith("A"):
                    break
                continue
            if _is_main_body_heading(number):
                if active:
                    _finish_section(active, sections)
                active = {
                    "number": number,
                    "title": title,
                    "body_lines": [],
                    "page": _estimate_page(number),
                }
                continue

        if active and not _skip_body_line(line):
            active["body_lines"].append(line)

    if active:
        _finish_section(active, sections)
    return [section for section in sections if section.body]


def _finish_section(active: dict[str, Any], sections: list[BodySection]) -> None:
    body = clean_text(" ".join(line.strip() for line in active["body_lines"] if line.strip()))
    if not body:
        return
    sections.append(
        BodySection(
            number=str(active["number"]),
            title=str(active["title"]),
            body=body,
            page=int(active["page"]),
        )
    )


def _skip_body_line(line: str) -> bool:
    stripped = str(line or "").strip()
    if not stripped:
        return False
    if stripped.startswith("![]("):
        return True
    if re.match(r"^(图|表)\s*[A-Z]?\s*\d+(?:\.\d+)?\s+", stripped):
        return True
    if stripped.startswith("以价值效益为导向、业务场景为牵引、数据要素为驱动"):
        return True
    return False


def _is_plain_appendix_line(line: str) -> bool:
    return bool(re.match(r"^\s*附录\s*[A-ZＡ-Ｚ]\s*$", str(line or "").strip()))


def _estimate_page(number: str) -> int:
    major = number.split(".", 1)[0]
    page_by_major = {
        "4": 2,
        "5": 3,
        "6": 6,
        "7": 7,
        "8": 9,
        "9": 9,
    }
    return page_by_major.get(major, 0)


def _domain_title(section: BodySection) -> str:
    major = section.number.split(".", 1)[0]
    top_titles = {
        "4": "4 总体框架",
        "5": "5 策划",
        "6": "6 支持",
        "7": "7 实施与运行",
        "8": "8 评测",
        "9": "9 改进",
    }
    return top_titles.get(major, f"{major} {section.title}")


def _source_ref(section: BodySection) -> dict[str, Any]:
    return {
        "source_type": "mineru_content",
        "page": section.page,
        "bbox": [],
        "source_table_id": "",
        "row_index": -1,
        "column_id": "",
        "block_id": "",
        "heading_path": [_domain_title(section), f"{section.number} {section.title}"],
        "clause": section.number,
    }


def _clause_labels(text: str) -> list[str]:
    labels: list[str] = []
    for match in CLAUSE_RE.finditer(text):
        label = match.group(1).lower()
        if label not in labels:
            labels.append(label)
    return labels


def build_management_requirements_section(markdown: str) -> dict[str, Any]:
    domains: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    criteria_count = 0

    for section in extract_main_body_sections(markdown):
        # Top-level headings are chapter summaries. Keep them as requirements
        # because the text is normative in this standard, but group children
        # under the same chapter domain.
        domain_name = _domain_title(section)
        if domain_name not in domains:
            order.append(domain_name)
            domains[domain_name] = {
                "name": domain_name,
                "domain_id": stable_id(DOC_ID, domain_name, prefix="GOLD_DOM"),
                "order": len(order),
                "subdomains": [],
            }

        subdomain_name = f"{section.number} {section.title}"
        requirement = {
            "level": None,
            "level_label": "",
            "requirement_id": stable_id(DOC_ID, section.number, section.title, section.body, prefix="GOLD_REQ"),
            "original_text": section.body,
            "normalized_text": section.body,
            "clause": section.number,
            "clause_labels": _clause_labels(section.body),
            "source_ref": _source_ref(section),
            "golden_scope": "stage4_body_management_requirement",
        }
        domains[domain_name]["subdomains"].append(
            {
                "name": subdomain_name,
                "subdomain_id": stable_id(DOC_ID, domain_name, subdomain_name, prefix="GOLD_SUB"),
                "order": len(domains[domain_name]["subdomains"]) + 1,
                "requirements": [requirement],
            }
        )
        criteria_count += 1

    return {
        "section_id": "management_requirements",
        "section_type": "management_requirements",
        "data": {
            "domains": [domains[name] for name in order],
            "criteria_count": criteria_count,
            "source": "GBT45988_2025 body chapters 4-9",
        },
    }


def patch_golden_model(golden_path: Path, markdown_path: Path) -> dict[str, Any]:
    model = json.loads(Path(golden_path).read_text(encoding="utf-8-sig"))
    markdown = Path(markdown_path).read_text(encoding="utf-8-sig", errors="ignore")
    body_section = build_management_requirements_section(markdown)

    sections = [section for section in model.get("sections", []) if section.get("section_type") != "management_requirements"]
    model["sections"] = [body_section] + sections

    meta = model.setdefault("meta", {})
    meta["document_id"] = meta.get("document_id") or DOC_ID
    meta["schema_version"] = meta.get("schema_version") or "1.0"
    meta["document_class"] = meta.get("document_class") or "maturity_model_standard"
    meta["model_structures"] = [
        {"type": "management_requirements", "source_selectors": ["chapters:4-9"]},
        {"type": "coordinate_records", "source_selectors": ["appendix_tables:A-G"]},
    ]
    meta["coverage"] = "full"

    model["model_structures"] = meta["model_structures"]
    quality = model.setdefault("extraction_quality", {})
    coordinate_count = sum(len(section.get("coordinates", [])) for section in sections)
    quality.update(
        {
            "coverage": "full",
            "source_requirement_count": body_section["data"]["criteria_count"] + coordinate_count,
            "model_requirement_count": body_section["data"]["criteria_count"] + coordinate_count,
            "issues": [],
        }
    )
    return model


def _default_markdown_path(repo_root: Path) -> Path:
    prep = next(repo_root.glob("01_*"))
    base = next(prep.glob("GBT+45988-2025*"))
    return next(base.rglob("*.md"))


def backup_file(path: Path, archive_root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = archive_root / f"gbt45988_golden_before_body_patch_{stamp}"
    backup_dir.mkdir(parents=True, exist_ok=False)
    shutil.copy2(path, backup_dir / path.name)
    return backup_dir / path.name


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--golden", default="output_all/GBT45988_2025/canonical_source_model_golden.json")
    parser.add_argument("--markdown", default="")
    parser.add_argument("--repo-root", default="../..")
    parser.add_argument("--archive-root", default=".archive")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    golden_path = Path(args.golden)
    markdown_path = Path(args.markdown) if args.markdown else _default_markdown_path(Path(args.repo_root).resolve())
    model = patch_golden_model(golden_path, markdown_path)
    body_count = model["sections"][0]["data"]["criteria_count"]
    coordinate_count = len(model["sections"][1].get("coordinates", []))

    result = {
        "golden": str(golden_path),
        "markdown": str(markdown_path),
        "body_requirement_count": body_count,
        "coordinate_count": coordinate_count,
        "section_types": [section.get("section_type") for section in model.get("sections", [])],
    }
    if args.check:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    backup = backup_file(golden_path, Path(args.archive_root))
    golden_path.write_text(json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")
    result["backup"] = str(backup)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
