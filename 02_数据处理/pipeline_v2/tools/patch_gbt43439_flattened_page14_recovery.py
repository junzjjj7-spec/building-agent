"""
tools/patch_gbt43439_flattened_page14_recovery.py
====================================================
一次性补丁脚本：修复 flattened_tables_gbt43439.json 里 source_page=14
（表4"数据的成熟度要求"，"业务数据化"/"数据管理"两个子域）的缺失数据。

根因：MinerU 在这一页原始 JSON 里没有产出任何 type=table 元素
（page_idx=13 只有 page_header/page_footer/page_number），PyMuPDF 页级
回退提取到的内容是编码错乱的乱码（html_table_flattener.py 修复后已
正确标记为 extraction_status=MISSING_TABLE, missing_reason=garbled_encoding）。
更早之前，曾有人手工插入一条 extraction_method=manual_visual_recovery
的条目试图补救，但内容本身是错的——"业务数据化"的内容被"数据业务化"
（另一个高度相似的子域名）的内容污染/重复。

本脚本用 PyMuPDF 直接渲染该 PDF 页（第14页，与 golden 里
domains/subdomains 的 source_ref.page 一致）为图片，由视觉能力逐字核对
转录。转录结果与 canonical_source_model_golden.json 里"业务数据化"/
"数据管理"两个子域的全部10条 requirements 逐字比对，完全一致——
证明 golden 本身没问题，纯粹是这份 flattened 表格数据的提取环节丢了。

grid_data 结构沿用同文档其余 T-表格的既有格式（表头行 + 等级行 +
按能力子域的数据行），供 pipeline_v2 Stage 1 的
level_requirement_matrix 语义识别复用既有逻辑，不需要改任何 pipeline 代码。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

EXPECTED_SOURCE_PAGE = 14

RECOVERED_GRID_DATA: list[list[str]] = [
    [
        "能力子域",
        "成熟度等级要求",
        "成熟度等级要求",
        "成熟度等级要求",
        "成熟度等级要求",
        "成熟度等级要求",
    ],
    ["能力子域", "一级", "二级", "三级", "四级", "五级"],
    [
        "业务数据化",
        "应以手工或信息技术手段等方式实现局部业务数据的记录",
        "a）应识别局部业务的转型需求，形成关键数据的需求清单；"
        "b）应根据需求实现关键数据的自动或半自动采集",
        "a）应实现业务数据的分类、封装；"
        "b）应支持业务数据的分析；"
        "c）应具备基于数据支撑的业务管理能力",
        "a）应识别业务模式的数据要素，建立业务数据模型；"
        "b）应支持业务数据的融合、互通；"
        "c）应具备基于数据支撑的业务融合能力",
        "a）应基于业务数据支撑组织的业务创新和转型；"
        "b）应具备基于数据自分析的业务自优化能力",
    ],
    [
        "数据管理",
        "a）应响应数字化需求，获取相关业务数据并提供数据接口；"
        "b）应在现有数据安全规范要求下使用数据",
        "a）应根据局部业务的数字化需求，定义数据管理制度和过程；"
        "b）应对局部业务所涉及的数据管理过程定义标准、规范和指南",
        "a）应建立组织内完备的数据管理体系，其要求应符合"
        "GB/T 36073—2018 中 7.1.4 c）、7.2.4 c）和 7.3.4 c）的规定；"
        "b）应建立数据管理平台，利用平台开展数据管理；"
        "c）应定义各管理域的考核指标，并开展管理域的评估",
        "a）应建立数据管理过程的考核评估模型；"
        "b）应基于模型对管理过程开展量化绩效评估，对管理过程进行迭代优化；"
        "c）应对各管理域的绩效指标进行统计分析",
        "a）应引导生态伙伴参与构建数据管理过程体系，覆盖生态业务，"
        "并与其他相关流程有效配合；"
        "b）应构建智能化的数据管理工具平台，支撑生态合作伙伴的融合数据管理",
    ],
]

VERIFICATION_NOTE = (
    "PDF 第14页（表4 数据的成熟度要求）页面渲染图逐字核对；"
    "转录结果与 canonical_source_model_golden.json 中"
    "业务数据化/数据管理两个子域的全部10条 requirements 逐字一致，"
    "证明 golden 本身无误，问题只在 flattened_tables 的提取环节。"
)


def apply_fix(flat_path: Path) -> dict[str, Any]:
    data = json.loads(flat_path.read_text(encoding="utf-8"))

    target_idx = None
    for idx, entry in enumerate(data):
        if (
            entry.get("source_page") == EXPECTED_SOURCE_PAGE
            and entry.get("extraction_status") == "MISSING_TABLE"
        ):
            target_idx = idx
            break

    if target_idx is None:
        return {"patched": False, "reason": "no MISSING_TABLE entry at source_page=14 found"}

    entry = data[target_idx]
    entry["grid_data"] = RECOVERED_GRID_DATA
    entry["extraction_method"] = "llm_vision_transcribed"
    entry["verification_note"] = VERIFICATION_NOTE
    entry.pop("extraction_status", None)
    entry.pop("missing_reason", None)
    entry.pop("raw_grid_data", None)

    flat_path.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
    return {"patched": True, "index": target_idx}


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("flat_json_path")
    args = parser.parse_args()

    report = apply_fix(Path(args.flat_json_path))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["patched"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
