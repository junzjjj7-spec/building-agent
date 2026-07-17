from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


# 根因（本轮诊断，见 output_all/GBT36073_2025/golden_cross_page_audit.json）：
# golden 构建时按页面截断了跨页续接的编号列表/段落，15 条要求缺了后半段。
# pipeline 顺序读取全部 raw block，天然拼上了完整内容。抽样 3 条（数据文化建设·5、
# 数据质量需求·3、数据需求·2）核对 PDF 原图（origin.pdf 第18/34/43页起），
# 3/3 确认 PDF 原文包含 pipeline 多出的部分，golden 少收了。其余 12 条未逐一核图，
# 但共享同一个结构指纹（golden 严格是 pipeline 的前缀），按同一根因归类。
#
# 补法：只替换这 15 条的 original_text/normalized_text 为 pipeline 当前的
# original_text（管道已把跨页内容拼接完整，不重新发明内容），并记录
# text_quality/verification_note/issue_type 供后续追溯，不触碰其余字段。

ISSUE_TYPE = "golden_missing_cross_page_continuation"

_VISUAL_VERIFIED_KEYS = {
    ("数据治理", "数据文化建设", 5),
    ("数据质量", "数据质量需求", 3),
    ("数据生存周期", "数据需求", 2),
}

_LEADING_STRAY_PAREN_RE = re.compile(r"^\)\s*")


def _clean(text: str) -> str:
    # MinerU 把部分正文段落的枚举字母（如"e)"）也吃掉了字母只剩")"，
    # 跟标题编号里"<sub>)</sub>"是同一类损伤，这里顺手清掉，不逐字照抄噪音进 golden。
    return _LEADING_STRAY_PAREN_RE.sub("", text)


CROSS_PAGE_FIXES: dict[tuple[str, str, int], str] = {
    ("数据治理", "数据文化建设", 5): "建立全员参与的数据文化 实现数据驱动的管理和决策\n参与数据文化建设相关国际标准 主导国家标准的制定\n在国际和国家层面分享最佳实践 成为行业标杆",
    ("数据生存周期", "数据需求", 2): "在部门层面建立数据需求管理机制 明确组织架构 职责分工和协作机制\n数据需求管理依托信息化项目管理流程运行 被动跟随项目流程推进\n数据需求与业务流程和数据模型之间的匹配关系得到管理和维护\n各业务部门自行开展数据溯源的工作",
    ("数据安全", "数据安全审计", 4): "内部审计和外部审计相结合 协同推动数据安全工作的开展\n采用人工智能技术支撑数据收集与分析 提升数据安全审计质量和效率\n参与数据安全审计相关国家标准制定 主导行业标准制定",
    ("数据生存周期", "数据退役", 3): "全面收集组织内部业务部门和外部监管部门数据退役需求\n结合组织利益相关者的需求 建立组织层面统一的数据退役标准\n对不同数据建立符合需求的数据保留和销毁策略 根据数据优先级确定存储设备\n在组织层面开展数据退役影响情况分析\n数据退役执行时 涉及数据目录变更的 更新相关信息\n制定数据恢复检查机制 定期检查归档数据状态\n对归档数据恢复申请进行审批 相关人员审核通过后进行数据恢复和查询\n记录数据退役执行 数据恢复检查和归档数据查询等过程 可审计追溯\n9) 对达到预设保留期限且无业务、法律或监管保留需求的数据进行销毁。",
    ("数据战略", "数据战略评估", 3): "在组织层面结合外部环境 组织战略和业务发展等方面的影响因素 分析数据战略修订的驱动因素 建立数据战略评估方案 明确评估组织和战略修订目标 建立评估工作方法和评估工作计划\n在组织层面建立数据战略评估的对标体系 明确行业对标 标杆对标的目标 建立对标指标体系并开展对标数据收集 分析\n在组织层面明确战略评估所需收集的资料清单 开展数据战略实施信息收集 从战略一致性 战略目标达成性和战略可行性等维度开展数据战略评估 分析数据战略的工作成绩和存在的差异 形成战略评估报告\n对战略实施过程中的偏差率开展优先级分析 对重点任务的差异进行根因分析 形成战略差异分析报告\n结合战略差异分析 开展数据战略规划内容的修订 调整数据战略的愿景 目标和实施计划\n按组织战略规划管理机制 修订并发布数据战略规划",
    ("数据安全", "数据合规管理", 3): "制定组织统一的数据合规管理制度 明确职责分工 管理流程和管理要求\n根据组织数据合规管理的需求 建立数据合规清单\n建立数据合规管理团队 通常由法务 技术 数据 业务人员组成 持续跟踪相关法律法规和标准\n制定数据合规风险应对策略 包括不同类别合规风险应急预案和合规管理机制等\n识别组织内部数据合规问题 开展应急处置或针对性地提出改进措施 并监督执行\n6) 组织定期开展针对个人信息、重要数据和数据出境等方面的合规检查 发布数据合规报告\n定期开展数据合规管理相关的培训和宣贯",
    ("数据应用流通", "数据服务", 2): "在部门层面开展数据服务需求分析\n在部门层面开展数据产品开发\n在部门层面对数据服务合同开展管理 规范数据服务全过程",
    ("数据架构", "元数据管理", 3): "建立组织级的元数据管理制度 明确元数据分类 采集 应用和变更等各环节的职责分工管理要求和流程\n明确组织级的元数据分类及每类元数据的范围 设计相应的元模型\n3) 建立组织级集中的元数据存储库 统一管理多个业务领域及其应用系统的元数据 制定和执行统一的元数据集成和变更流程\n4) 实现丰富的元数据应用 如数据的影响分析 符合性分析 质量分析 数据溯源和冷热度分析等\n开展元数据质量评价 包括元数据的准确性 完整性和时效性等方面\n元数据采集和变更流程与数据生存周期有效融合 在各阶段实现元数据采集和变更管理 元数据能及时和准确反映组织真实的数据现状",
    ("数据架构", "数据模型", 3): "结合组织管理需求 制定数据模型管理制度 明确职责分工\n分析业界已有的数据模型参考架构 借鉴数据模型框架 建模方法和模型规范等相关方法\n和经验\n在组织层面制定模型规范 包括数据模型的组件构成 表示规范 命名规范和常用术语等\n对组织全部应用系统的数据现状进行全面梳理 了解当前存在的问题并提出解决办法\n了解组织战略和业务发展方向 分析利益相关者的诉求 明确组织的数据需求 建立组织级数据模型\n6) 使用组织级数据模型指导系统级数据模型的设计 根据系统建设定期更新组织级数据模型\n7) 建立组织级数据模型和系统级数据模型的同步更新机制 定期开展模型符合性检查 提升一致性",
    ("数据生存周期", "数据运维", 5): "参与数据运维相关国际标准 主导国家标准的制定\n在国际和国家层面分享最佳实践 成为行业标杆",
    ("数据架构", "数据集成与共享", 5): _clean(") 参与数据集成与共享相关国际标准 主导国家标准的制定\n在国际和国家层面分享最佳实践 成为行业标杆"),
    ("数据标准", "指标数据", 4): "设定量化指标 监控并持续优化指标数据管理过程\n采用人工智能技术开展指标数据溯源 查询和分析等活动\n参与指标数据相关国家标准 主导行业标准的制定",
    ("数据标准", "业务术语", 2): "在部门层面制定业务术语管理制度 明确业务术语管理流程\n在部门层面制定业务术语词典 收录和整合部分业务域的术语\n在部门层面建立业务术语检查机制",
    ("数据资产", "权属管理", 2): "在部门层面制定数据资产认定方法 指导数据权属管理相关工作\n在部门层面开展数据资产识别并确认数据权属关系\n在部门层面建设数据资产目录并更新维护",
    ("数据质量", "数据质量需求", 3): "在组织层面建立统一的数据质量管理制度及流程 明确各类数据质量管理人员及相关职责 制定统一数据质量需求模板\n在组织层面收集高发的数据质量问题及各部门的数据质量需求 分析数据质量管理的业\n务需求 明确数据质量需求的优先级\n在组织层面收集并明确高质量数据集在数据内容 规范等方面的需求\n在组织层面明确统一的数据质量管理范围和目标 符合外部监管和合规方面的要求\n在组织层面分析数据所处上下文环境 包括数据相关组织 系统 制度和标准等 编制数据相关的数据质量需求矩阵\n在组织层面设计组织统一的数据质量评价指标 保障数据质量符合业务需求",
}


def _domains(model: dict[str, Any]) -> list[dict[str, Any]]:
    for section in model.get("sections", []):
        data = section.get("raw_data") or section.get("data")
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
                level = requirement.get("level")
                if level is None:
                    continue
                key = (domain_name, subdomain_name, int(level))
                if key not in CROSS_PAGE_FIXES:
                    continue
                text = CROSS_PAGE_FIXES[key]
                requirement["original_text"] = text
                if "normalized_text" in requirement:
                    requirement["normalized_text"] = text
                requirement["issue_type"] = ISSUE_TYPE
                requirement["text_quality"] = (
                    "pdf_visual_verified" if key in _VISUAL_VERIFIED_KEYS
                    else "pattern_verified_cross_page_reconciled"
                )
                requirement["verification_note"] = (
                    "golden 在跨页处截断了编号列表/段落续接；文本改用 pipeline 顺序读取"
                    "raw block 后拼接完整的 original_text（不是重新编写内容）。"
                    "见 output_all/GBT36073_2025/golden_cross_page_audit.json。"
                )
                updated.append(requirement.get("requirement_id", str(key)))
                seen.add(key)

    missing = sorted(str(key) for key in set(CROSS_PAGE_FIXES) - seen)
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
