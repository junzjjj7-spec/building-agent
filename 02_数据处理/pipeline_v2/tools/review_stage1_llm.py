from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adapters.legacy_input_adapter import LegacyInputAdapter
from stages.stage0_structural_profiler import DeterministicStructuralProfiler
from stages.stage1_document_understanding import (
    FixtureUnderstandingClient,
    LLMDocumentUnderstanding,
)
from stage1_review import write_stage1_review_files
from utils.criteria_bank_io import _read_dotenv
from utils.llm_client import LLMClient


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run Stage 1 LLM document understanding in review-only mode."
    )
    parser.add_argument("--document-id", required=True)
    parser.add_argument("--flat-json", required=True)
    parser.add_argument("--raw-json", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument(
        "--fixture-json",
        default=None,
        help="Use a fixture JSON response instead of calling the real LLM.",
    )
    parser.add_argument(
        "--expected-kind",
        choices=["none"],
        default="none",
        help="Reserved for compatibility. Use --fixture-json for comparisons.",
    )
    parser.add_argument("--llm-api-key", default=None)
    parser.add_argument("--llm-base-url", default="https://api.deepseek.com/v1")
    parser.add_argument("--llm-model", default="deepseek-chat")
    args = parser.parse_args()

    actual, expected = run_review(
        document_id=args.document_id,
        flat_json_path=args.flat_json,
        raw_json_path=args.raw_json,
        fixture_json_path=args.fixture_json,
        expected_kind=args.expected_kind,
        llm_api_key=args.llm_api_key,
        llm_base_url=args.llm_base_url,
        llm_model=args.llm_model,
    )
    paths = write_stage1_review_files(
        actual=actual,
        expected=expected or actual,
        output_dir=args.output_dir,
    )

    compare_path = paths.get("compare")
    matched = True
    mismatch_count = 0
    if compare_path:
        compare = json.loads(compare_path.read_text(encoding="utf-8"))
        matched = bool(compare.get("matched"))
        mismatch_count = int((compare.get("summary") or {}).get("mismatch_count", 0))

    print(
        f"Stage1 review document_id={args.document_id} "
        f"matched={matched} mismatches={mismatch_count}"
    )
    print(f"Output: {Path(args.output_dir)}")


def run_review(
    *,
    document_id: str,
    flat_json_path: str,
    raw_json_path: str,
    fixture_json_path: str | None = None,
    expected_kind: str = "none",
    llm_api_key: str | None = None,
    llm_base_url: str = "https://api.deepseek.com/v1",
    llm_model: str = "deepseek-chat",
):
    expected, flat_data, raw_data = _build_expected(
        expected_kind=expected_kind,
        document_id=document_id,
        flat_json_path=flat_json_path,
        raw_json_path=raw_json_path,
    )

    bundle = LegacyInputAdapter(document_id).convert(
        flat_data=flat_data,
        raw_data=raw_data,
        source_path=flat_json_path,
    )
    profile = DeterministicStructuralProfiler().profile(bundle)
    client = _make_client(
        fixture_json_path=fixture_json_path,
        api_key=llm_api_key,
        base_url=llm_base_url,
        model=llm_model,
    )
    actual = LLMDocumentUnderstanding(client).understand(bundle, profile)
    return actual, expected


def _build_expected(
    *,
    expected_kind: str,
    document_id: str,
    flat_json_path: str,
    raw_json_path: str,
):
    if expected_kind != "none":
        raise ValueError("Document-specific expected builders have been removed.")
    return None, _load_json(flat_json_path), _load_json(raw_json_path)


def _load_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _make_client(
    *,
    fixture_json_path: str | None,
    api_key: str | None,
    base_url: str,
    model: str,
):
    if fixture_json_path:
        fixture = json.loads(Path(fixture_json_path).read_text(encoding="utf-8"))
        return FixtureUnderstandingClient(fixture)

    dotenv = _read_dotenv()
    key = api_key if api_key is not None else os.getenv(
        "LLM_API_KEY",
        dotenv.get("LLM_API_KEY", ""),
    )
    if not key:
        raise SystemExit("LLM_API_KEY is not configured. Use --fixture-json for tests.")

    return LLMClient(
        api_key=key,
        base_url=os.getenv("LLM_BASE_URL", dotenv.get("LLM_BASE_URL", base_url)),
        model=os.getenv("LLM_MODEL", dotenv.get("LLM_MODEL", model)),
        max_tokens=8000,
    )


if __name__ == "__main__":
    main()
