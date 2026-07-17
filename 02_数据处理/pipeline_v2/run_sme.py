"""
一键运行：SME_2024 中小企业评测指标完整 Pipeline

用法：
    python run_sme.py              # fixture 模式（不调 LLM，秒级完成）
    python run_sme.py --llm        # 真实 LLM 模式（需要 API Key）
    python run_sme.py --doc GBT43439_2023  # 跑其他文档
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

# 确保能从 pipeline_v2 目录导入
sys.path.insert(0, str(Path(__file__).parent))

from pipeline import Pipeline, PipelineConfig

# ── 配置 ──────────────────────────────────────────
ROOT = Path(__file__).parent.parent.parent  # pdf和知识图谱/
# ── 文档注册表 ────────────────────────────────────
DOCUMENTS = {
    "SME_2024": {
        "flat": ROOT / "02_数据处理/中小企业数字化水平评测指标（2024年版）数据/flattened_tables_generated1.json",
        "raw": ROOT / "01_数据准备/中小企业数字化水平评测指标（2024年版）/test_content_list_v2.json",
    },
    "GBT43439_2023": {
        "flat": ROOT / "02_数据处理/GBT+43439-2023数据/flattened_tables_gbt43439.json",
        "raw": None,  # 用 glob 找
        "raw_glob": "01_数据准备/GBT+43439-2023/**/*content_list_v2.json",
    },
    "GBT36073_2025": {
        "flat": ROOT / "02_数据处理/GBT+36073-2025数据/flattened_tables_gbt36073.json",
        "raw_glob": "01_数据准备/GBT+36073-2025/**/*content_list_v2.json",
    },
    "GBT39116_2020": {
        "flat": ROOT / "02_数据处理/GBT+39116-2020数据/flattened_tables_gbt39116.json",
        "raw_glob": "01_数据准备/GBT+39116-2020/**/*content_list_v2.json",
    },
    "GBT45988_2025": {
        "flat": ROOT / "02_数据处理/GBT+45988-2025数据/flattened_tables_gbt45988.json",
        "raw_glob": "01_数据准备/GBT+45988-2025/**/*content_list_v2.json",
    },
    "TAIITRE_10004_2023": {
        "flat": ROOT / "02_数据处理/TAIITRE+10004-2023数据/flattened_tables_taiitre10004.json",
        "raw_glob": "01_数据准备/TAIITRE+10004-2023/**/*content_list_v2.json",
    },
}


def _find_raw(doc: dict) -> str:
    """找到 raw JSON 路径"""
    if doc.get("raw"):
        return str(doc["raw"])
    # 用 glob 找
    matches = list(ROOT.glob(doc["raw_glob"]))
    if not matches:
        raise FileNotFoundError(f"找不到 raw JSON: {doc['raw_glob']}")
    return str(matches[0])


def _load_env():
    """从 .env 加载 API Key"""
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


def main():
    parser = argparse.ArgumentParser(description="运行 Pipeline")
    parser.add_argument("--doc", default="SME_2024", help="文档 ID")
    parser.add_argument("--llm", action="store_true", help="使用真实 LLM（默认 fixture 模式）")
    parser.add_argument("--output", default="output_myrun", help="输出目录")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    _load_env()

    doc = DOCUMENTS.get(args.doc)
    if not doc:
        print(f"未知文档: {args.doc}")
        print(f"可用: {list(DOCUMENTS.keys())}")
        sys.exit(1)

    flat_path = str(doc["flat"])
    raw_path = doc.get("raw")
    if raw_path is None:
        raw_path = _find_raw(doc)
    raw_path = str(raw_path)

    print(f"文档: {args.doc}")
    print(f"flat: {flat_path}")
    print(f"raw:  {raw_path}")
    print(f"模式: {'LLM' if args.llm else 'Fixture（不调LLM）'}")
    print(f"输出: {args.output}")

    if not Path(flat_path).exists():
        print(f"X flat JSON 不存在: {flat_path}")
        sys.exit(1)
    if not Path(raw_path).exists():
        print(f"X raw JSON 不存在: {raw_path}")
        sys.exit(1)

    if not args.quiet:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    # ── fixture 模式：复用已保存的 document_understanding.json ──
    fixture = None
    stage1_mode = "llm" if args.llm else "fixture"
    if not args.llm:
        fixture_dir = Path("output_all") / args.doc
        fixture_path = fixture_dir / "document_understanding.json"
        if fixture_path.exists():
            with open(fixture_path, "r", encoding="utf-8") as f:
                fixture = json.load(f)
            print(f"[fixture] 复用: {fixture_path}")
        else:
            print(f"[warning] 无 fixture 可用 ({fixture_path})，改用 LLM 模式")
            stage1_mode = "llm"

    config = PipelineConfig(
        document_id=args.doc,
        flat_json_path=flat_path,
        raw_json_path=raw_path,
        output_dir=args.output,
        stage1_mode=stage1_mode,
        stage6_mode="rule",
    )
    pipeline = Pipeline(config)
    result = pipeline.run(stage1_fixture=fixture)

    # ── 结果 ──
    print()
    print("=" * 60)
    print(f"==> 成功" if result.success else f"==> 失败")
    if result.errors:
        for e in result.errors:
            print(f"  错误: {e}")
    print(f"  Sections: {result.section_count}")
    print(f"  Requirements: {result.requirement_count}")
    print(f"  Validation: {result.validation_status}")
    print(f"  产出文件: {len(result.output_files)} 个")
    print(f"  输出目录: {Path(args.output).resolve()}")


if __name__ == "__main__":
    main()
