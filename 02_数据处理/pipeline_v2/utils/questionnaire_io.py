from __future__ import annotations

from pathlib import Path
from typing import Any
import json

import yaml

from legacy.atomic_checklist_exporter import AtomicChecklistExporter


def write_questionnaire_files(
    criteria_bank: dict[str, Any],
    output_dir: str | Path,
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    questionnaire = AtomicChecklistExporter().build(criteria_bank)

    yaml_path = out / "questionnaire.yaml"
    json_path = out / "questionnaire.json"

    yaml_path.write_text(
        yaml.dump(
            questionnaire,
            allow_unicode=True,
            default_flow_style=False,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    json_path.write_text(
        json.dumps(questionnaire, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return yaml_path, json_path


def write_questionnaire_from_criteria_bank_file(
    criteria_bank_path: str | Path,
    output_dir: str | Path,
) -> tuple[Path, Path]:
    criteria_bank = yaml.safe_load(Path(criteria_bank_path).read_text(encoding="utf-8"))
    return write_questionnaire_files(criteria_bank, output_dir)
