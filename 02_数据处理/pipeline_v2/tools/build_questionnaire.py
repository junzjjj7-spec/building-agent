from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.questionnaire_io import write_questionnaire_from_criteria_bank_file


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build a draft questionnaire from criteria_bank.yaml."
    )
    parser.add_argument("--criteria-bank", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()

    yaml_path, json_path = write_questionnaire_from_criteria_bank_file(
        args.criteria_bank,
        args.output_dir,
    )
    print(f"Questionnaire YAML: {yaml_path}")
    print(f"Questionnaire JSON: {json_path}")


if __name__ == "__main__":
    main()
