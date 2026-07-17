"""
tools/patch_gbt39116_flattened_leading_fragment_recovery.py
===============================================================
一次性补丁脚本：修复 flattened_tables_gbt39116.json 里另外7处
"单元格开头片段丢失"问题——跟 patch_gbt39116_flattened_page14_recovery.py
修的那两个截断单元格是同一签名（pipeline 文本恰好从 golden 文本中间
开始），但根因不同：这7处的丢字发生在 MinerU 自己产出的 HTML 里
（不是展平工具的问题，也不是"整页表格缺失"）。

根因定位：GBT39116 的"表5"跨了3个物理页（第12/13/14页，第13/14页
标题都是"表5（续）"），MinerU 把跨页续接的表格内容合并成了一个
HTML table 块，合并时系统性地丢失了"生产作业"/"设备管理"两个
子域在物理第13页开头的部分单元格前缀（如"a）应通过信息技术手段，
将工艺文件下发到生产单元"被截成"应基于信息技术手段..."，丢了
"a）应通过信息技术手段，将工艺文件下发到生产单元；b）"这一段）。
"能源管理"子域（source_page=15）的二级列也是同一签名（丢开头
"a）应通过信息技术手"，还丢了结尾"果进行节能改造"）。

已用 PDF 物理第13页、第15页的页面渲染图逐字核对，转录结果与
canonical_source_model_golden.json 对应 requirements 逐字一致——
证明 golden 本身没问题，问题只在这几个单元格的提取环节。

只替换下面列出的具体单元格（子域名 + 列索引），其余单元格/子域
不受影响。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# (source_page, 子域名, 列索引) -> 核实过的完整文本
# 列索引：0=能力子域, 1=一级, 2=二级, 3=三级, 4=四级, 5=五级
RECOVERED_CELLS: dict[tuple[int, str, int], str] = {
    (13, "生产作业", 2): (
        "a）应通过信息技术手段，将工艺文件下发到生产单元；"
        "b）应基于信息技术手段，实现生产过程关键物料、设备、人员等的数据采集，"
        "并上传到信息系统；c）应在关键工序采用数字化质量检测设备，实现产品质量"
        "检测和分析；d）应通过信息系统记录生产过程产品信息，"
        "每个批次实现生产过程追溯"
    ),
    (13, "生产作业", 3): (
        "a）应根据生产作业计划，自动将工艺文件下发到各生产单元；"
        "b）应实现对生产作业计划、生产资源、质量信息等关键数据的动态监测；"
        "c）应通过数字化检验设备及系统的集成，实现关键工序质量在线检测和在线"
        "分析，自动对检验结果判断和报警，实现检测数据共享，并建立产品质量问题"
        "知识库；d）应实现生产过程中原材料、半成品、产成品等质量信息可追溯"
    ),
    (13, "生产作业", 4): (
        "a）应根据生产作业计划，自动将生产程序、运行参数或生产指令下发到"
        "数字化设备；b）应构建模型实现生产作业数据的在线分析，优化生产工艺"
        "参数、设备参数、生产资源配置等；c）应基于在线监测的质量数据，建立"
        "质量数据算法模型预测生产过程异常，并实时预警；d）应实时采集产品原料、"
        "生产过程、客户使用的质量信息，实现产品质量的精准追溯，并通过数据分析"
        "和知识库的运用，进行产品的缺陷分析，提出改善方案"
    ),
    (13, "设备管理", 1): (
        "a）应通过人工或手持仪器开展设备点巡检，并依据人工经验实现检修维护"
        "过程管理和故障处理"
    ),
    (13, "设备管理", 2): (
        "a）应通过信息技术手段制定设备维护计划，实现对设备设施维护保养的"
        "预警；b）应通过设备状态检测结果，合理调整设备维护计划；"
        "c）应采用设备管理系统实现设备点巡检、维护保养等状态和过程管理"
    ),
    (13, "设备管理", 3): (
        "a）应实现设备关键运行参数数据的实时采集、故障分析和远程诊断；"
        "示例：如温度、电压、电流等。b）应依据设备关键运行参数等，实现设备"
        "综合效率(OEE)统计；c）应建立设备故障知识库，并与设备管理系统集成；"
        "d）应依据设备运行状态，自动生成检修工单，实现基于设备运行状态的"
        "检修维护闭环管理"
    ),
    (15, "能源管理", 2): (
        "a）应通过信息技术手段，对主要能源的产生、消耗点开展数据采集和计量；"
        "b）应建立水电气等重点能源消耗的动态监控和计量；"
        "c）应实现重点高能耗设备、系统等的动态运行监控；"
        "d）应对有节能优化需求的设备开展实时计量，并基于计量结果进行节能改造"
    ),
}

VERIFICATION_NOTE = (
    "PDF 物理页面渲染图逐字核对（表5跨页续表，MinerU 合并跨页表格时"
    "丢失了该单元格开头片段）；与 canonical_source_model_golden.json 对应"
    "requirement 逐字一致，证明 golden 本身无误，问题只在提取环节。"
)


def apply_fix(flat_path: Path) -> dict[str, Any]:
    data = json.loads(flat_path.read_text(encoding="utf-8"))

    patched: list[str] = []
    missing: list[str] = []

    # 按 source_page 分组，逐张表按行名匹配，避免同页多表时误改
    for (page, subdomain, col), text in RECOVERED_CELLS.items():
        target_entry = None
        target_row = None
        for entry in data:
            if entry.get("source_page") != page:
                continue
            for row in entry.get("grid_data", []):
                if row and row[0] == subdomain:
                    target_entry = entry
                    target_row = row
                    break
            if target_row is not None:
                break

        key_label = f"page={page} {subdomain} col={col}"
        if target_row is None or col >= len(target_row):
            missing.append(key_label)
            continue

        target_row[col] = text
        patched.append(key_label)
        target_entry.setdefault("verification_notes", []).append(VERIFICATION_NOTE)

    if not patched:
        return {"patched": False, "reason": "no target cells found", "missing": missing}

    flat_path.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
    return {"patched": True, "patched_cells": patched, "missing": missing}


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("flat_json_path")
    args = parser.parse_args()

    report = apply_fix(Path(args.flat_json_path))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["patched"] and not report.get("missing") else 1


if __name__ == "__main__":
    raise SystemExit(main())
