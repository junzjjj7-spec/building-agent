"""
builders/stage_first_hierarchy_builder.py
==========================================
StageFirstHierarchyBuilder

从 AnnotatedContentBlock[] 构建 StageFirstHierarchySection。
结构：MaturityStage → EvaluationDomain → EvaluationSubdomain → RequirementClause

关键约束
--------
- 节点 ID 使用 stage_code 作为上下文，防止跨等级同名合并
- original_text 不得为空
- 每条 RequirementText 保留完整 source_refs
"""

from __future__ import annotations

import logging
from collections import defaultdict

from contracts import (
    AnnotatedContentBlock,
    StageFirstHierarchySection, MaturityStageEntry,
    EvaluationDomain, EvaluationSubdomain, RequirementClause,
    RequirementText, SourceRef, SourceRefType, SectionType,
)
from utils.stable_id import stage_id, domain_id, subdomain_id, requirement_id

logger = logging.getLogger(__name__)

def _derive_stage_order(stage_code: str, level_order: dict[str, int]) -> int:
    """从等级编码推导排序序号。优先用 level_order 映射，回退到解析编码中的数字后缀。"""
    if stage_code in level_order:
        return level_order[stage_code]
    # 回退：从 "level_3" 提取 3，从 "normative" 尝试 level_order 中的 name 匹配
    import re
    m = re.search(r"(\d+)$", stage_code)
    if m:
        return int(m.group(1))
    return 99


class StageFirstHierarchyBuilder:
    """
    从标注后的正文块构建 StageFirstHierarchySection。

    Parameters
    ----------
    document_id : 文档 ID
    section_id  : section 标识，如 "stage_requirements"
    """

    def __init__(self, document_id: str, section_id: str):
        self._doc_id = document_id
        self._section_id = section_id

    def build(
        self, annotated_blocks: list[AnnotatedContentBlock]
    ) -> StageFirstHierarchySection:
        """
        按 stage_code → domain → subdomain → clause 聚合。
        """
        # 只处理有成熟度等级上下文的条款块
        clause_blocks = [
            b for b in annotated_blocks
            if b.block_type == "requirement_clause"
            and b.maturity_stage_code
            and b.evaluation_domain
            and b.text
        ]

        if not clause_blocks:
            logger.warning(
                "[StageFirstHierarchyBuilder] %s: 无有效条款块，返回空 section",
                self._doc_id,
            )
            return StageFirstHierarchySection(
                section_id=self._section_id,
                stages=[],
            )

        # 按 (stage_code, stage_name) 分组
        stage_map: dict[str, dict] = {}  # stage_code → {name, domains}
        for b in clause_blocks:
            sc = b.maturity_stage_code
            if sc not in stage_map:
                stage_map[sc] = {
                    "name": b.maturity_stage,
                    "code": sc,
                    "order": _derive_stage_order(sc, {}),
                    "domains": {},
                }
            stage_entry = stage_map[sc]

            # 按 evaluation_domain 分组
            dom = b.evaluation_domain
            if dom not in stage_entry["domains"]:
                stage_entry["domains"][dom] = {"subdomains": {}}

            # 按 evaluation_subdomain 分组
            sub = b.evaluation_subdomain or "_default"
            dom_entry = stage_entry["domains"][dom]
            if sub not in dom_entry["subdomains"]:
                dom_entry["subdomains"][sub] = []

            dom_entry["subdomains"][sub].append(b)

        # 转换为数据结构
        stages: list[MaturityStageEntry] = []
        for sc, se in sorted(stage_map.items(), key=lambda x: x[1]["order"]):
            domains: list[EvaluationDomain] = []

            for dom_name, de in se["domains"].items():
                subdomains: list[EvaluationSubdomain] = []

                for sub_name, blocks in de["subdomains"].items():
                    real_sub = sub_name if sub_name != "_default" else ""
                    # 取第一个块的章节编号作为 source_clause
                    source_clause = blocks[0].heading_number if blocks else ""

                    sub_nid = subdomain_id(
                        self._doc_id, sc, dom_name, real_sub or dom_name, source_clause
                    )

                    requirements: list[RequirementClause] = []
                    for b in blocks:
                        req_text = RequirementText(
                            requirement_id=b.node_id,
                            original_text=b.text,
                            normalized_text=b.text.strip(),
                            source_refs=[SourceRef(
                                source_type=SourceRefType.MINERU_CONTENT,
                                block_id=b.block_id,
                                page=b.page,
                                heading_path=b.heading_path,
                                clause=b.clause_label,
                            )],
                            clause_label=b.clause_label,
                            extraction_confidence=b.annotation_confidence,
                        )
                        requirements.append(RequirementClause(
                            node_id=b.node_id,
                            clause_label=b.clause_label,
                            requirement=req_text,
                        ))

                    subdomains.append(EvaluationSubdomain(
                        node_id=sub_nid,
                        name=real_sub or dom_name,
                        normalized_name=(real_sub or dom_name).strip(),
                        source_clause=source_clause,
                        requirements=requirements,
                        source_refs=[],
                    ))

                dom_nid = domain_id(self._doc_id, sc, dom_name)
                domains.append(EvaluationDomain(
                    node_id=dom_nid,
                    name=dom_name,
                    normalized_name=dom_name.strip(),
                    subdomains=subdomains,
                ))

            stg_nid = stage_id(self._doc_id, sc)
            stages.append(MaturityStageEntry(
                node_id=stg_nid,
                stage_name=se["name"],
                stage_code=sc,
                stage_order=se["order"],
                evaluation_domains=domains,
            ))

        return StageFirstHierarchySection(
            section_id=self._section_id,
            stages=stages,
        )



