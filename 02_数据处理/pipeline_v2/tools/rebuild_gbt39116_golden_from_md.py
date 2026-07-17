from __future__ import annotations

import argparse
import json
from pathlib import Path

from audit_gbt39116_golden import _source_requirements


def rebuild(md_path: Path, golden_path: Path) -> dict:
    source = _source_requirements(md_path)
    model = json.loads(golden_path.read_text(encoding="utf-8-sig"))
    updated = []
    missing = []
    for section in model.get("sections", []):
        data = section.get("data") or {}
        for domain in data.get("domains", []):
            for subdomain in domain.get("subdomains", []):
                name = subdomain.get("name")
                source_levels = source.get(name)
                if not source_levels:
                    missing.append(name)
                    continue
                for req in subdomain.get("requirements", []):
                    level = int(req.get("level"))
                    if level not in source_levels:
                        missing.append(f"{name}:{level}")
                        continue
                    text = source_levels[level]
                    req["original_text"] = text
                    if "normalized_text" in req:
                        req["normalized_text"] = text
                    req["text_quality"] = "source_table_verified"
                    updated.append(req.get("requirement_id"))
    golden_path.write_text(json.dumps(model, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"updated": len(updated), "missing": missing}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("md_path")
    parser.add_argument("golden_path")
    args = parser.parse_args()
    report = rebuild(Path(args.md_path), Path(args.golden_path))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not report["missing"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
