"""
stages/stage3_annotation_engine.py
=====================================
Stage 3：语义标注引擎

输入：NormalizedTable[] + RawContentBlock[] + DocumentUnderstanding
输出：AnnotatedTable[] + AnnotatedContentBlock[]

职责：
- 对每张归一化后的表格，由 LLM 确认列的最终语义类型（column_semantic_mapping）
  和结构计划（structure_plan）
- 对正文块，解析标题层级树，为每条条款注入成熟度等级/评价域/子域上下文
  （maturity_stage / evaluation_domain / subdomain）
- 输出 identity_hint，Stage 4 验证后据此生成稳定 node_id

边界规则：
- 不修改 normalized_rows
- 不输出 document_class
- 不做评分推断
- 正文块处理：同名子域必须携带不同的 stage_code（防止跨等级合并）
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, replace
from typing import Any

from contracts import (
    NormalizedTable, RawContentBlock,
    AnnotatedTable, AnnotatedContentBlock,
    PlanType, CoordinateRecordPlan, AxisMatrixPlan, HierarchyPlan,
    PassthroughPlan, OrderedAxis,
    NodeIdPolicy, IdentityHint,
    NormalizationStatus,
)
from contracts.document_understanding import DocumentUnderstanding

logger = logging.getLogger(__name__)

# Section-heading number pattern.
_HEADING_NUM_RE = re.compile(r"^(\d+(?:\.\d+)*)\s+(.+)")

# Maturity-stage keywords are derived at runtime, not hard-coded here.
# _build_stage_keywords() extracts them from document-understanding output.
_STAGE_KEYWORDS: list[tuple[str, str, int]] = []


def _build_stage_keywords(understanding) -> list[tuple[str, str, int]]:
    """
    Extract maturity-stage names from DocumentUnderstanding.

    Stage context is currently inferred from the heading hierarchy in
    _annotate_content_blocks(), so this helper intentionally returns no
    extra keyword rules.
    """
    return []

def _detect_stage_from_heading(heading: str) -> tuple[str, str] | None:
    """Detect a maturity-stage heading without relying on document-specific words."""
    match = re.search(r"([^\s\d]{1,12}级)(?:要求)?", heading)
    if match:
        stage_name = match.group(1).strip()
        return stage_name, _make_stage_code(stage_name)

    numeric_match = re.search(r"(?:第\s*)?(\d+)\s*级", heading)
    if numeric_match:
        n = numeric_match.group(1)
        return f"第{n}级", f"level_{n}"
    return None


def _make_stage_code(stage_name: str) -> str:
    """Build a stable stage code from the source stage name."""
    import hashlib
    return "stage_" + hashlib.md5(stage_name.encode()).hexdigest()[:8]


class AnnotationEngine:
    """
    Stage 3 annotation engine.
    Parameters
    ----------
    llm_client : object implementing call(system_prompt, user_prompt) -> str
    """

    def __init__(self, llm_client):
        self._llm = llm_client

    def annotate(
        self,
        normalized_tables: list[NormalizedTable],
        content_blocks: list[RawContentBlock],
        understanding: DocumentUnderstanding,
    ) -> tuple[list[AnnotatedTable], list[AnnotatedContentBlock]]:

        annotated_tables = self._annotate_tables(normalized_tables, understanding)
        annotated_blocks = self._annotate_content_blocks(content_blocks, understanding)

        logger.info(
            "[Stage3] %s: %d tables annotated, %d content blocks annotated",
            understanding.document_id,
            len(annotated_tables),
            len(annotated_blocks),
        )
        return annotated_tables, annotated_blocks

    # Table annotation.

    def _annotate_tables(
        self,
        tables: list[NormalizedTable],
        understanding: DocumentUnderstanding,
    ) -> list[AnnotatedTable]:
        results = []
        for nt in tables:
            # UNHANDLED / FAILED tables get minimal annotations for review.
            if nt.normalization_status in (
                NormalizationStatus.UNHANDLED,
                NormalizationStatus.FAILED,
            ):
                results.append(AnnotatedTable(
                    normalized_table_id=nt.normalized_table_id,
                    source_table_id=nt.source_table_id,
                    semantic_role=nt.semantic_role,
                    structure_plan=PassthroughPlan(
                        reason=f"normalization_status={nt.normalization_status.value}"
                    ),
                    annotation_confidence=0.0,
                    annotation_issues=[f"skipped_due_to_{nt.normalization_status.value}"],
                ))
                continue

            # PASSTHROUGH tables do not need LLM annotation.
            if nt.normalization_status == NormalizationStatus.PASSTHROUGH:
                results.append(self._passthrough_annotation(nt))
                continue

            # NORMALIZED tables are annotated by the LLM.
            annotated = self._llm_annotate_table(nt, understanding)
            results.append(annotated)

        return results

    def _llm_annotate_table(
        self,
        nt: NormalizedTable,
        understanding: DocumentUnderstanding,
    ) -> AnnotatedTable:
        """Call the LLM to annotate one normalized table."""
        system_prompt = self._table_annotation_system_prompt()
        user_prompt = self._table_annotation_user_prompt(nt, understanding)

        raw_output = self._llm.call(system_prompt, user_prompt, expect_json=True)
        if hasattr(raw_output, "content"):
            raw_output = raw_output.content

        return self._parse_table_annotation(raw_output, nt)

    def _table_annotation_system_prompt(self) -> str:
        return (
            "You annotate normalized standard-document tables. "
            "Return strict JSON only. "
            "structure_plan.plan_type must be one of: "
            "coordinate_record_plan, axis_matrix_plan, hierarchy_plan, "
            "question_plan, passthrough_plan. "
            "identity_hint.recommended_policy must be one of: "
            "composite_key, single_key, context_scoped."
        )

    def _table_annotation_user_prompt(
        self, nt: NormalizedTable, understanding: DocumentUnderstanding
    ) -> str:
        col_info = [
            f"C{i}({c.normalized_header})[hint={c.role_hint}]"
            for i, c in enumerate(nt.columns)
        ]
        sample_rows = [
            {cid: cell.raw_value[:60] for cid, cell in row.cells.items()}
            for row in nt.rows[:3]
        ]

        example = {
            "column_semantic_mapping": {
                "C0": "SemanticType",
                "C1": "SemanticType",
            },
            "structure_plan": {
                "plan_type": "coordinate_record_plan",
                "identity_columns": ["C0", "C1", "C2", "C3"],
                "content_columns": ["C4"],
            },
            "identity_hint": {
                "recommended_policy": "composite_key",
                "candidate_columns": ["C0", "C1", "C2", "C3"],
                "context_scope_columns": [],
                "confidence": 0.95,
            },
            "relation_slot_mapping": {},
            "annotation_confidence": 0.95,
        }
        payload = {
            "document_class": understanding.document_class.value,
            "semantic_role": nt.semantic_role,
            "columns": col_info,
            "sample_rows": sample_rows,
            "expected_json_shape": example,
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    def _parse_table_annotation(
        self, raw_output: str, nt: NormalizedTable
    ) -> AnnotatedTable:
        try:
            clean = re.sub(r"```(?:json)?\s*|\s*```", "", raw_output).strip()
            data = json.loads(clean)
        except (json.JSONDecodeError, TypeError) as e:
            logger.error("[Stage3] table %s annotation parse failed: %s", nt.source_table_id, e)
            return self._fallback_table_annotation(nt)

        # column_semantic_mapping
        csm = data.get("column_semantic_mapping") or {}

        # structure_plan
        sp_data = data.get("structure_plan") or {}
        plan_type_str = sp_data.get("plan_type", "passthrough_plan")
        structure_plan = self._parse_structure_plan(plan_type_str, sp_data)

        # identity_hint
        ih_data = data.get("identity_hint") or {}
        policy_str = ih_data.get("recommended_policy", "single_key")
        try:
            policy = NodeIdPolicy(policy_str)
        except ValueError:
            policy = NodeIdPolicy.SINGLE_KEY

        identity_hint = IdentityHint(
            recommended_policy=policy,
            candidate_columns=ih_data.get("candidate_columns") or [],
            context_scope_columns=ih_data.get("context_scope_columns") or [],
            confidence=float(ih_data.get("confidence", 0.8)),
        )

        return AnnotatedTable(
            normalized_table_id=nt.normalized_table_id,
            source_table_id=nt.source_table_id,
            semantic_role=nt.semantic_role,
            column_semantic_mapping=csm,
            structure_plan=structure_plan,
            identity_hint=identity_hint,
            relation_slot_mapping=data.get("relation_slot_mapping") or {},
            annotation_confidence=float(data.get("annotation_confidence", 0.8)),
            annotation_issues=[],
        )

    def _parse_structure_plan(self, plan_type_str: str, sp_data: dict):
        if plan_type_str == PlanType.COORDINATE_RECORD_PLAN:
            return CoordinateRecordPlan(
                identity_columns=sp_data.get("identity_columns") or [],
                content_columns=sp_data.get("content_columns") or [],
            )
        elif plan_type_str == PlanType.AXIS_MATRIX_PLAN:
            axis = sp_data.get("ordered_axis") or {}
            return AxisMatrixPlan(
                row_key_column=sp_data.get("row_key_column", ""),
                ordered_axis=OrderedAxis(
                    axis_id=axis.get("axis_id", ""),
                    columns=axis.get("columns") or [],
                ),
            )
        elif plan_type_str == PlanType.HIERARCHY_PLAN:
            return HierarchyPlan(
                hierarchy_columns=sp_data.get("hierarchy_columns") or [],
                content_columns=sp_data.get("content_columns") or [],
            )
        else:
            return PassthroughPlan(reason=plan_type_str)

    def _passthrough_annotation(self, nt: NormalizedTable) -> AnnotatedTable:
        """Build a default annotation for passthrough tables."""
        return AnnotatedTable(
            normalized_table_id=nt.normalized_table_id,
            source_table_id=nt.source_table_id,
            semantic_role=nt.semantic_role,
            column_semantic_mapping={
                f"C{i}": "Unknown"
                for i in range(len(nt.columns))
            },
            structure_plan=PassthroughPlan(reason="passthrough_table"),
            identity_hint=IdentityHint(
                recommended_policy=NodeIdPolicy.SINGLE_KEY,
                confidence=0.5,
            ),
            annotation_confidence=0.5,
            annotation_issues=["passthrough_table_not_fully_annotated"],
        )

    def _fallback_table_annotation(self, nt: NormalizedTable) -> AnnotatedTable:
        """Build a fallback annotation when LLM table annotation fails."""
        return AnnotatedTable(
            normalized_table_id=nt.normalized_table_id,
            source_table_id=nt.source_table_id,
            semantic_role=nt.semantic_role,
            structure_plan=PassthroughPlan(reason="llm_annotation_failed"),
            annotation_confidence=0.0,
            annotation_issues=["llm_annotation_failed"],
        )

    # Content-block annotation.

    def _annotate_content_blocks(
        self,
        blocks: list[RawContentBlock],
        understanding: DocumentUnderstanding,
    ) -> list[AnnotatedContentBlock]:
        """
        Infer each block's maturity-stage context from the heading hierarchy.

        Same-name subdomains under different maturity stages must carry
        distinct stage_code values so Stage 4 does not merge them.
        """
        if not blocks:
            return []

        # Only process chapters selected by has_clause_body.
        target_chapters = set(understanding.clause_body_chapters)

        results: list[AnnotatedContentBlock] = []
        heading_repairs = self._infer_missing_top_level_headings(blocks)

        # Maintain current heading hierarchy context.
        # Each entry stores heading number/text and inferred semantic context.
        context_stack: list[dict] = []
        current_stage = ("", "")      # (stage_name, stage_code)
        current_domain = ""
        current_subdomain = ""

        for block in blocks:
            if block.heading_level > 0:
                heading_repair = heading_repairs.get(block.block_id, {})
                heading_number = heading_repair.get("number", block.heading_number)
                heading_text = heading_repair.get("text", block.text)
                output_block = (
                    replace(block, text=heading_text, heading_number=heading_number)
                    if heading_repair else block
                )
                ctx = {
                    "level": block.heading_level,
                    "number": heading_number,
                    "text": heading_text,
                }

                # Pop same-level or deeper frames.
                context_stack = [
                    c for c in context_stack
                    if c["level"] < block.heading_level
                ]
                context_stack.append(ctx)

                # Detect maturity stage from the current heading.
                stage_info = _detect_stage_from_heading(heading_text)
                if stage_info:
                    current_stage = stage_info
                    current_domain = ""
                    current_subdomain = ""

                # Infer domain / subdomain from heading depth.
                # Depth 2 headings usually represent evaluation domains.
                depth = heading_number.count(".") + 1 if heading_number else 0
                if depth == 2 and current_stage[0]:
                    current_domain = self._extract_domain_name(heading_text)
                    current_subdomain = ""
                elif depth >= 3 and current_domain:
                    current_subdomain = self._extract_subdomain_name(heading_text)

                # Keep the heading itself as an annotated block.
                block_type = "section_heading"
                ab = self._make_annotated_block(
                    output_block, block_type, context_stack,
                    current_stage, current_domain, current_subdomain,
                    understanding.document_id,
                )
                results.append(ab)

            else:
                in_target = self._is_in_target_chapter(
                    context_stack, target_chapters
                )
                if not in_target and target_chapters:
                    continue

                block_type = "requirement_clause" if block.is_list_item else "text"
                ab = self._make_annotated_block(
                    block, block_type, context_stack,
                    current_stage, current_domain, current_subdomain,
                    understanding.document_id,
                )
                results.append(ab)

        return results

    @classmethod
    def _infer_missing_top_level_headings(
        cls,
        blocks: list[RawContentBlock],
    ) -> dict[str, dict[str, str]]:
        repairs: dict[str, dict[str, str]] = {}
        for idx, block in enumerate(blocks):
            if block.heading_level <= 0:
                continue
            if str(block.heading_number or "").strip():
                continue

            text = str(block.text or "").strip()
            if not text or re.match(r"^[A-Z]\.\d+", text):
                continue

            previous_top = cls._nearest_heading_top_number(
                blocks,
                idx,
                step=-1,
                current_level=block.heading_level,
                allow_nested=True,
            )
            next_top = cls._nearest_heading_top_number(
                blocks,
                idx,
                step=1,
                current_level=block.heading_level,
                allow_nested=False,
            )
            if not previous_top or not next_top:
                continue

            try:
                previous_num = int(previous_top)
                next_num = int(next_top)
            except ValueError:
                continue

            inferred_num = previous_num + 1
            if next_num != inferred_num + 1:
                continue

            inferred = str(inferred_num)
            repaired_text = text
            if not re.match(rf"^\s*{re.escape(inferred)}\s+", text):
                repaired_text = f"{inferred} {text}"
            repairs[block.block_id] = {
                "number": inferred,
                "text": repaired_text,
            }
        return repairs

    @staticmethod
    def _nearest_heading_top_number(
        blocks: list[RawContentBlock],
        index: int,
        step: int,
        current_level: int,
        allow_nested: bool,
    ) -> str:
        cursor = index + step
        while 0 <= cursor < len(blocks):
            block = blocks[cursor]
            cursor += step
            if block.heading_level <= 0:
                continue
            if block.heading_level > current_level:
                continue

            number = str(block.heading_number or "").strip()
            if not number:
                text = str(block.text or "").strip()
                match = re.match(r"^(\d+(?:\.\d+)*)\s+", text)
                number = match.group(1) if match else ""
            if not number:
                continue
            if "." in number and not allow_nested:
                continue
            return number.split(".")[0]
        return ""

    def _make_annotated_block(
        self,
        block: RawContentBlock,
        block_type: str,
        context_stack: list[dict],
        current_stage: tuple[str, str],
        current_domain: str,
        current_subdomain: str,
        document_id: str,
    ) -> AnnotatedContentBlock:
        from utils.stable_id import subdomain_id, requirement_id

        stage_name, stage_code = current_stage
        heading_path = [c["text"] for c in context_stack]

        # Generate node IDs with maturity-stage context included.
        if block_type == "requirement_clause" and stage_code and current_domain:
            nid = requirement_id(
                document_id, stage_code,
                current_domain, current_subdomain or "_",
                block.heading_number or "_",
                block.clause_label or "_",
            )
            sem_type = "MaturityRequirement"
        elif block_type == "section_heading" and stage_code and current_subdomain:
            nid = subdomain_id(
                document_id, stage_code,
                current_domain, current_subdomain,
                block.heading_number or "",
            )
            sem_type = "EvaluationSubdomain"
        else:
            # Other blocks fall back to block_id.
            nid = block.block_id
            sem_type = "SectionHeading" if block_type == "section_heading" else "TextBlock"

        return AnnotatedContentBlock(
            block_id=block.block_id,
            block_type=block_type,
            text=block.text,
            page=block.page,
            heading_number=block.heading_number,
            heading_path=heading_path,
            maturity_stage=stage_name,
            maturity_stage_code=stage_code,
            evaluation_domain=current_domain,
            evaluation_subdomain=current_subdomain,
            clause_label=block.clause_label,
            node_id=nid,
            semantic_type=sem_type,
            annotation_confidence=0.9 if stage_code else 0.5,
            annotation_issues=[] if stage_code else ["no_stage_context"],
        )

    @staticmethod
    def _extract_domain_name(heading_text: str) -> str:
        """Extract a domain name from a numbered heading."""
        # Remove heading number.
        text = re.sub(r"^\d+(?:\.\d+)*\s+", "", heading_text).strip()
        # Remove the "要求" suffix from headings like "XX要求".
        text = re.sub(r"要求$", "", text).strip()
        return text

    @staticmethod
    def _extract_subdomain_name(heading_text: str) -> str:
        """Extract a subdomain name from a numbered heading."""
        text = re.sub(r"^\d+(?:\.\d+)*\s+", "", heading_text).strip()
        return text

    @staticmethod
    def _is_in_target_chapter(
        context_stack: list[dict], target_chapters: set[str]
    ) -> bool:
        """Return whether the current context belongs to a selected chapter."""
        if not target_chapters:
            return True
        for ctx in context_stack:
            num = ctx.get("number", "")
            top = num.split(".")[0] if num else ""
            if top in target_chapters:
                return True
        return False


# Test fixture client.

class FixtureAnnotationClient:
    """Test fixture client keyed by semantic_role."""

    FIXTURES: dict[str, dict] = {
        "maturity_coordinate_table": {
            "column_semantic_mapping": {
                "C0": "MaturityStage", "C1": "MaturityTier",
                "C2": "CoverageBreadth", "C3": "CoverageDepth",
                "C4": "KeyRequirement",
            },
            "structure_plan": {
                "plan_type": "coordinate_record_plan",
                "identity_columns": ["C0", "C1", "C2", "C3"],
                "content_columns": ["C4"],
            },
            "identity_hint": {
                "recommended_policy": "composite_key",
                "candidate_columns": ["C0", "C1", "C2", "C3"],
                "context_scope_columns": [],
                "confidence": 0.97,
            },
            "relation_slot_mapping": {},
            "annotation_confidence": 0.97,
        },
        "level_requirement_matrix": {
            "column_semantic_mapping": {
                "C0": "CapabilitySubdomain",
                "C1": "Level1Requirement", "C2": "Level2Requirement",
                "C3": "Level3Requirement", "C4": "Level4Requirement",
                "C5": "Level5Requirement",
            },
            "structure_plan": {
                "plan_type": "axis_matrix_plan",
                "row_key_column": "C0",
                "ordered_axis": {
                    "axis_id": "maturity_level",
                    "columns": ["C1", "C2", "C3", "C4", "C5"],
                },
            },
            "identity_hint": {
                "recommended_policy": "context_scoped",
                "candidate_columns": ["C0"],
                "context_scope_columns": [],
                "confidence": 0.90,
            },
            "relation_slot_mapping": {},
            "annotation_confidence": 0.90,
        },
        "weighted_indicator_table": {
            "column_semantic_mapping": {
                "C_L1": "PrimaryIndicator",
                "C_L2": "SecondaryIndicator",
                "C_L3": "CollectionItem",
                "C_W": "Weight",
                "C_WS": "WeightSourceText",
            },
            "structure_plan": {
                "plan_type": "hierarchy_plan",
                "hierarchy_columns": ["C_L1", "C_L2", "C_L3"],
                "content_columns": ["C_W", "C_WS"],
            },
            "identity_hint": {
                "recommended_policy": "context_scoped",
                "candidate_columns": ["C_L1", "C_L2", "C_L3"],
                "context_scope_columns": [],
                "confidence": 0.90,
            },
            "relation_slot_mapping": {},
            "annotation_confidence": 0.90,
        },
    }

    def call(self, system_prompt: str, user_prompt: str,
             expect_json: bool = True) -> str:
        # Find semantic_role in user_prompt.
        for role, fixture in self.FIXTURES.items():
            if role in user_prompt:
                return json.dumps(fixture, ensure_ascii=False)
        return json.dumps({
            "column_semantic_mapping": {},
            "structure_plan": {"plan_type": "passthrough_plan", "reason": "unknown_role"},
            "identity_hint": {"recommended_policy": "single_key",
                              "candidate_columns": [], "context_scope_columns": [],
                              "confidence": 0.5},
            "relation_slot_mapping": {},
            "annotation_confidence": 0.5,
        }, ensure_ascii=False)
