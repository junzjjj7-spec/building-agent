from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.criteria_bank_io import make_criteria_normalizer, normalize_criteria_bank_file


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Normalize an existing criteria_bank.yaml with the Stage 5.5 LLM normalizer."
    )
    parser.add_argument("--criteria-bank", required=True)
    parser.add_argument(
        "--output",
        default="",
        help="Output YAML path. Defaults to criteria_bank_normalized_sample.yaml next to the source file.",
    )
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--force",
        action="store_true",
        help="Rewrite criteria that already have normalized_text.",
    )
    parser.add_argument("--llm-api-key", default=None)
    parser.add_argument("--llm-base-url", default="https://api.deepseek.com/v1")
    parser.add_argument("--llm-model", default="deepseek-chat")
    args = parser.parse_args()

    source = Path(args.criteria_bank)
    output = (
        Path(args.output)
        if args.output
        else source.with_name("criteria_bank_normalized_sample.yaml")
    )

    normalizer = make_criteria_normalizer(
        api_key=args.llm_api_key,
        base_url=args.llm_base_url,
        model=args.llm_model,
        max_items=args.limit,
        force=args.force,
    )
    result_path = normalize_criteria_bank_file(source, output, normalizer)
    print(f"Normalized criteria bank: {result_path}")


if __name__ == "__main__":
    main()
