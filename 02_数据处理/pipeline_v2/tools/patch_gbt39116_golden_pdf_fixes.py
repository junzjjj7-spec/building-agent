from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


PDF_VERIFIED_FIXES = {
    ("生产", "生产作业", 1): "a) 应制定生产作业相关规范，并有效执行；b) 应记录关键工序的生产过程信息",
    ("生产", "生产作业", 2): "a) 应通过信息技术手段，将工艺文件下发到生产单元；b) 应基于信息技术手段，实现生产过程关键物料、设备、人员等的数据采集，并上传到信息系统；c) 应在关键工序采用数字化质量检测设备，实现产品质量检测和分析；d) 应通过信息系统记录生产过程产品信息，每个批次实现生产过程追溯",
    ("生产", "生产作业", 3): "a) 应根据生产作业计划，自动将工艺文件下发到各生产单元；b) 应实现对生产作业计划、生产资源、质量信息等关键数据的动态监测；c) 应通过数字化检验设备及系统的集成，实现关键工序质量在线检测和在线分析，自动对检验结果判断和报警，实现检测数据共享，并建立产品质量问题知识库；d) 应实现生产过程中原材料、半成品、产成品等质量信息可追溯",
    ("生产", "生产作业", 4): "a) 应根据生产作业计划，自动将生产程序、运行参数或生产指令下发到数字化设备；b) 应构建模型实现生产作业数据的在线分析，优化生产工艺参数、设备参数、生产资源配置等；c) 应基于在线监测的质量数据，建立质量数据算法模型预测生产过程异常，并实时预警；d) 应实时采集产品原料、生产过程、客户使用的质量信息，实现产品质量的精准追溯，并通过数据分析和知识库的运用，进行产品的缺陷分析，提出改善方案",
    ("生产", "设备管理", 1): "a) 应通过人工或手持仪器开展设备点巡检，并依据人工经验实现检修维护过程管理和故障处理",
    ("生产", "设备管理", 2): "a) 应通过信息技术手段制定设备维护计划，实现对设备设施维护保养的预警；b) 应通过设备状态检测结果，合理调整设备维护计划；c) 应采用设备管理系统实现设备点巡检、维护保养等状态和过程管理",
    ("生产", "设备管理", 3): "a) 应实现设备关键运行参数数据的实时采集、故障分析和远程诊断；示例：如温度、电压、电流等。 b) 应依据设备关键运行参数等，实现设备综合效率(OEE)统计；c) 应建立设备故障知识库，并与设备管理系统集成；d) 应依据设备运行状态，自动生成检修工单，实现基于设备运行状态的检修维护闭环管理",
    ("生产", "设备管理", 4): "a) 应基于设备运行模型和设备故障知识库，自动给出预测性维护解决方案；b) 应基于设备综合效率的分析，自动驱动工艺优化和生产作业计划优化",
    ("生产", "仓储配送", 3): "a) 应基于仓储管理系统与制造执行系统集成，依据实际生产作业计划实现半自动或自动出入库管理；b) 应采用射频遥控数据终端、声控或按灯拣货等手段进行入库和拣货；c) 应通过配送设备和信息系统集成，实现关键件及时配送；示例：如AGV、桁车、手持终端等。 d) 适用时，应基于工业无线网，通过无线传感器，将罐区相关信息自动采集至罐区管理系统，对储罐状态进行实时监测，储罐状态异常时可自动报警，避免冒罐事故发生",
    ("生产", "仓储配送", 4): "a) 应通过数字化仓储设备、配送设备与信息系统集成，依据实际生产状态实时拉动物料配送；b) 应建立仓储模型和配送模型，实现库存和路径的优化；c) 适用时，应根据储罐状态实时数据进行趋势预测，结合知识库自动给出纠正和预防措施",
    ("生产", "安全环保", 3): "a) 应建立安全培训、风险管理等知识库；在现场作业端应用定位跟踪等方法，强化现场安全管控；b) 应实现从清洁生产到末端治理的全过程环保数据的采集，实时监控及报警，并开展可视化分析；c) 应建立应急指挥中心，基于应急预案库自动给出管理建议，缩短突发事件应急响应时间",
    ("生产", "能源管理", 2): "a) 应通过信息技术手段，对主要能源的产生、消耗点开展数据采集和计量；b) 应建立水电气等重点能源消耗的动态监控和计量；c) 应实现重点高能耗设备、系统等的动态运行监控；d) 应对有节能优化需求的设备开展实时计量，并基于计量结果进行节能改造",
    ("物流", "物流", 2): "a) 应通过运输管理系统实现订单、运输计划、运力资源、调度等的管理；b) 应通过电话、短信等形式反馈运输配送关键节点信息给管理人员",
    ("物流", "物流", 3): "a) 应通过仓储(罐区)管理系统和运输管理系统的集成，整合出库和运输过程；b) 应实现运输配送关键节点信息跟踪，并通过信息系统将信息反馈给客户；c) 应通过运输管理系统，实现拼单、拆单等功能",
    ("物流", "物流", 4): "a) 应实现生产、仓储配送(管道运输)、运输管理多系统的集成优化；b) 应实现运输配送全过程信息跟踪，对轨迹异常进行报警；c) 应基于模型，实现装载能力优化以及运输配送线路优化",
}


def _domains(model: dict[str, Any]) -> list[dict[str, Any]]:
    for section in model.get("sections", []):
        data = section.get("data")
        if isinstance(data, dict) and isinstance(data.get("domains"), list):
            return data["domains"]
    return []


def apply_fixes(golden_path: Path) -> dict[str, Any]:
    model = json.loads(golden_path.read_text(encoding="utf-8-sig"))
    updated: list[str] = []
    seen: set[tuple[str, str, int]] = set()

    for domain in _domains(model):
        domain_name = domain.get("name")
        for subdomain in domain.get("subdomains", []):
            subdomain_name = subdomain.get("name")
            for requirement in subdomain.get("requirements", []):
                key = (domain_name, subdomain_name, int(requirement.get("level")))
                if key not in PDF_VERIFIED_FIXES:
                    continue
                text = PDF_VERIFIED_FIXES[key]
                requirement["original_text"] = text
                if "normalized_text" in requirement:
                    requirement["normalized_text"] = text
                requirement["text_quality"] = "pdf_visual_verified"
                requirement["verification_note"] = "Corrected from PDF page image; source markdown OCR had truncated or misordered table-cell text."
                updated.append(requirement.get("requirement_id", f"{key}"))
                seen.add(key)

    missing = sorted((str(key) for key in set(PDF_VERIFIED_FIXES) - seen))
    if missing:
        return {"updated": len(updated), "missing": missing}

    golden_path.write_text(json.dumps(model, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"updated": len(updated), "missing": []}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("golden_path")
    args = parser.parse_args()
    report = apply_fixes(Path(args.golden_path))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not report["missing"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
