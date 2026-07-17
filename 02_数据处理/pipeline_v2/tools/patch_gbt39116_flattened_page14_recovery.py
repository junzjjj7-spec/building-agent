"""
tools/patch_gbt39116_flattened_page14_recovery.py
====================================================
一次性补丁脚本：修复 flattened_tables_gbt39116.json 里
"仓储配送"/"安全环保"两个子域三级（col3）要求文本被截断的问题，
并把编码错乱的 PyMuPDF 回退条目标记为 MISSING_TABLE。

根因：GBT39116 的表5在 PDF 第13页排不下，续接到第14页
（页面标题"表5（续）"）。MinerU 对第13页表格的 HTML 提取里，
"仓储配送"/"安全环保"两个子域的三级列文本被截断——
仓储配送：开头丢了"a）应基于仓储管理系统与制造"，结尾丢了
"动报警，避免冒罐事故发生"；安全环保：开头丢了"a）应建立安全
培训、风险管理"。这两处截断此前一直隐藏在"该文档OCR损失"的
笼统结论下，未被单独诊断出来。

第14页本身有一条 type=table 元素（html 为空），html_table_flattener.py
的元素级 PyMuPDF 回退对它提取失败产出乱码（extraction_method=
pymupdf_fallback，grid_data 含 C0/C1 控制字符乱码，与 GBT43439
page 14 的失败模式相同）。

第14页渲染图核实："表5（续）"是整表重印（不是只接续缺失部分），
两个子域的全部5级内容都完整可读，与 canonical_source_model_golden.json
里对应的 requirements 逐字比对一致（含"示例：""适用时"等原文措辞和
编号顺序）——证明 golden 本身没问题，纯粹是这两个单元格的
flattened 提取环节丢字。

修复分两步：
1. 把第13页表格（index 6）里这两个单元格的三级列文本，替换成第14页
   验证过的完整文本（其余列/其余子域不动）。
2. 把第14页那条乱码 pymupdf_fallback 条目标记为 MISSING_TABLE
   （它本身没有被用来提供数据，只是记录这次自动提取失败）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SOURCE_PAGE_WITH_TRUNCATED_CELLS = 13
SOURCE_PAGE_GARBLED_FALLBACK = 14

RECOVERED_LEVEL3_TEXT = {
    "仓储配送": (
        "a）应基于仓储管理系统与制造执行系统集成，依据实际生产作业计划实现半自动或"
        "自动出入库管理；b）应采用射频遥控数据终端、声控或按灯拣货等手段进行入库和"
        "拣货；c）应通过配送设备和信息系统集成，实现关键件及时配送；示例：如AGV、桁车、"
        "手持终端等。d）适用时，应基于工业无线网，通过无线传感器，将罐区相关信息自动"
        "采集至罐区管理系统，对储罐状态进行实时监测，储罐状态异常时可自动报警，"
        "避免冒罐事故发生"
    ),
    "安全环保": (
        "a）应建立安全培训、风险管理等知识库；在现场作业端应用定位跟踪等方法，"
        "强化现场安全管控；b）应实现从清洁生产到末端治理的全过程环保数据的采集，"
        "实时监控及报警，并开展可视化分析；c）应建立应急指挥中心，基于应急预案库"
        "自动给出管理建议，缩短突发事件应急响应时间"
    ),
}

VERIFICATION_NOTE = (
    "PDF 第14页（表5 续，仓储配送/安全环保三级列完整重印）页面渲染图逐字核对；"
    "与 canonical_source_model_golden.json 对应 requirements 逐字一致，"
    "证明 golden 本身无误，问题只在第13页表格三级列的提取环节。"
)


def apply_fix(flat_path: Path) -> dict[str, Any]:
    data = json.loads(flat_path.read_text(encoding="utf-8"))

    truncated_idx = None
    garbled_idx = None
    for idx, entry in enumerate(data):
        if entry.get("source_page") == SOURCE_PAGE_WITH_TRUNCATED_CELLS and any(
            row and row[0] in RECOVERED_LEVEL3_TEXT for row in entry.get("grid_data", [])
        ):
            truncated_idx = idx
        if (
            entry.get("source_page") == SOURCE_PAGE_GARBLED_FALLBACK
            and entry.get("extraction_method") == "pymupdf_fallback"
            and entry.get("extraction_status") != "MISSING_TABLE"
        ):
            garbled_idx = idx

    if truncated_idx is None:
        return {"patched": False, "reason": "no source_page=13 table with 仓储配送/安全环保 rows found"}

    patched_cells: list[str] = []
    header_row = data[truncated_idx]["grid_data"][0]
    if header_row[3] not in ("三级",):
        return {"patched": False, "reason": f"unexpected header at col3: {header_row[3]!r}"}

    for row in data[truncated_idx]["grid_data"]:
        if row and row[0] in RECOVERED_LEVEL3_TEXT:
            row[3] = RECOVERED_LEVEL3_TEXT[row[0]]
            patched_cells.append(row[0])

    data[truncated_idx].setdefault("verification_notes", []).append(VERIFICATION_NOTE)

    if garbled_idx is not None:
        garbled_entry = data[garbled_idx]
        garbled_entry["extraction_status"] = "MISSING_TABLE"
        garbled_entry["missing_reason"] = "garbled_encoding"
        garbled_entry["raw_grid_data"] = garbled_entry["grid_data"]
        garbled_entry["grid_data"] = []
        garbled_entry["superseded_note"] = (
            "本条目对应第14页（表5续）内容乱码提取失败；真实内容已通过 "
            "patch_gbt39116_flattened_page14_recovery.py 直接补入第13页表格"
            "（index=%d）仓储配送/安全环保的三级列，此处不再需要单独数据。" % truncated_idx
        )

    flat_path.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
    return {
        "patched": True,
        "truncated_table_index": truncated_idx,
        "patched_cells": patched_cells,
        "garbled_entry_marked": garbled_idx is not None,
    }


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
