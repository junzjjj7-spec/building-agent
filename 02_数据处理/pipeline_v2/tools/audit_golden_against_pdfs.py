from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pdfplumber
from pypdf import PdfReader


DOC_PATTERNS = {
    "GBT36073_2025": ("36073",),
    "GBT39116_2020": ("39116",),
    "GBT43439_2023": ("43439",),
    "GBT45988_2025": ("45988",),
    "SME_2024": ("2024",),
    "TAIITRE_10004_2023": ("10004",),
}


PUNCT_TRANSLATION = str.maketrans(
    {
        "（": "(",
        "）": ")",
        "，": ",",
        "。": ".",
        "；": ";",
        "：": ":",
        "、": ",",
        "％": "%",
        "～": "~",
        "—": "-",
        "－": "-",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "\u3000": " ",
    }
)


@dataclass(frozen=True)
class TextItem:
    path: str
    text: str
    id_value: str
    page: int | None
    source_refs: list[dict[str, Any]]


def normalize(text: str) -> str:
    value = str(text or "").translate(PUNCT_TRANSLATION)
    value = value.lower()
    value = re.sub(r"<[^>]+>", "", value)
    value = re.sub(r"\s+", "", value)
    value = value.replace(";", "")
    value = value.replace(".", "")
    value = value.replace(",", "")
    return value


def iter_dicts(value: Any, path: str = "$"):
    if isinstance(value, dict):
        yield path, value
        for key, child in value.items():
            yield from iter_dicts(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from iter_dicts(child, f"{path}[{index}]")


def document_id(model: dict[str, Any], fallback: str) -> str:
    meta = model.get("meta") if isinstance(model.get("meta"), dict) else {}
    return str(meta.get("document_id") or model.get("document_id") or fallback)


def source_refs(node: dict[str, Any]) -> list[dict[str, Any]]:
    refs = node.get("source_refs")
    if isinstance(refs, list):
        return [ref for ref in refs if isinstance(ref, dict)]
    ref = node.get("source_ref")
    return [ref] if isinstance(ref, dict) else []


def first_page(refs: list[dict[str, Any]]) -> int | None:
    for ref in refs:
        page = ref.get("page")
        if isinstance(page, int):
            return page
        if isinstance(page, str) and page.isdigit():
            return int(page)
    return None


def iter_original_text_items(model: dict[str, Any]) -> list[TextItem]:
    items: list[TextItem] = []
    for path, node in iter_dicts(model):
        text = node.get("original_text") if isinstance(node, dict) else None
        if not isinstance(text, str):
            continue
        refs = source_refs(node)
        id_value = (
            node.get("requirement_id")
            or node.get("indicator_id")
            or node.get("coordinate_id")
            or node.get("scenario_id")
            or node.get("id")
            or ""
        )
        items.append(
            TextItem(
                path=path,
                text=text,
                id_value=str(id_value),
                page=first_page(refs),
                source_refs=refs,
            )
        )
    return items


def find_pdf(repo_root: Path, doc_id: str) -> Path:
    patterns = DOC_PATTERNS[doc_id]
    candidates = [path for path in repo_root.rglob("*.pdf") if all(p in path.name for p in patterns)]
    candidates = [
        path
        for path in candidates
        if not any(part in {"auto", "ocr", "pdf_evidence", "images"} for part in path.parts)
    ]
    if doc_id == "SME_2024":
        candidates = [path for path in candidates if "评测" in path.name or "中小" in path.name]
    if not candidates:
        candidates = [path for path in repo_root.rglob("*.pdf") if all(p in str(path) for p in patterns)]
    if not candidates:
        raise FileNotFoundError(f"PDF not found for {doc_id}")
    candidates.sort(key=lambda p: (len(p.parts), len(str(p))))
    return candidates[0]


def extract_pdf_text(pdf_path: Path) -> tuple[str, dict[int, str], dict[str, Any]]:
    page_texts: dict[int, str] = {}
    extractor_stats: dict[str, Any] = {"pdfplumber_pages": 0, "pypdf_pages": 0}
    with pdfplumber.open(pdf_path) as pdf:
        extractor_stats["pdfplumber_pages"] = len(pdf.pages)
        for index, page in enumerate(pdf.pages, start=1):
            pieces: list[str] = []
            pieces.append(page.extract_text(x_tolerance=1, y_tolerance=3) or "")
            for table in page.extract_tables() or []:
                for row in table or []:
                    pieces.append(" ".join(str(cell or "") for cell in row))
            page_texts[index] = "\n".join(piece for piece in pieces if piece)

    try:
        reader = PdfReader(str(pdf_path))
        extractor_stats["pypdf_pages"] = len(reader.pages)
        for index, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            if text:
                page_texts[index] = page_texts.get(index, "") + "\n" + text
    except Exception as exc:  # pragma: no cover - defensive fallback
        extractor_stats["pypdf_error"] = f"{type(exc).__name__}: {exc}"

    full_text = "\n".join(page_texts[index] for index in sorted(page_texts))
    return full_text, page_texts, extractor_stats


def window_hits(query: str, source: str) -> dict[str, Any]:
    if not query:
        return {"hits": 0, "total": 0, "ratio": 0.0, "sample_missing": []}
    if query in source:
        return {"hits": 1, "total": 1, "ratio": 1.0, "sample_missing": []}
    if len(query) <= 20:
        return {"hits": 0, "total": 1, "ratio": 0.0, "sample_missing": [query]}
    size = 20 if len(query) < 80 else 28
    step = max(10, size // 2)
    windows = [query[start : start + size] for start in range(0, len(query) - size + 1, step)]
    windows = [window for window in windows if len(window) >= 12]
    if not windows:
        windows = [query]
    missing = [window for window in windows if window not in source]
    hits = len(windows) - len(missing)
    return {
        "hits": hits,
        "total": len(windows),
        "ratio": round(hits / len(windows), 4) if windows else 0.0,
        "sample_missing": missing[:5],
    }


def match_status(item: TextItem, full_norm: str, page_norms: dict[int, str]) -> tuple[str, dict[str, Any]]:
    query = normalize(item.text)
    if not query:
        return "empty", {"length": 0}
    if query in full_norm:
        return "exact", {"length": len(query)}

    page_detail = None
    if item.page is not None:
        # Source refs in existing data are not fully consistent about 0/1-based
        # pages, so probe the cited page and its immediate neighbors.
        page_candidates = [item.page - 1, item.page, item.page + 1]
        scoped = "\n".join(page_norms.get(page, "") for page in page_candidates)
        if scoped:
            page_hits = window_hits(query, scoped)
            page_detail = {"page_candidates": page_candidates, **page_hits}
            if page_hits["ratio"] >= 0.85:
                return "page_partial", {"length": len(query), "page": page_detail}

    global_hits = window_hits(query, full_norm)
    detail = {"length": len(query), "global": global_hits}
    if page_detail:
        detail["page"] = page_detail
    if global_hits["ratio"] >= 0.85:
        return "partial_high", detail
    if global_hits["ratio"] >= 0.5:
        return "partial_low", detail
    return "missing", detail


def audit_one(golden_path: Path, repo_root: Path) -> dict[str, Any]:
    model = json.loads(golden_path.read_text(encoding="utf-8-sig"))
    doc_id = document_id(model, fallback=golden_path.parent.name)
    pdf_path = find_pdf(repo_root, doc_id)
    pdf_text, page_texts, extractor_stats = extract_pdf_text(pdf_path)
    full_norm = normalize(pdf_text)
    page_norms = {page: normalize(text) for page, text in page_texts.items()}

    items = iter_original_text_items(model)
    statuses: dict[str, int] = {}
    problem_items: list[dict[str, Any]] = []
    for item in items:
        status, detail = match_status(item, full_norm, page_norms)
        statuses[status] = statuses.get(status, 0) + 1
        if status in {"missing", "partial_low", "empty"}:
            problem_items.append(
                {
                    "status": status,
                    "path": item.path,
                    "id": item.id_value,
                    "page": item.page,
                    "detail": detail,
                    "text": item.text,
                }
            )

    passed = not problem_items
    high_confidence = statuses.get("missing", 0) == 0 and statuses.get("partial_low", 0) == 0
    return {
        "document_id": doc_id,
        "golden_path": str(golden_path),
        "pdf_path": str(pdf_path),
        "status": "passed" if passed else "needs_review",
        "high_confidence": high_confidence,
        "item_count": len(items),
        "match_counts": statuses,
        "pdf_chars_normalized": len(full_norm),
        "extractor": extractor_stats,
        "problem_count": len(problem_items),
        "problem_items": problem_items[:200],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="+", help="golden files or output_all directory")
    parser.add_argument("--repo-root", default="../..")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    golden_files: list[Path] = []
    for item in args.paths:
        path = Path(item)
        if path.is_dir():
            golden_files.extend(sorted(path.glob("*/canonical_source_model_golden.json")))
        else:
            golden_files.append(path)

    reports = [audit_one(path, Path(args.repo_root).resolve()) for path in golden_files]
    result = {
        "status": "passed" if all(report["high_confidence"] for report in reports) else "needs_review",
        "reports": reports,
    }
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
