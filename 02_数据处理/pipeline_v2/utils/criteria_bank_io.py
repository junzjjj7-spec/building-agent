from __future__ import annotations

from pathlib import Path
from typing import Any
import os

import yaml

from stages.stage5_criteria_bank_builder import CriteriaBankBuilder
from stages.stage5_normalizer import CriteriaNormalizer, normalize_criteria_bank
from utils.llm_client import LLMClient


def _find_project_dotenv() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        dotenv = parent / ".env"
        if dotenv.exists():
            return dotenv
    return None


def _read_dotenv() -> dict[str, str]:
    dotenv = _find_project_dotenv()
    if dotenv is None:
        return {}

    values: dict[str, str] = {}
    for line in dotenv.read_text(encoding="utf-8-sig").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def write_criteria_bank_yaml(
    model: Any,
    output_dir: str | Path,
    normalizer: CriteriaNormalizer | None = None,
) -> Path:
    path = Path(output_dir) / "criteria_bank.yaml"
    criteria_bank = CriteriaBankBuilder().build(model)
    if normalizer is None:
        normalizer = CriteriaNormalizer(llm_client=None, enabled=False)
    criteria_bank = normalize_criteria_bank(criteria_bank, normalizer)
    with open(path, "w", encoding="utf-8") as file:
        yaml.dump(
            criteria_bank,
            file,
            allow_unicode=True,
            default_flow_style=False,
            sort_keys=False,
        )
    return path


def make_criteria_normalizer(
    api_key: str | None = None,
    base_url: str = "https://api.deepseek.com/v1",
    model: str = "deepseek-chat",
    max_items: int | None = None,
    force: bool = False,
) -> CriteriaNormalizer:
    dotenv = _read_dotenv()
    key = api_key if api_key is not None else os.getenv("LLM_API_KEY", dotenv.get("LLM_API_KEY", ""))
    base_url = os.getenv("LLM_BASE_URL", dotenv.get("LLM_BASE_URL", base_url))
    model = os.getenv("LLM_MODEL", dotenv.get("LLM_MODEL", model))
    if not key:
        return CriteriaNormalizer(
            llm_client=None,
            enabled=False,
            max_items=max_items,
            force=force,
        )

    return CriteriaNormalizer(
        llm_client=LLMClient(
            api_key=key,
            base_url=base_url,
            model=model,
        ),
        enabled=True,
        max_items=max_items,
        force=force,
    )


def normalize_criteria_bank_file(
    criteria_bank_path: str | Path,
    output_path: str | Path,
    normalizer: CriteriaNormalizer,
) -> Path:
    source = Path(criteria_bank_path)
    target = Path(output_path)
    criteria_bank = yaml.safe_load(source.read_text(encoding="utf-8"))
    normalized = normalize_criteria_bank(criteria_bank, normalizer)

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        yaml.dump(
            normalized,
            allow_unicode=True,
            default_flow_style=False,
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return target
