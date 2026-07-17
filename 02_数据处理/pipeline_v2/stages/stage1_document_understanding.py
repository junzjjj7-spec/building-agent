"""
stages/stage1_document_understanding.py
=========================================
Stage 1：LLMDocumentUnderstanding

输入：RawDocumentBundle + StructuralProfile
输出：DocumentUnderstanding

职责
----
- 构造裁剪后的表格证据包（表头 + caption + 章节路径 + 2-5 代表行）
- 调用 LLM 判断 document_class / model_structures / scoring
- 为每张表输出 semantic_role + NormalizationPlan
- 为正文输出 section_build_plan

LLM 约束
--------
- LLM 只在 Stage 0 给出的结构约束内做语义判断
- 输出必须是枚举值内的值（document_class / semantic_role 等）
- 不得自行发明新枚举值
- 不得修改 grid_data
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from dataclasses import asdict
from typing import Any

from contracts import (
    RawDocumentBundle, RawTable, StructuralProfile, TableStructuralProfile,
    DocumentUnderstanding, DocumentClass, ModelStructureType,
    ModelStructureEntry, ScoringDeclaration, ScoringAvailability,
    SemanticRole, NormalizationPlan, TableSemanticAssignment,
    SectionBuildPlan,
)
from utils.text_signals import is_garbled_name

logger = logging.getLogger(__name__)

# ── 枚举值列表（写入 prompt，约束 LLM 输出）──────────────────────────────────

_DOCUMENT_CLASS_VALUES = [e.value for e in DocumentClass]
_MODEL_STRUCTURE_VALUES = [e.value for e in ModelStructureType]
_SEMANTIC_ROLE_VALUES = [e.value for e in SemanticRole]
_SCORING_AVAIL_VALUES = [e.value for e in ScoringAvailability]

_NORMALIZER_MAP = {
    SemanticRole.MATURITY_COORDINATE_TABLE: "CoordinateTableNormalizer",
    SemanticRole.LEVEL_REQUIREMENT_MATRIX:  "LevelMatrixNormalizer",
    SemanticRole.WEIGHTED_INDICATOR_TABLE:  "WeightedIndicatorNormalizer",
    SemanticRole.QUESTION_OPTION_TABLE:     "QuestionOptionNormalizer",
    SemanticRole.SCORING_RULE_TABLE:        "PassthroughNormalizer",
    SemanticRole.PROCESS_DESCRIPTION_TABLE: "PassthroughNormalizer",
    SemanticRole.REFERENCE_LOOKUP_TABLE:    "PassthroughNormalizer",
    SemanticRole.SKIP:                      "PassthroughNormalizer",
    SemanticRole.UNKNOWN:                   "PassthroughNormalizer",
}

class LLMDocumentUnderstanding:
    """
    Stage 1 实现。

    Parameters
    ----------
    llm_client : 实现 call(system_prompt, user_prompt) -> str 的客户端
                 可以是现有的 LLMClient，也可以是测试用的 FixtureClient
    """

    def __init__(self, llm_client):
        self._llm = llm_client

    def understand(
        self,
        bundle: RawDocumentBundle,
        profile: StructuralProfile,
    ) -> DocumentUnderstanding:

        evidence_pkg = self._build_evidence_package(bundle, profile)
        system_prompt = self._build_system_prompt()
        user_prompt = self._build_user_prompt(bundle, profile, evidence_pkg)

        raw_output = self._llm.call(system_prompt, user_prompt, expect_json=True)

        if hasattr(raw_output, "content"):
            raw_output = raw_output.content

        understanding = self._parse_output(raw_output, bundle, profile)

        logger.info(
            "[Stage1] %s → class=%s, structures=%s, tables=%d",
            bundle.document_id,
            understanding.document_class,
            [m.type for m in understanding.model_structures],
            len(understanding.table_assignments),
        )
        return understanding

    # ── 证据包构建 ────────────────────────────────────────────────────────────

    def _build_evidence_package(
        self,
        bundle: RawDocumentBundle,
        profile: StructuralProfile,
    ) -> list[dict]:
        """
        为每张表构建裁剪后的证据包。
        LLM 不接收完整 grid，只接收表头 + caption + 章节路径 + 最多5行代表行。
        """
        packages = []
        for table in bundle.flat_tables:
            tp = profile.get_table_profile(table.source_table_id)
            if not tp:
                continue

            grid = table.grid_data
            header_row = grid[0] if grid else []
            # 代表行：前2行 + 中间1行 + 末1行（去重，最多5行）
            data_rows = grid[1:] if len(grid) > 1 else []
            rep_indices = list({
                0,
                min(1, len(data_rows) - 1),
                len(data_rows) // 2,
                max(0, len(data_rows) - 1),
            })
            rep_rows = [data_rows[i] for i in sorted(rep_indices) if i < len(data_rows)]

            packages.append({
                "source_table_id": table.source_table_id,
                "source_page": table.source_page,
                "caption": table.caption,
                "section_path": table.section_path,
                "headers": [str(c).strip() for c in header_row],
                "representative_rows": [
                    [str(c).strip() for c in row] for row in rep_rows
                ],
                "structural_stats": {
                    "col_count": tp.col_count,
                    "row_count": tp.row_count,
                    "top_pattern": tp.top_pattern.value,
                    "top_pattern_confidence": tp.top_pattern_confidence,
                    "pattern_candidates": [
                        {"pattern": c.pattern.value, "confidence": c.confidence,
                         "evidence": c.evidence}
                        for c in tp.pattern_candidates[:3]
                    ],
                },
            })
        return packages

    # ── Prompt 构建 ───────────────────────────────────────────────────────────

    def _build_system_prompt(self) -> str:
        return f"""你是一个专业的标准文档结构分析专家。

你的任务是分析评估类标准文档的结构，判断其类型和每张表格的语义角色。

输出要求：
1. 严格输出 JSON，不要有任何 markdown 代码块包裹，不要有任何解释文字
2. 所有枚举字段必须使用下方列出的合法值，不得发明新值
3. 不得推断评分公式或权重（除非文档中明确给出）

关键判别规则：
- 如果表头包含“成熟度等级 / 水平档次 / 转型广度 / 转型深度 / 关键要求”等多维坐标列，
  每一行是一条成熟度定位记录，应使用 semantic_role=maturity_coordinate_table，
  并在 model_structures / section_build_plans 中包含 coordinate_records。
- 如果表格只有 2 列，且表头表达“能力域/能力子域”“一级维度/二级维度”等父子层级映射，
  应使用 semantic_role=reference_lookup_table；这类表提供后续等级矩阵表的父级维度。
- 如果表头第一列是能力域/能力子域/过程项，后续多列直接是一级、二级、三级等等级要求，
  才使用 semantic_role=level_requirement_matrix。
- 如果正文按成熟度等级组织条款，同时另有坐标记录表，应同时输出
  stage_first_hierarchy 和 coordinate_records 两种 model_structures。
- 如果正文按条款编号（如 4 / 5.1 / 5.2.3.2 / 8 / 9）逐条给出管理体系要求，
  条款内部**没有**成熟度等级维度（不是每条要求都拆成"1档/2档/…"或
  "规范级/场景级/…"多个等级各写一段，而是整条只对应一段要求文本），
  必须设 has_clause_body=true、clause_body_chapters 列出这些正文章节号
  （如 ["4","5","6","7","8","9"]），并在 model_structures /
  section_build_plans 中输出 management_requirements
  （section_id="management_requirements"，
  builder="ManagementRequirementsTextBuilder"）。
- 上面这种"条款正文"结构和"坐标记录表"结构可以同时出现在同一份文档里
  （例如正文第4~9章讲管理体系要求，附录另有成熟度坐标矩阵表）：两者是
  文档的两个不同区域，互不冲突，必须分别输出对应的 model_structures 和
  section_build_plans。不要因为文档里存在坐标矩阵表，就把正文条款也当成
  坐标记录处理，或者跳过 management_requirements 结构——每张表只能属于
  一种语义角色，正文条款不是表格，不能被归入任何 semantic_role。
- 如果文档明确给出成熟度等级名称（如 规范级、场景级、领域级、平台级、生态级），
  必须写入 level_labels，顺序按低到高排列。

合法的 document_class 值：
{json.dumps(_DOCUMENT_CLASS_VALUES, ensure_ascii=False)}

合法的 model_structure type 值：
{json.dumps(_MODEL_STRUCTURE_VALUES, ensure_ascii=False)}

合法的 semantic_role 值（每张表必须指定其中一个）：
{json.dumps(_SEMANTIC_ROLE_VALUES, ensure_ascii=False)}

合法的 scoring.availability 值：
{json.dumps(_SCORING_AVAIL_VALUES, ensure_ascii=False)}
"""

    def _build_user_prompt(
        self,
        bundle: RawDocumentBundle,
        profile: StructuralProfile,
        evidence_pkg: list[dict],
    ) -> str:
        meta = bundle.document_meta
        sig = profile.document_signals

        # 正文摘要（前500字）
        content_summary = "\n".join(
            f"[{'标题' if b.heading_level else '正文'}] {b.text[:120]}"
            for b in bundle.raw_content[:30]
            if b.text.strip()
        )

        prompt = f"""请分析以下文档并输出结构理解结果。

## 文档元信息
- document_id: {bundle.document_id}
- 标题: {meta.title}
- 标准编号: {meta.standard_number}
- 首页文字摘要:
{meta.first_page_text[:400]}

## 文档结构信号
- 含编号标题: {sig.has_numbered_headings}
- 含条款列表: {sig.has_clause_lists}
- 标题最大深度: {sig.heading_depth}
- 表格数量: {sig.table_count}
- 含档次/水平类词: {sig.has_maturity_tier_axis}
- 含权重百分比: {sig.has_weight_values}

## 正文内容摘要（前30条）
{content_summary}

## 表格证据包（共 {len(evidence_pkg)} 张表）
{json.dumps(evidence_pkg, ensure_ascii=False, indent=2)}

---

请输出以下 JSON 结构（严格遵守枚举约束）：

{{
  "document_class": "<合法值>",
  "model_structures": [
    {{
      "type": "<合法值>",
      "source_selectors": ["chapter:X"],
      "description": "简短说明"
    }}
  ],
  "scoring": {{
    "availability": "<合法值>",
    "method": "",
    "dependency": "",
    "prohibited_inference": ["domain_weights", "pass_thresholds"]
  }},
  "has_clause_body": true,
  "clause_body_chapters": ["5"],
  "level_labels": ["规范级", "场景级", "领域级", "平台级", "生态级"],
  "table_assignments": [
    {{
      "source_table_id": "<表ID>",
      "semantic_role": "<合法值>",
      "normalization_hints": {{
        "axis_group_id": null,
        "expected_axis_labels": [],
        "column_role_hints": {{}}
      }},
      "confidence": 0.95,
      "requires_review": false,
      "review_reason": ""
    }}
  ],
  "section_build_plans": [
    {{
      "section_id": "stage_requirements",
      "section_type": "<合法值>",
      "builder": "StageFirstHierarchyBuilder",
      "source_selectors": ["chapter:5"]
    }}
  ],
  "llm_reasoning_summary": "一句话说明判断依据"
}}
"""
        return prompt

    # ── 输出解析 ──────────────────────────────────────────────────────────────

    def _parse_output(
        self,
        raw_output: str,
        bundle: RawDocumentBundle,
        profile: StructuralProfile,
    ) -> DocumentUnderstanding:
        """解析 LLM JSON 输出，字段缺失时用安全默认值兜底。"""
        try:
            # 去除可能的 markdown 代码块
            clean = re.sub(r"```(?:json)?\s*|\s*```", "", raw_output).strip()
            data = json.loads(clean)
        except (json.JSONDecodeError, TypeError) as e:
            logger.error("[Stage1] JSON 解析失败: %s\n原始输出: %s", e, raw_output[:500])
            return self._fallback_understanding(bundle, profile)

        # document_class
        doc_class_str = data.get("document_class", DocumentClass.GENERIC_MATURITY.value)
        try:
            doc_class = DocumentClass(doc_class_str)
        except ValueError:
            logger.warning("[Stage1] 未知 document_class: %s，使用兜底值", doc_class_str)
            doc_class = DocumentClass.GENERIC_MATURITY

        # model_structures（平等并列）
        model_structures = []
        for ms in data.get("model_structures") or []:
            try:
                mtype = ModelStructureType(ms.get("type", ""))
                model_structures.append(ModelStructureEntry(
                    type=mtype,
                    source_selectors=ms.get("source_selectors") or [],
                    description=ms.get("description", ""),
                ))
            except ValueError:
                logger.warning("[Stage1] 未知 model_structure type: %s", ms.get("type"))

        # scoring
        scoring_data = data.get("scoring") or {}
        try:
            avail = ScoringAvailability(
                scoring_data.get("availability", ScoringAvailability.ABSENT.value)
            )
        except ValueError:
            avail = ScoringAvailability.ABSENT

        scoring = ScoringDeclaration(
            availability=avail,
            method=scoring_data.get("method", ""),
            dependency=scoring_data.get("dependency", ""),
            prohibited_inference=scoring_data.get("prohibited_inference") or [],
        )

        # table_assignments
        table_assignments = []
        existing_ids = {t.source_table_id for t in bundle.flat_tables}

        for ta in data.get("table_assignments") or []:
            src_id = ta.get("source_table_id", "")
            if src_id not in existing_ids:
                logger.warning("[Stage1] 未知 source_table_id: %s，跳过", src_id)
                continue

            role_str = ta.get("semantic_role", SemanticRole.UNKNOWN.value)
            try:
                role = SemanticRole(role_str)
            except ValueError:
                logger.warning("[Stage1] 未知 semantic_role: %s，设为 unknown", role_str)
                role = SemanticRole.UNKNOWN

            hints = ta.get("normalization_hints") or {}
            plan = NormalizationPlan(
                normalizer=_NORMALIZER_MAP.get(role, "PassthroughNormalizer"),
                axis_group_id=hints.get("axis_group_id"),
                expected_axis_labels=hints.get("expected_axis_labels") or [],
                allow_cross_fragment_learning=bool(
                    hints.get("allow_cross_fragment_learning", False)
                ),
                column_role_hints=hints.get("column_role_hints") or {},
            )

            table_assignments.append(TableSemanticAssignment(
                source_table_id=src_id,
                semantic_role=role,
                normalization_plan=plan,
                confidence=float(ta.get("confidence", 0.8)),
                requires_review=bool(ta.get("requires_review", False)),
                review_reason=ta.get("review_reason", ""),
            ))

        # 未被 LLM 分配的表设为 UNKNOWN
        assigned_ids = {ta.source_table_id for ta in table_assignments}
        for table in bundle.flat_tables:
            if table.source_table_id not in assigned_ids:
                logger.warning(
                    "[Stage1] 表 %s 未被 LLM 分配 semantic_role，设为 unknown",
                    table.source_table_id,
                )
                table_assignments.append(TableSemanticAssignment(
                    source_table_id=table.source_table_id,
                    semantic_role=SemanticRole.UNKNOWN,
                    normalization_plan=NormalizationPlan(
                        normalizer="PassthroughNormalizer",
                        axis_group_id=None,
                        expected_axis_labels=[],
                    ),
                    confidence=0.0,
                    requires_review=True,
                    review_reason="LLM 未分配",
                ))

        # section_build_plans
        section_plans = []
        for sp in data.get("section_build_plans") or []:
            try:
                stype = ModelStructureType(sp.get("section_type", ""))
            except ValueError:
                continue
            section_plans.append(SectionBuildPlan(
                section_id=sp.get("section_id", ""),
                section_type=stype,
                builder=sp.get("builder", ""),
                source_selectors=sp.get("source_selectors") or [],
            ))
        has_clause_body = bool(data.get("has_clause_body", False))
        model_structures, section_plans = self._remove_stage_first_without_clause_body(
            has_clause_body,
            model_structures,
            section_plans,
        )
        self._normalize_hierarchy_lookup_tables(bundle, table_assignments)
        self._normalize_weighted_indicator_tables(bundle, table_assignments)
        model_structures = self._normalize_model_structures(
            model_structures,
            table_assignments,
        )
        model_structures, section_plans = self._normalize_text_body_structures(
            bundle,
            model_structures,
            section_plans,
        )
        self._complete_missing_section_plans(model_structures, table_assignments, section_plans)

        # level_labels: 优先从等级矩阵表头推导，回退到 LLM 输出
        level_labels = (
            self._derive_level_labels_from_level_matrix_headers(bundle, table_assignments)
            or self._derive_level_labels_from_transform_plans(table_assignments)
            or data.get("level_labels")
            or []
        )
        level_order = self._build_level_order(level_labels)

        return DocumentUnderstanding(
            document_id=bundle.document_id,
            document_class=doc_class,
            model_structures=model_structures,
            scoring=scoring,
            has_clause_body=has_clause_body,
            clause_body_chapters=data.get("clause_body_chapters") or [],
            table_assignments=table_assignments,
            section_build_plans=section_plans,
            level_labels=level_labels,
            level_order=level_order,
            llm_reasoning_summary=data.get("llm_reasoning_summary", ""),
        )

    @staticmethod
    def _remove_stage_first_without_clause_body(
        has_clause_body: bool,
        model_structures: list[ModelStructureEntry],
        section_plans: list[SectionBuildPlan],
    ) -> tuple[list[ModelStructureEntry], list[SectionBuildPlan]]:
        if has_clause_body:
            return model_structures, section_plans
        return (
            [
                entry for entry in model_structures
                if entry.type != ModelStructureType.STAGE_FIRST_HIERARCHY
            ],
            [
                plan for plan in section_plans
                if plan.section_type != ModelStructureType.STAGE_FIRST_HIERARCHY
            ],
        )

    def _normalize_hierarchy_lookup_tables(
        self,
        bundle: RawDocumentBundle,
        table_assignments: list[TableSemanticAssignment],
    ) -> None:
        assignments_by_id = {
            assignment.source_table_id: assignment
            for assignment in table_assignments
        }
        found_existing = False
        for table in bundle.flat_tables:
            if not self._is_hierarchy_lookup_table(table.grid_data):
                continue
            found_existing = True
            assignment = assignments_by_id.get(table.source_table_id)
            if assignment is None:
                continue
            assignment.semantic_role = SemanticRole.REFERENCE_LOOKUP_TABLE
            assignment.normalization_plan.normalizer = _NORMALIZER_MAP[
                SemanticRole.REFERENCE_LOOKUP_TABLE
            ]
            assignment.normalization_plan.axis_group_id = None
            assignment.normalization_plan.expected_axis_labels = []
            assignment.normalization_plan.allow_cross_fragment_learning = False
            assignment.normalization_plan.column_role_hints = {}
            if assignment.review_reason:
                assignment.review_reason += "; "
            assignment.review_reason += "hierarchy_lookup_table_reclassified"

        # 只在文档没有自带干净的域→子域查找表时才用标题序列合成映射。
        # 已验证：当文档已有查找表（如 GBT43439）时，无条件重跑
        # synthesis 会用不可靠的标题追踪结果覆盖掉查找表本身正确的
        # 映射——GBT43439 全部 19 张矩阵表挤在同一个"6 能力域"标题下，
        # 没有逐域小标题可追踪，标题序列会把所有子域错误地并入
        # 字面标题文本"能力域"（外加尾部漂移到"评分方法"），而
        # _build_domain_map 按表处理顺序后写覆盖前写，合成表在
        # bundle.flat_tables 里排在查找表之后，会把查找表的正确
        # 映射整个覆盖掉。只有真的没有查找表（如 GBT39116，域名
        # 只存在于三级标题里）时，才需要靠标题序列合成。
        if not found_existing:
            self._synthesize_hierarchy_table(bundle, table_assignments, assignments_by_id)

    @staticmethod
    def _is_hierarchy_lookup_table(grid: list) -> bool:
        if len(grid) < 2 or not grid[0] or len(grid[0]) != 2:
            return False
        headers = [re.sub(r"\s+", "", str(cell or "")) for cell in grid[0]]
        parent_header, child_header = headers
        if not parent_header or not child_header:
            return False
        parent_tokens = ("能力域", "领域", "域", "一级维度", "一级指标", "一级分类")
        child_tokens = (
            "能力子域",
            "子域",
            "二级维度",
            "二级指标",
            "子类",
            "过程项",
        )
        return (
            any(token in parent_header for token in parent_tokens)
            and any(token in child_header for token in child_tokens)
        )

    def _normalize_weighted_indicator_tables(
        self,
        bundle: RawDocumentBundle,
        table_assignments: list[TableSemanticAssignment],
    ) -> None:
        """
        纠正被误判成 reference_lookup_table 的加权指标表。

        reference_lookup_table 在这个系统里结构上只能是2列（域→子域映射），
        _is_hierarchy_lookup_table 本身就把2列当硬门槛。如果 LLM 把一张列数
        明显更多的宽表也判成了 reference_lookup_table，这个判断在结构上就是
        自相矛盾的，不需要等 LLM 下次判得更准——列数就能确定性地证伪它。
        用首列（多行表头的行标签列）"一级指标/二级指标/三级指标/采集项"这类
        固定写法确认它属于加权指标表的多行表头格式，再强制改判。
        """
        by_id = {a.source_table_id: a for a in table_assignments}
        for table in bundle.flat_tables:
            grid = table.grid_data
            if not grid or not grid[0] or len(grid[0]) <= 2:
                continue
            assignment = by_id.get(table.source_table_id)
            if assignment is None or assignment.semantic_role != SemanticRole.REFERENCE_LOOKUP_TABLE:
                continue
            if not self._is_weighted_indicator_table(grid):
                continue
            assignment.semantic_role = SemanticRole.WEIGHTED_INDICATOR_TABLE
            assignment.normalization_plan.normalizer = _NORMALIZER_MAP[
                SemanticRole.WEIGHTED_INDICATOR_TABLE
            ]
            if assignment.review_reason:
                assignment.review_reason += "; "
            assignment.review_reason += "weighted_indicator_table_reclassified"

    @staticmethod
    def _is_weighted_indicator_table(grid: list) -> bool:
        row_labels = [
            re.sub(r"\s+", "", str(row[0] or "")) if row else ""
            for row in grid[:4]
        ]
        indicator_level_tokens = ("一级指标", "二级指标", "三级指标", "采集项")
        matched = sum(
            1 for label in row_labels
            if any(token in label for token in indicator_level_tokens)
        )
        return matched >= 2

    def _synthesize_hierarchy_table(
        self,
        bundle: RawDocumentBundle,
        table_assignments: list[TableSemanticAssignment],
        assignments_by_id: dict[str, TableSemanticAssignment],
    ) -> None:
        """从 raw.json 原始结构合成域→子域映射表。

        直接读取 raw.json（不通过 adapter 转换后的 raw_content），
        按文档原始顺序跟踪域标题，为每张等级矩阵表分配域名。
        这是通用规则：标题编号决定域归属，不依赖任何特定文档。
        """
        matrix_ids = {
            a.source_table_id
            for a in table_assignments
            if a.semantic_role == SemanticRole.LEVEL_REQUIREMENT_MATRIX
        }
        if not matrix_ids:
            return

        matrix_tables = [t for t in bundle.flat_tables if t.source_table_id in matrix_ids]
        if not matrix_tables:
            return

        if self._synthesize_capability_profile_hierarchy(bundle, table_assignments):
            return

        # 尝试从 bundle.source_path 推导 raw.json 路径
        raw_json_path = self._find_raw_json(bundle)
        if not raw_json_path:
            return

        try:
            raw_data = json.loads(Path(raw_json_path).read_text(encoding="utf-8"))
        except Exception:
            return

        # 遍历 raw.json 页面顺序，跟踪当前域。
        # raw_table_position 对每一张表都计数（不管是不是等级矩阵表、
        # 也不管此时有没有域名），这样它才能和 bundle.flat_tables 的
        # 原始出现顺序一一对应——flat.json 和 raw.json 里的表序都是
        # MinerU 按文档页面顺序抽取的，顺序一致但角色分类不同。
        # 之前用 enumerate(matrix_tables) 的下标去查 domain_per_table，
        # 但那个下标只数"被判为等级矩阵表"的表，一旦文档里在矩阵表之间
        # 夹了域映射表/评分方法表等其他表，两个序号就会错位。
        # 标题栈（复用 adapters/legacy_input_adapter.py
        # _compute_raw_table_section_paths 的同一套栈规则：遇到新标题时
        # 弹出所有深度 >= 新标题深度的栈帧，再压入新标题），而不是用单个
        # "current_domain" 变量覆盖式记录。
        #
        # 单变量在文档只有"域标题→表格"这一种简单相邻关系时看不出问题
        # （GBT39116 就是这种情况：域名标题和表格之间没有更深一层标题），
        # 但只要文档在域标题和表格之间插入了更深一层的子标题、且那个子
        # 标题的文字也恰好通过了 _try_extract_domain_name 的形态校验，
        # 单变量会被那个更深的子标题覆盖，并且这个"污染值"会一直带到下一个
        # 通过校验的标题为止——即使中途跳回到更浅的章节，只要新章节标题
        # 本身不够"像"域名（比如是通用词被 skip_words 挡掉），污染值也
        # 不会被清掉。栈能在遇到更浅标题时正确弹出所有更深的栈帧，天然
        # 避免跨章节的污染残留，对只有单层domain的文档结果完全一致。
        stack: list[tuple[int, str, str]] = []   # (depth, text, heading_number)
        raw_table_position = 0
        domain_by_table_position: dict[int, str] = {}

        for page in raw_data:
            if not isinstance(page, list):
                continue
            for item in page:
                if not isinstance(item, dict):
                    continue
                item_type = str(item.get("type", "")).lower()

                if item_type == "title":
                    text = self._extract_raw_text(item)
                    if not text:
                        continue
                    num = self._extract_raw_heading_number(item, text)
                    if not num:
                        # 没有章节编号的"标题"（常见于 MinerU 把表格标题
                        # 也标成 type=title，比如"表1 人员的成熟度要求"）
                        # 深度只能退化到 MinerU 的 level 字段，但那个字段
                        # 观察到几乎恒定不变、不能反映真实层级，会跟真正的
                        # 编号标题深度撞车，把它从栈里错误顶掉。反正
                        # _try_extract_domain_name 本身也要求有编号才会
                        # 返回非空值，这类标题永远产不出域名，不必让它参与
                        # 栈的进出。
                        continue
                    depth = num.count(".") + 1
                    stack = [entry for entry in stack if entry[0] < depth]
                    stack.append((depth, text, num))

                elif item_type == "table":
                    current_domain = ""
                    for _depth, text, num in reversed(stack):
                        domain = self._try_extract_domain_name(text, num)
                        if domain:
                            current_domain = domain
                            break
                    if current_domain:
                        domain_by_table_position[raw_table_position] = current_domain
                    raw_table_position += 1

        if not domain_by_table_position:
            return

        # 按 bundle.flat_tables 的原始出现顺序对齐 raw.json 表序号，
        # 只在对齐后是等级矩阵表的位置上取域名。
        mapping_rows = [["能力域", "能力子域"]]
        seen: set[tuple[str, str]] = set()

        for position, table in enumerate(bundle.flat_tables):
            if table.source_table_id not in matrix_ids:
                continue
            domain = domain_by_table_position.get(position, "")
            if not domain:
                continue
            grid = table.grid_data
            # 等级矩阵表至少是"子域名+N个等级"三列；被误判为
            # level_requirement_matrix 的两列表（如评分方法、等级判定
            # 区间表）不是真正的域矩阵，第一列不是子域名，跳过。
            if not grid or len(grid) < 2 or len(grid[0]) < 3:
                continue
            for row in grid[1:]:
                if not row:
                    continue
                subdomain = re.sub(r"\s+", "", str(row[0] or "")).strip()
                if not subdomain or len(subdomain) < 2:
                    continue
                if is_garbled_name(subdomain):
                    continue
                key = (domain, subdomain)
                if key not in seen:
                    seen.add(key)
                    mapping_rows.append([domain, subdomain])

        if len(mapping_rows) < 2:
            return

        synthetic_id = f"{bundle.document_id}_T_SYNTH_HIERARCHY"
        # 如果 SYNTH 表已存在，追加行而不是重复创建
        existing_synth = next(
            (t for t in bundle.flat_tables if t.source_table_id == synthetic_id), None
        )
        if existing_synth is not None:
            existing_rows = existing_synth.grid_data
            existing_pairs = {tuple(r[:2]) for r in existing_rows[1:]}
            for row in mapping_rows[1:]:
                key = tuple(row[:2])
                if key not in existing_pairs:
                    existing_rows.append(row)
            if synthetic_id not in [a.source_table_id for a in table_assignments]:
                table_assignments.append(TableSemanticAssignment(
                    source_table_id=synthetic_id,
                    semantic_role=SemanticRole.REFERENCE_LOOKUP_TABLE,
                    normalization_plan=NormalizationPlan(
                        normalizer="PassthroughNormalizer",
                        axis_group_id=None,
                        expected_axis_labels=[],
                    ),
                    confidence=1.0,
                    requires_review=False,
                    review_reason="synthesized_from_raw_json_titles",
                ))
        else:
            bundle.flat_tables.append(RawTable(
                source_table_id=synthetic_id,
                grid_data=mapping_rows,
                source_page=0,
                caption="synthesized_hierarchy_mapping",
            ))
            table_assignments.append(TableSemanticAssignment(
                source_table_id=synthetic_id,
                semantic_role=SemanticRole.REFERENCE_LOOKUP_TABLE,
                normalization_plan=NormalizationPlan(
                    normalizer="PassthroughNormalizer",
                    axis_group_id=None,
                    expected_axis_labels=[],
                ),
                confidence=1.0,
                requires_review=False,
                review_reason="synthesized_from_raw_json_titles",
            ))

    @staticmethod
    def _synthesize_capability_profile_hierarchy(
        bundle: RawDocumentBundle,
        table_assignments: list[TableSemanticAssignment],
    ) -> bool:
        mapping_rows = [["能力域", "能力子域"]]
        seen: set[str] = set()
        for assignment in table_assignments:
            if assignment.semantic_role != SemanticRole.LEVEL_REQUIREMENT_MATRIX:
                continue
            hints = assignment.normalization_plan.column_role_hints
            if hints.get("__table_transform") != "capability_profile_to_level_matrix":
                continue
            domain_name = str(hints.get("__domain_name", "")).strip()
            if not domain_name or domain_name in seen:
                continue
            seen.add(domain_name)
            mapping_rows.append([domain_name, domain_name])

        if len(mapping_rows) < 2:
            return False

        synthetic_id = f"{bundle.document_id}_T_SYNTH_HIERARCHY"
        bundle.flat_tables.append(RawTable(
            source_table_id=synthetic_id,
            grid_data=mapping_rows,
            source_page=0,
            caption="synthesized_capability_profile_hierarchy_mapping",
        ))
        table_assignments.append(TableSemanticAssignment(
            source_table_id=synthetic_id,
            semantic_role=SemanticRole.REFERENCE_LOOKUP_TABLE,
            normalization_plan=NormalizationPlan(
                normalizer="PassthroughNormalizer",
                axis_group_id=None,
                expected_axis_labels=[],
            ),
            confidence=1.0,
            requires_review=False,
            review_reason="synthesized_from_capability_profile_domain_names",
        ))
        return True

    @staticmethod
    def _find_raw_json(bundle: RawDocumentBundle) -> str:
        """从 bundle 获取 raw.json 路径。"""
        path = getattr(bundle, "raw_json_path", "") or ""
        if path:
            return str(Path(path))
        # 回退：从 source_path 搜索
        source = getattr(bundle, "source_path", "") or ""
        start = Path(source).parent if source else Path.cwd()
        for base in [start] + list(start.parents)[:5]:
            for pat in ["*content_list*.json"]:
                for f in base.rglob(pat):
                    return str(f)
        return ""

    @staticmethod
    def _extract_raw_text(item: dict) -> str:
        """从 raw.json 条目提取文本内容。"""
        content = item.get("content", {})
        if isinstance(content, str):
            return content.strip()
        if not isinstance(content, dict):
            return ""
        for key in ("title_content", "text", "paragraph_content"):
            parts = content.get(key)
            if isinstance(parts, list):
                text = "".join(
                    p.get("content", "") if isinstance(p, dict) else str(p or "")
                    for p in parts
                )
                if text.strip():
                    return text.strip()
            elif isinstance(parts, str):
                if parts.strip():
                    return parts.strip()
        return ""

    @staticmethod
    def _extract_raw_heading_number(item: dict, text: str) -> str:
        """从 raw.json 标题条目提取章节编号（如 '7.2'）。"""
        m = re.match(r"^([0-9]+(?:\.[0-9]+)*)\.?\s*", text)
        return m.group(1) if m else ""

    @staticmethod
    def _try_extract_domain_name(text: str, heading_number: str) -> str:
        """从标题文本提取能力域名称。支持一级/二级/三级编号。"""
        num = str(heading_number or "").strip()
        if not num:
            return ""
        text = re.sub(r"\s+", " ", str(text or "")).strip()
        cleaned = re.sub(
            r"^[0-9]+(?:\.[0-9]+)*\.?\s*",
            "",
            text,
        ).strip()
        if not cleaned or len(cleaned) < 2 or len(cleaned) > 15:
            return ""
        skip_words = {"概述", "范围", "术语", "定义", "缩略语", "附录", "参考文献", "通则"}
        if cleaned in skip_words:
            return ""
        return cleaned

    @staticmethod
    def _find_domain_for_table(
        table: RawTable,
        domain_headings: list[tuple[int, int, str]],
        content_indices_by_page: dict[int, int],
    ) -> str:
        """找到表格对应的能力域：取表格所在页之前最近的标题。"""
        table_page = getattr(table, "source_page", 0)
        # 找到表格对应 raw_content 的大致位置
        table_content_idx = content_indices_by_page.get(table_page, 0)
        # 取该位置之前最近的 domain heading
        best = ""
        for idx, level, name in domain_headings:
            if idx <= table_content_idx:
                best = name
            else:
                break
        return best

    def _normalize_text_body_structures(
        self,
        bundle: RawDocumentBundle,
        model_structures: list[ModelStructureEntry],
        section_plans: list[SectionBuildPlan],
    ) -> tuple[list[ModelStructureEntry], list[SectionBuildPlan]]:
        if not self._has_ability_level_standard_sections(bundle):
            return model_structures, section_plans

        return (
            [
                ModelStructureEntry(
                    type=ModelStructureType.PROCESS_ITEM_LIST,
                    source_selectors=["raw_content"],
                    description="Process item criteria inferred from ability-level standard sections.",
                )
            ],
            [
                SectionBuildPlan(
                    section_id="process_items",
                    section_type=ModelStructureType.PROCESS_ITEM_LIST,
                    builder="CRITERIA_TEXT",
                    source_selectors=["raw_content"],
                )
            ],
        )

    @staticmethod
    def _has_ability_level_standard_sections(bundle: RawDocumentBundle) -> bool:
        return any(
            "能力等级标准" in block.text
            or "ability level standard" in block.text.lower()
            for block in bundle.raw_content
        )

    def _complete_missing_section_plans(
        self,
        model_structures: list[ModelStructureEntry],
        table_assignments: list[TableSemanticAssignment],
        section_plans: list[SectionBuildPlan],
    ) -> None:
        """Fill deterministic section plans implied by valid LLM enum choices."""
        structure_types = {entry.type for entry in model_structures}
        # 按 section_type 去重，不按 section_id 字符串——LLM 有时会自己发明一个
        # section_id（如 "coordinate_records"）来装同一种 section_type，如果只用
        # 固定的 "maturity_coordinates" 字符串判断"是否已存在"，会认不出 LLM 起的
        # 那个别名，导致同一种坐标记录 section 被重复构建两次（GBT45988/TAIITRE
        # 均出现过这个问题，产生完全相同的坐标 ID 集合，触发 DUPLICATE_COORDINATE_ID）。
        existing_plan_types = {plan.section_type for plan in section_plans}

        coordinate_tables = [
            assignment.source_table_id
            for assignment in table_assignments
            if assignment.semantic_role == SemanticRole.MATURITY_COORDINATE_TABLE
        ]
        if (
            coordinate_tables
            and ModelStructureType.COORDINATE_RECORDS in structure_types
            and ModelStructureType.COORDINATE_RECORDS not in existing_plan_types
        ):
            section_plans.append(SectionBuildPlan(
                section_id="maturity_coordinates",
                section_type=ModelStructureType.COORDINATE_RECORDS,
                builder="CoordinateRecordsBuilder",
                source_selectors=[f"table:{table_id}" for table_id in coordinate_tables],
            ))

        has_domain_mapping = any(
            assignment.semantic_role == SemanticRole.REFERENCE_LOOKUP_TABLE
            for assignment in table_assignments
        )
        has_level_matrix = any(
            assignment.semantic_role == SemanticRole.LEVEL_REQUIREMENT_MATRIX
            for assignment in table_assignments
        )
        has_weighted_indicator = any(
            assignment.semantic_role == SemanticRole.WEIGHTED_INDICATOR_TABLE
            for assignment in table_assignments
        )
        has_question_option = any(
            assignment.semantic_role == SemanticRole.QUESTION_OPTION_TABLE
            for assignment in table_assignments
        )
        structure_types = {entry.type for entry in model_structures}
        if (
            has_domain_mapping
            and has_level_matrix
            and ModelStructureType.SCENARIO_MATRIX not in structure_types
        ):
            section_plans[:] = [
                plan for plan in section_plans
                if plan.section_type != ModelStructureType.STAGE_FIRST_HIERARCHY
                and plan.section_type != ModelStructureType.COORDINATE_RECORDS
            ]
            has_domain_first_plan = any(
                plan.section_type == ModelStructureType.DOMAIN_FIRST_HIERARCHY
                for plan in section_plans
            )
            if not has_domain_first_plan:
                section_plans.append(SectionBuildPlan(
                    section_id="maturity_requirements",
                    section_type=ModelStructureType.DOMAIN_FIRST_HIERARCHY,
                    builder="DomainFirstHierarchyBuilder",
                    source_selectors=["tables"],
                ))

        # 场景矩阵：model_structures 里有但 section_plans 里没有时自动补
        existing_plan_types = {plan.section_type for plan in section_plans}
        if (
            ModelStructureType.SCENARIO_MATRIX in structure_types
            and ModelStructureType.SCENARIO_MATRIX not in existing_plan_types
        ):
            section_plans.append(SectionBuildPlan(
                section_id="scenario_requirements",
                section_type=ModelStructureType.SCENARIO_MATRIX,
                builder="ScenarioMatrixBuilder",
                source_selectors=["tables"],
            ))

        # 加权指标树：model_structures 里有但 section_plans 里没有时自动补
        if (
            ModelStructureType.WEIGHTED_INDICATOR_TREE in structure_types
            and ModelStructureType.WEIGHTED_INDICATOR_TREE not in existing_plan_types
        ):
            section_plans.append(SectionBuildPlan(
                section_id="indicator_requirements",
                section_type=ModelStructureType.WEIGHTED_INDICATOR_TREE,
                builder="WeightedIndicatorBuilder",
                source_selectors=["tables"],
            ))

        # 评分等级阈值表：这是表级语义角色（scoring_rule_table），不是 LLM
        # 输出的文档级 model_structure（LLM 提示词里没有这个概念，不会主动
        # 声明），所以直接按 table_assignments 里是否出现这个角色来判断，
        # 不依赖 structure_types。
        existing_plan_types = {plan.section_type for plan in section_plans}
        has_scoring_rule_table = any(
            assignment.semantic_role == SemanticRole.SCORING_RULE_TABLE
            for assignment in table_assignments
        )
        if (
            has_scoring_rule_table
            and ModelStructureType.GRADING_RULE_TABLE not in existing_plan_types
        ):
            section_plans.append(SectionBuildPlan(
                section_id="grading_rules",
                section_type=ModelStructureType.GRADING_RULE_TABLE,
                builder="GradingRuleBuilder",
                source_selectors=["tables"],
            ))

    def _normalize_model_structures(
        self,
        model_structures: list[ModelStructureEntry],
        table_assignments: list[TableSemanticAssignment],
    ) -> list[ModelStructureEntry]:
        existing_types = {entry.type for entry in model_structures}
        if ModelStructureType.SCENARIO_MATRIX in existing_types:
            return model_structures
        if self._has_domain_first_level_matrices(table_assignments):
            return [
                ModelStructureEntry(
                    type=ModelStructureType.DOMAIN_FIRST_HIERARCHY,
                    source_selectors=["tables"],
                    description="Domain-first hierarchy inferred from lookup table and level matrices.",
                )
            ]
        return model_structures

    @staticmethod
    def _has_domain_first_level_matrices(
        table_assignments: list[TableSemanticAssignment],
    ) -> bool:
        has_domain_mapping = any(
            assignment.semantic_role == SemanticRole.REFERENCE_LOOKUP_TABLE
            for assignment in table_assignments
        )
        has_level_matrix = any(
            assignment.semantic_role == SemanticRole.LEVEL_REQUIREMENT_MATRIX
            for assignment in table_assignments
        )
        return has_domain_mapping and has_level_matrix

    def _derive_level_labels_from_level_matrix_headers(
        self,
        bundle: RawDocumentBundle,
        table_assignments: list[TableSemanticAssignment],
    ) -> list[str]:
        matrix_ids = {
            assignment.source_table_id
            for assignment in table_assignments
            if assignment.semantic_role == SemanticRole.LEVEL_REQUIREMENT_MATRIX
        }
        for table in bundle.flat_tables:
            if table.source_table_id not in matrix_ids or not table.grid_data:
                continue
            labels = [
                str(cell).strip()
                for cell in table.grid_data[0][1:]
                if self._is_level_label(str(cell).strip())
            ]
            if len(labels) >= 2:
                return labels
        return []

    @staticmethod
    def _derive_level_labels_from_transform_plans(
        table_assignments: list[TableSemanticAssignment],
    ) -> list[str]:
        for assignment in table_assignments:
            if assignment.semantic_role != SemanticRole.LEVEL_REQUIREMENT_MATRIX:
                continue
            if assignment.normalization_plan.column_role_hints.get(
                "__table_transform"
            ) != "capability_profile_to_level_matrix":
                continue
            labels = assignment.normalization_plan.expected_axis_labels
            if len(labels) >= 2:
                return list(labels)
        return []

    @staticmethod
    def _is_level_label(text: str) -> bool:
        return bool(re.match(r"^(?:第?[一二三四五六七八九十]+级|\d+\s*级|L\s*\d+|Level\s*\d+|[^\d\s]{1,6}级)$", text, re.IGNORECASE))

    @staticmethod
    def _build_level_order(level_labels: list[str]) -> dict[str, int]:
        if not level_labels:
            return {}
        if all(re.match(r"^第?[一二三四五六七八九十]+级$", label) for label in level_labels):
            return {f"level_{idx}": idx for idx in range(1, len(level_labels) + 1)}
        return {name: i for i, name in enumerate(level_labels)}

    def _fallback_understanding(
        self,
        bundle: RawDocumentBundle,
        profile: StructuralProfile,
    ) -> DocumentUnderstanding:
        """LLM 失败时的安全兜底：所有表标记为 unknown + requires_review。"""
        assignments = [
            TableSemanticAssignment(
                source_table_id=t.source_table_id,
                semantic_role=SemanticRole.UNKNOWN,
                normalization_plan=NormalizationPlan(
                    normalizer="PassthroughNormalizer",
                    axis_group_id=None,
                    expected_axis_labels=[],
                ),
                confidence=0.0,
                requires_review=True,
                review_reason="LLM 调用失败",
            )
            for t in bundle.flat_tables
        ]
        return DocumentUnderstanding(
            document_id=bundle.document_id,
            document_class=DocumentClass.GENERIC_MATURITY,
            table_assignments=assignments,
            llm_reasoning_summary="LLM 解析失败，使用兜底值",
        )


# ── 测试用 FixtureClient（不调真实 LLM）─────────────────────────────────────

class FixtureUnderstandingClient:
    """
    测试用：直接返回预定义的 JSON 字符串，不调 LLM。
    在验证流程时使用，避免消耗 API 额度。
    """

    def __init__(self, fixture: dict):
        self._fixture = fixture

    def call(self, system_prompt: str, user_prompt: str,
             expect_json: bool = True) -> str:
        return json.dumps(self._fixture, ensure_ascii=False)
