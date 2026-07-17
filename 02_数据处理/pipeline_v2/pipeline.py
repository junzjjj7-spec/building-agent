"""
pipeline.py
============
pipeline_v2 主入口。

用法
----
# 默认使用真实 LLM 接管 Stage 1
from pipeline import Pipeline, PipelineConfig
config = PipelineConfig(
    document_id="T_AIITRE_10004_2023",
    flat_json_path="path/to/flat.json",
    raw_json_path="path/to/raw.json",
    pdf_evidence_path="path/to/evidence.json",  # 可选
    llm_api_key="...",
    llm_base_url="https://api.deepseek.com/v1",
    llm_model="deepseek-reasoner",
    output_dir="output/",
)
result = Pipeline(config).run()

# 使用 Fixture（不调 LLM，用于测试）
config = PipelineConfig(..., stage1_mode="fixture")
result = Pipeline(config).run(
    stage1_fixture={"document_class": ...},
    stage3_fixture=None,   # None 表示用程序化标注（正文块不需要 LLM）
)

# 审查模式：调用 LLM，但只输出 document_understanding_llm/expected/compare，不进入 Stage 2
config = PipelineConfig(..., stage1_mode="llm_review")
result = Pipeline(config).run(stage1_fixture={"document_class": ...})
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from adapters.legacy_input_adapter import LegacyInputAdapter
from stages.stage_neg0_5_structural_repair import StructuralRepairStage
from stages.stage0_structural_profiler import DeterministicStructuralProfiler
from stages.stage1_document_understanding import (
    LLMDocumentUnderstanding, FixtureUnderstandingClient,
)
from stages.stage1_5_structural_consistency import StructuralConsistencyReviewer
from stages.stage2_normalizer_dispatcher import TableNormalizerDispatcher
from stages.stage3_annotation_engine import (
    AnnotationEngine, FixtureAnnotationClient,
)
from stages.stage4_canonical_builder import CanonicalSourceModelBuilder
from stages.stage4_5_validator import CanonicalModelValidator
from stages.stage6_semantic_classifier import LLMSemanticClassifier
from stages.stage6_semantic_model_builder import SemanticModelBuilder
from stages.stage6_5_semantic_validator import SemanticModelValidator
from stages.stage7_blueprint_builder import BlueprintBuilder
from stages.stage8_questionnaire_renderer import QuestionnaireRenderer
from stages.stage8_6_exam_pack_builder import LevelGatedExamPackBuilder
from stages.stage8_6_readable_exam_renderer import ReadableExamPackRenderer
from stages.stage8_6_html_renderer import ExamPackHtmlRenderer
from stages.stage8_7_delivery_bundle_builder import AssessmentDeliveryBundleBuilder
from stages.stage9_scoring_compiler import ScoringCompiler
from contracts import ValidationStatus
from contracts.document_understanding import ModelStructureType
from text_extractors.ability_sections import AbilitySectionExtractor
from text_extractors.criteria_extractor import CriteriaExtractor
from text_extractors.heading_tree import HeadingTreeBuilder
from text_extractors.stage_first_sections import StageFirstRequirementAnnotator
from utils.criteria_bank_io import (
    _read_dotenv,
    make_criteria_normalizer,
    write_criteria_bank_yaml,
)
from utils.questionnaire_io import write_questionnaire_from_criteria_bank_file
from utils.canonical_model_io import canonical_model_from_dict
from stage1_review import write_stage1_review_files

import yaml

logger = logging.getLogger(__name__)

_DEFAULT_LLM_BASE_URL = "https://api.deepseek.com/v1"
_DEFAULT_LLM_MODEL = "deepseek-reasoner"


@dataclass
class PipelineConfig:
    document_id: str
    flat_json_path: str
    raw_json_path: str
    pdf_evidence_path: str = ""
    output_dir: str = "output"
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    llm_base_url: str = _DEFAULT_LLM_BASE_URL
    llm_model: str = _DEFAULT_LLM_MODEL
    criteria_normalizer: Any | None = None
    stage6_classifier: Any | None = None
    stage6_mode: str = "rule"  # "rule" | "llm"
    stage1_mode: str = "llm"  # "llm" | "llm_review" | "fixture"
    stop_after: str = ""   # "" | "stage0" | ... | "stage9"
    ghost_column_decisions_cache: dict[str, dict] | None = None


@dataclass
class PipelineResult:
    success: bool
    document_id: str
    output_files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    validation_status: str = ""
    section_count: int = 0
    requirement_count: int = 0


@dataclass
class RebuildResult:
    """rebuild_from_canonical() 的返回值。"""
    success: bool
    artifact_paths: list[str] = field(default_factory=list)
    validation_errors: list[str] = field(default_factory=list)
    validation_warnings: list[str] = field(default_factory=list)
    rebuilt_stages: list[str] = field(default_factory=list)


class Pipeline:

    def __init__(self, config: PipelineConfig):
        self._cfg = config
        self._out = Path(config.output_dir)
        self._out.mkdir(parents=True, exist_ok=True)
        self._files: list[str] = []

    def run(
        self,
        stage1_fixture: dict | None = None,
        stage3_use_fixture: bool = False,
    ) -> PipelineResult:

        cfg = self._cfg
        logger.info("=" * 60)
        logger.info("pipeline_v2 开始: %s", cfg.document_id)

        # ── Stage -1: 加载输入 ────────────────────────────────────────────────
        logger.info("Stage -1: 加载输入")
        try:
            bundle = LegacyInputAdapter.from_files(
                document_id=cfg.document_id,
                flat_json_path=cfg.flat_json_path,
                raw_json_path=cfg.raw_json_path,
                pdf_evidence_path=cfg.pdf_evidence_path or None,
            )
            logger.info("  表格: %d, 正文块: %d", len(bundle.flat_tables), len(bundle.raw_content))
        except Exception as e:
            return PipelineResult(
                success=False, document_id=cfg.document_id, errors=[f"输入加载失败: {e}"]
            )

        # ── Stage -0.5: 结构损伤预修复 ───────────────────────────────────────────
        logger.info("Stage -0.5: 结构损伤预修复")
        try:
            bundle, repair_report = StructuralRepairStage().repair(bundle)
            self._save_yaml("structural_repair_report.yaml", self._repair_report_to_dict(repair_report))
            if repair_report.repairs:
                logger.info("  自动修复: %d 处, 待复核: %d 处",
                            repair_report.repair_count, repair_report.unresolved_count)
        except Exception as e:
            return PipelineResult(
                success=False, document_id=cfg.document_id, errors=[f"Stage -0.5 失败: {e}"]
            )
        if cfg.stop_after == "stage_neg0_5":
            return PipelineResult(success=True, document_id=cfg.document_id,
                                  output_files=self._files)

        # ── Stage 0: 结构画像 ─────────────────────────────────────────────────
        logger.info("Stage 0: 结构画像")
        profile = DeterministicStructuralProfiler().profile(bundle)
        self._save("structural_profile.json", self._profile_to_dict(profile))
        if cfg.stop_after == "stage0":
            return PipelineResult(success=True, document_id=cfg.document_id,
                                  output_files=self._files)

        # ── Stage 1: 文档理解 ─────────────────────────────────────────────────
        logger.info("Stage 1: 文档理解")
        try:
            understanding = self._run_stage1(
                bundle=bundle,
                profile=profile,
                stage1_fixture=stage1_fixture,
            )
            self._save("document_understanding.json",
                       self._understanding_to_dict(understanding))
        except Exception as e:
            return PipelineResult(
                success=False, document_id=cfg.document_id, errors=[f"Stage 1 失败: {e}"]
            )

        if cfg.stage1_mode == "llm_review":
            expected = None
            if stage1_fixture is not None:
                expected = LLMDocumentUnderstanding(
                    FixtureUnderstandingClient(stage1_fixture)
                ).understand(bundle, profile)
            paths = write_stage1_review_files(
                actual=understanding,
                expected=expected or understanding,
                output_dir=self._out,
            )
            self._files.extend(
                str(path) for path in paths.values()
                if str(path) not in self._files
            )
            compare_path = paths.get("compare")
            review_ok = True
            errors = []
            if compare_path:
                compare_data = json.loads(compare_path.read_text(encoding="utf-8"))
                review_ok = bool(compare_data.get("matched"))
                if not review_ok:
                    mismatch_count = int(
                        (compare_data.get("summary") or {}).get("mismatch_count", 0)
                    )
                    errors.append(
                        f"Stage 1 LLM review mismatched: {mismatch_count} differences"
                    )
            return PipelineResult(
                success=review_ok,
                document_id=cfg.document_id,
                output_files=self._files,
                errors=errors,
            )

        if cfg.stop_after == "stage1":
            return PipelineResult(success=True, document_id=cfg.document_id,
                                  output_files=self._files)

        # ── Stage 1.5: 结构一致性复核 ───────────────────────────────────────────
        logger.info("Stage 1.5: 结构一致性复核")
        consistency_report = StructuralConsistencyReviewer().review(
            bundle,
            profile,
            understanding,
        )
        self._save("structural_consistency_report.json", consistency_report)
        consistency_errors = [
            issue["message"]
            for issue in consistency_report["issues"]
            if issue["severity"] == "error"
        ]
        if cfg.stop_after == "stage1_5":
            return PipelineResult(
                success=not consistency_errors,
                document_id=cfg.document_id,
                output_files=self._files,
                errors=consistency_errors,
                validation_status=consistency_report["status"],
            )
        if consistency_errors:
            return PipelineResult(
                success=False,
                document_id=cfg.document_id,
                output_files=self._files,
                errors=consistency_errors,
                validation_status=consistency_report["status"],
            )

        # ── Stage 2: 归一化 ───────────────────────────────────────────────────
        logger.info("Stage 2: 表格归一化")
        normalized_tables = TableNormalizerDispatcher().dispatch(
            bundle, understanding,
            ghost_column_decisions_cache=cfg.ghost_column_decisions_cache,
        )
        self._save("normalized_tables.json", [self._nt_to_dict(t) for t in normalized_tables])
        if cfg.stop_after == "stage2":
            return PipelineResult(success=True, document_id=cfg.document_id,
                                  output_files=self._files)

        # ── Stage 3: 标注 ─────────────────────────────────────────────────────
        logger.info("Stage 3: 语义标注")
        if stage3_use_fixture:
            llm3 = FixtureAnnotationClient()
        else:
            llm3 = self._make_llm_client()

        try:
            ann_tables, ann_blocks = AnnotationEngine(llm3).annotate(
                normalized_tables, bundle.raw_content, understanding
            )
            ann_blocks = self._augment_text_annotations(
                ann_blocks,
                bundle.raw_content,
                understanding,
            )
        except Exception as e:
            return PipelineResult(
                success=False, document_id=cfg.document_id, errors=[f"Stage 3 失败: {e}"]
            )

        if cfg.stop_after == "stage3":
            return PipelineResult(success=True, document_id=cfg.document_id,
                                  output_files=self._files)

        # ── Stage 4: 构建 Canonical Model ────────────────────────────────────
        logger.info("Stage 4: 构建 Canonical Source Model")
        try:
            text_criteria = self._extract_text_criteria(bundle.raw_content, understanding)
            model = CanonicalSourceModelBuilder().build(
                ann_tables, ann_blocks, normalized_tables, understanding
                , text_criteria=text_criteria
            )
        except Exception as e:
            return PipelineResult(
                success=False, document_id=cfg.document_id, errors=[f"Stage 4 失败: {e}"]
            )
        if cfg.stop_after == "stage4":
            return PipelineResult(success=True, document_id=cfg.document_id,
                                  output_files=self._files)

        return self._run_from_model(model, normalized_tables)

    def _run_from_model(
        self,
        model,
        normalized_tables: list | None = None,
    ) -> PipelineResult:
        """从已构建好的 CanonicalSourceModel 出发，跑 Stage 4.5 到 Stage 9。

        被两个入口共用：run() 走完 Stage -1~4 后调用这里；
        rebuild_from_canonical() 从磁盘/前端传入的 canonical model 反序列化
        后直接调用这里，不重跑 Stage -1~4（不碰原始 PDF/表格数据）。

        normalized_tables 为 None/[] 时（rebuild_from_canonical 场景），
        依赖 normalized_tables 的旁支功能（约束标记的现场回退扫描、
        权重/评分规则的 normalized_tables 兜底提取）会自然跳过或退化到
        canonical model 自带的数据——只要 canonical model 本身字段完整
        （如 is_required 已经透传，见 stage7_blueprint_builder.py），
        主流程结果应与全链路一致。
        """
        cfg = self._cfg
        normalized_tables = normalized_tables or []

        # ── Stage 4.5: 验证 ───────────────────────────────────────────────────
        logger.info("Stage 4.5: 验证")
        report = CanonicalModelValidator().validate(model, normalized_tables)
        self._save("validation_report.json", self._report_to_dict(report))
        if cfg.stop_after == "stage4_5":
            return PipelineResult(
                success=report.status != ValidationStatus.FAILED,
                document_id=cfg.document_id,
                output_files=self._files,
                errors=[i.message for i in report.errors()],
                validation_status=report.status.value,
            )

        if report.status == ValidationStatus.FAILED:
            logger.error(
                "验证失败: %d 个错误",
                len(report.errors()),
            )
            for issue in report.errors():
                logger.error("  [%s] %s", issue.code, issue.message)

        # 输出 Canonical Model（YAML）
        model_dict = self._model_to_dict(model)
        yaml_path = self._out / "canonical_source_model.yaml"
        with open(yaml_path, "w", encoding="utf-8") as f:
            yaml.dump(model_dict, f, allow_unicode=True,
                      default_flow_style=False, sort_keys=False)
        self._files.append(str(yaml_path))

        criteria_path = write_criteria_bank_yaml(
            model,
            self._out,
            normalizer=self._make_criteria_normalizer(),
        )
        self._files.append(str(criteria_path))
        criteria_bank = yaml.safe_load(criteria_path.read_text(encoding="utf-8"))
        if cfg.stop_after == "stage5":
            return PipelineResult(
                success=report.status != ValidationStatus.FAILED,
                document_id=cfg.document_id,
                output_files=self._files,
                errors=[i.message for i in report.errors()],
                validation_status=report.status.value,
                section_count=len(model.sections),
                requirement_count=report.metrics.total_requirement_count,
            )

        semantic_model = SemanticModelBuilder(
            classifier=self._make_stage6_classifier(),
        ).build(
            canonical_source_model=model_dict,
            criteria_bank=criteria_bank,
        )
        semantic_path = self._out / "assessment_semantic_model.yaml"
        semantic_path.write_text(
            yaml.dump(
                semantic_model,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        self._files.append(str(semantic_path))
        if cfg.stop_after == "stage6":
            return PipelineResult(
                success=report.status != ValidationStatus.FAILED,
                document_id=cfg.document_id,
                output_files=self._files,
                errors=[i.message for i in report.errors()],
                validation_status=report.status.value,
                section_count=len(model.sections),
                requirement_count=report.metrics.total_requirement_count,
            )

        semantic_validation = SemanticModelValidator().validate(semantic_model)
        self._save("semantic_validation_report.json", semantic_validation)
        if cfg.stop_after == "stage6_5":
            semantic_errors = [
                issue["message"]
                for issue in semantic_validation["issues"]
                if issue["severity"] == "error"
            ]
            return PipelineResult(
                success=report.status != ValidationStatus.FAILED and not semantic_errors,
                document_id=cfg.document_id,
                output_files=self._files,
                errors=[i.message for i in report.errors()] + semantic_errors,
                validation_status=semantic_validation["status"],
                section_count=len(model.sections),
                requirement_count=report.metrics.total_requirement_count,
            )

        blueprint = BlueprintBuilder().build(
            semantic_model,
            normalized_tables=normalized_tables,
            canonical_source_model=model_dict,
        )
        blueprint_path = self._out / "assessment_blueprint.yaml"
        blueprint_path.write_text(
            yaml.dump(
                blueprint,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        self._files.append(str(blueprint_path))
        if cfg.stop_after == "stage7":
            semantic_errors = [
                issue["message"]
                for issue in semantic_validation["issues"]
                if issue["severity"] == "error"
            ]
            blueprint_errors = self._blueprint_errors(blueprint)
            return PipelineResult(
                success=(
                    report.status != ValidationStatus.FAILED
                    and not semantic_errors
                    and not blueprint_errors
                ),
                document_id=cfg.document_id,
                output_files=self._files,
                errors=[i.message for i in report.errors()] + semantic_errors + blueprint_errors,
                validation_status=semantic_validation["status"],
                section_count=len(model.sections),
                requirement_count=report.metrics.total_requirement_count,
            )

        questionnaire = QuestionnaireRenderer().render(blueprint)
        questionnaire_path = self._out / "assessment_questionnaire.yaml"
        questionnaire_path.write_text(
            yaml.dump(
                questionnaire,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        self._files.append(str(questionnaire_path))
        if cfg.stop_after == "stage8":
            semantic_errors = [
                issue["message"]
                for issue in semantic_validation["issues"]
                if issue["severity"] == "error"
            ]
            blueprint_errors = self._blueprint_errors(blueprint)
            return PipelineResult(
                success=(
                    report.status != ValidationStatus.FAILED
                    and not semantic_errors
                    and not blueprint_errors
                ),
                document_id=cfg.document_id,
                output_files=self._files,
                errors=[i.message for i in report.errors()] + semantic_errors + blueprint_errors,
                validation_status=semantic_validation["status"],
                section_count=len(model.sections),
                requirement_count=report.metrics.total_requirement_count,
            )

        # ── Stage 8.6: 等级门禁试卷包 ─────────────────────────────────────────
        exam_pack_path = self._out / "assessment_exam_pack.json"
        existing_exam_pack = None
        if exam_pack_path.exists():
            existing_exam_pack = json.loads(exam_pack_path.read_text(encoding="utf-8"))
        exam_pack = LevelGatedExamPackBuilder().build(
            criteria_bank, blueprint=blueprint, existing_exam_pack=existing_exam_pack
        )
        exam_pack_path.write_text(
            json.dumps(exam_pack, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self._files.append(str(exam_pack_path))

        readable_exam_pack = ReadableExamPackRenderer().render(exam_pack)
        readable_exam_pack_path = self._out / "assessment_exam_pack_readable.json"
        readable_exam_pack_path.write_text(
            json.dumps(readable_exam_pack, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self._files.append(str(readable_exam_pack_path))

        exam_pack_html_path = self._out / "assessment_exam_pack.html"
        exam_pack_html_path.write_text(
            ExamPackHtmlRenderer().render(readable_exam_pack),
            encoding="utf-8",
        )
        self._files.append(str(exam_pack_html_path))

        if cfg.stop_after == "stage8_6":
            semantic_errors = [
                issue["message"]
                for issue in semantic_validation["issues"]
                if issue["severity"] == "error"
            ]
            blueprint_errors = self._blueprint_errors(blueprint)
            return PipelineResult(
                success=(
                    report.status != ValidationStatus.FAILED
                    and not semantic_errors
                    and not blueprint_errors
                ),
                document_id=cfg.document_id,
                output_files=self._files,
                errors=[i.message for i in report.errors()] + semantic_errors + blueprint_errors,
                validation_status=semantic_validation["status"],
                section_count=len(model.sections),
                requirement_count=report.metrics.total_requirement_count,
            )

        scoring_spec = ScoringCompiler().compile(blueprint)
        scoring_path = self._out / "scoring_spec.yaml"
        scoring_path.write_text(
            yaml.dump(
                scoring_spec,
                allow_unicode=True,
                default_flow_style=False,
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        self._files.append(str(scoring_path))
        if cfg.stop_after == "stage9":
            semantic_errors = [
                issue["message"]
                for issue in semantic_validation["issues"]
                if issue["severity"] == "error"
            ]
            blueprint_errors = self._blueprint_errors(blueprint)
            return PipelineResult(
                success=(
                    report.status != ValidationStatus.FAILED
                    and not semantic_errors
                    and not blueprint_errors
                ),
                document_id=cfg.document_id,
                output_files=self._files,
                errors=[i.message for i in report.errors()] + semantic_errors + blueprint_errors,
                validation_status=semantic_validation["status"],
                section_count=len(model.sections),
                requirement_count=report.metrics.total_requirement_count,
            )

        # ── Stage 8.7: 评估交付聚合包 ─────────────────────────────────────────
        delivery_bundle = AssessmentDeliveryBundleBuilder().build(
            canonical_source_model=model_dict,
            criteria_bank=criteria_bank,
            exam_pack=exam_pack,
            scoring_spec=scoring_spec,
        )
        delivery_bundle_path = self._out / "assessment_delivery_bundle.json"
        delivery_bundle_path.write_text(
            json.dumps(delivery_bundle, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self._files.append(str(delivery_bundle_path))
        if cfg.stop_after == "stage8_7":
            semantic_errors = [
                issue["message"]
                for issue in semantic_validation["issues"]
                if issue["severity"] == "error"
            ]
            blueprint_errors = self._blueprint_errors(blueprint)
            return PipelineResult(
                success=(
                    report.status != ValidationStatus.FAILED
                    and not semantic_errors
                    and not blueprint_errors
                ),
                document_id=cfg.document_id,
                output_files=self._files,
                errors=[i.message for i in report.errors()] + semantic_errors + blueprint_errors,
                validation_status=semantic_validation["status"],
                section_count=len(model.sections),
                requirement_count=report.metrics.total_requirement_count,
            )

        questionnaire_paths = write_questionnaire_from_criteria_bank_file(
            criteria_path,
            self._out,
        )
        self._files.extend(str(path) for path in questionnaire_paths)

        logger.info(
            "完成: sections=%d requirements=%d validation=%s",
            len(model.sections),
            report.metrics.total_requirement_count,
            report.status.value,
        )

        semantic_errors = [
            issue["message"]
            for issue in semantic_validation["issues"]
            if issue["severity"] == "error"
        ]
        blueprint_errors = self._blueprint_errors(blueprint)
        return PipelineResult(
            success=(
                report.status != ValidationStatus.FAILED
                and not semantic_errors
                and not blueprint_errors
            ),
            document_id=cfg.document_id,
            output_files=self._files,
            errors=[i.message for i in report.errors()] + semantic_errors + blueprint_errors,
            validation_status=report.status.value,
            section_count=len(model.sections),
            requirement_count=report.metrics.total_requirement_count,
        )

    @staticmethod
    def _blueprint_errors(blueprint: dict[str, Any]) -> list[str]:
        """blueprint["issues"] 里 severity=="error" 的那些——目前只有
        Stage 7 的 foundation_item_dropped_no_question_text 会打这个
        severity（真的丢了题，不是"降级但保住了"的 warning）。跟
        semantic_validation 的 error 一样，必须让 success=False，不能
        让调用方以为"没有 error 字段就是全须全尾"。

        PipelineResult.errors / RebuildResult.validation_errors 都是
        list[str]（既定契约，不改数据结构），所以把 issue 里
        collection_item 这类定位字段拼进消息文本——只留 message 会丢失
        "具体是哪一题"，调用方没法定位。
        """
        errors = []
        for issue in (blueprint.get("issues") or []):
            if issue.get("severity") != "error":
                continue
            message = str(issue.get("message", ""))
            collection_item = issue.get("collection_item")
            errors.append(f"[{collection_item}] {message}" if collection_item else message)
        return errors

    # ── LLM 客户端 ────────────────────────────────────────────────────────────

    def _run_stage1(self, *, bundle, profile, stage1_fixture: dict | None):
        mode = self._cfg.stage1_mode
        if mode == "fixture":
            if stage1_fixture is None:
                raise ValueError("Stage 1 fixture mode requires stage1_fixture")
            llm1 = FixtureUnderstandingClient(stage1_fixture)
        elif mode in {"llm_review", "llm"}:
            if not self._resolve_llm_config()[0]:
                raise ValueError(
                    f"LLM_API_KEY is not configured for Stage 1 mode '{mode}'"
                )
            llm1 = self._make_llm_client()
        else:
            raise ValueError(f"Unsupported Stage 1 mode: {mode}")

        return LLMDocumentUnderstanding(llm1).understand(bundle, profile)

    def _augment_text_annotations(self, annotated_blocks, raw_blocks, understanding):
        if not self._needs_stage_first_text(understanding):
            return annotated_blocks

        stage_blocks = StageFirstRequirementAnnotator(
            understanding.document_id
        ).annotate(raw_blocks)
        stage_block_ids = {block.block_id for block in stage_blocks}
        return [
            block for block in annotated_blocks
            if block.block_id not in stage_block_ids
        ] + stage_blocks

    def _extract_text_criteria(self, raw_blocks, understanding):
        if not self._needs_criteria_text(understanding):
            return []

        tree = HeadingTreeBuilder().build(raw_blocks)
        sections = AbilitySectionExtractor().extract(tree)
        return CriteriaExtractor(understanding.document_id).extract(sections)

    @staticmethod
    def _needs_stage_first_text(understanding) -> bool:
        return any(
            plan.section_type == ModelStructureType.STAGE_FIRST_HIERARCHY
            for plan in understanding.section_build_plans
        )

    @staticmethod
    def _needs_criteria_text(understanding) -> bool:
        return any(
            plan.builder == "CRITERIA_TEXT"
            for plan in understanding.section_build_plans
        )

    def _make_llm_client(self):
        """创建 LLM 客户端（pipeline_v2 自有实现，不依赖旧代码）。"""
        from utils.llm_client import LLMClient
        api_key, base_url, model = self._resolve_llm_config()
        return LLMClient(
            api_key=api_key,
            base_url=base_url,
            model=model,
        )

    def _make_criteria_normalizer(self):
        if self._cfg.criteria_normalizer is not None:
            return self._cfg.criteria_normalizer

        return make_criteria_normalizer(
            api_key=self._cfg.llm_api_key,
            base_url=self._cfg.llm_base_url,
            model=self._cfg.llm_model,
        )

    def _make_stage6_classifier(self):
        if self._cfg.stage6_classifier is not None:
            return self._cfg.stage6_classifier
        if self._cfg.stage6_mode == "rule":
            return None
        if self._cfg.stage6_mode == "llm":
            return LLMSemanticClassifier(self._make_llm_client())
        raise ValueError(f"Unsupported Stage 6 mode: {self._cfg.stage6_mode}")

    def _resolve_llm_config(self) -> tuple[str, str, str]:
        dotenv = _read_dotenv()
        api_key = (
            self._cfg.llm_api_key
            or os.getenv("LLM_API_KEY")
            or dotenv.get("LLM_API_KEY", "")
        )
        base_url = self._resolve_llm_value(
            configured=self._cfg.llm_base_url,
            env_name="LLM_BASE_URL",
            dotenv=dotenv,
            default=_DEFAULT_LLM_BASE_URL,
        )
        model = self._resolve_llm_value(
            configured=self._cfg.llm_model,
            env_name="LLM_MODEL",
            dotenv=dotenv,
            default=_DEFAULT_LLM_MODEL,
        )
        return api_key, base_url, model

    @staticmethod
    def _resolve_llm_value(
        *,
        configured: str,
        env_name: str,
        dotenv: dict[str, str],
        default: str,
    ) -> str:
        if configured and configured != default:
            return configured
        return os.getenv(env_name) or dotenv.get(env_name) or configured or default

    # ── 序列化辅助 ────────────────────────────────────────────────────────────

    def _save(self, filename: str, data) -> str:
        path = self._out / filename
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
        if str(path) not in self._files:
            self._files.append(str(path))
        return str(path)

    def _save_yaml(self, filename: str, data) -> str:
        path = self._out / filename
        with open(path, "w", encoding="utf-8") as f:
            yaml.dump(data, f, allow_unicode=True, sort_keys=False, default_flow_style=False)
        if str(path) not in self._files:
            self._files.append(str(path))
        return str(path)

    @staticmethod
    def _repair_report_to_dict(report) -> dict:
        return {
            "document_id": report.document_id,
            "repair_count": report.repair_count,
            "unresolved_count": report.unresolved_count,
            "repairs": [
                {
                    "rule_id": r.rule_id,
                    "source_table_id": r.source_table_id,
                    "row_index": r.row_index,
                    "confidence": r.confidence,
                    "reason": r.reason,
                    "before": r.before,
                    "after": r.after,
                }
                for r in report.repairs
            ],
            "unresolved": [
                {
                    "rule_id": u.rule_id,
                    "source_table_id": u.source_table_id,
                    "row_index": u.row_index,
                    "confidence": u.confidence,
                    "reason": u.reason,
                    "detail": u.detail,
                }
                for u in report.unresolved
            ],
        }

    @staticmethod
    def _profile_to_dict(profile) -> dict:
        return {
            "document_id": profile.document_id,
            "schema_version": profile.schema_version,
            "document_signals": {
                "has_numbered_headings": profile.document_signals.has_numbered_headings,
                "has_clause_lists": profile.document_signals.has_clause_lists,
                "heading_depth": profile.document_signals.heading_depth,
                "table_count": profile.document_signals.table_count,
                "has_maturity_tier_axis": profile.document_signals.has_maturity_tier_axis,
                "has_weight_values": profile.document_signals.has_weight_values,
            },
            "table_profiles": [
                {
                    "source_table_id": tp.source_table_id,
                    "col_count": tp.col_count,
                    "row_count": tp.row_count,
                    "top_pattern": tp.top_pattern.value,
                    "top_pattern_confidence": tp.top_pattern_confidence,
                    "candidates": [
                        {"pattern": c.pattern.value, "confidence": c.confidence, "evidence": c.evidence}
                        for c in tp.pattern_candidates
                    ],
                }
                for tp in profile.table_profiles
            ],
        }

    @staticmethod
    def _understanding_to_dict(u) -> dict:
        return {
            "document_id": u.document_id,
            "document_class": u.document_class.value,
            "model_structures": [{"type": m.type.value, "source_selectors": m.source_selectors} for m in u.model_structures],
            "scoring": {
                "availability": u.scoring.availability.value,
                "method": u.scoring.method,
                "dependency": u.scoring.dependency,
                "prohibited_inference": u.scoring.prohibited_inference,
            },
            "has_clause_body": u.has_clause_body,
            "clause_body_chapters": u.clause_body_chapters,
            "table_assignments": [
                {"source_table_id": a.source_table_id, "semantic_role": a.semantic_role.value,
                 "normalizer": a.normalization_plan.normalizer, "confidence": a.confidence}
                for a in u.table_assignments
            ],
            "section_build_plans": [
                {"section_id": p.section_id, "section_type": p.section_type.value, "builder": p.builder}
                for p in u.section_build_plans
            ],
        }

    @staticmethod
    def _nt_to_dict(nt) -> dict:
        return {
            "normalized_table_id": nt.normalized_table_id,
            "source_table_id": nt.source_table_id,
            "semantic_role": nt.semantic_role,
            "normalizer_used": nt.normalizer_used,
            "status": nt.normalization_status.value,
            "col_count": len(nt.columns),
            "row_count": len(nt.rows),
            "issues": nt.normalization_issues,
        }

    @staticmethod
    def _report_to_dict(report) -> dict:
        return {
            "document_id": report.document_id,
            "status": report.status.value,
            "errors": [{"code": i.code, "message": i.message, "location": i.location}
                       for i in report.errors()],
            "warnings": [{"code": i.code, "message": i.message, "location": i.location}
                         for i in report.warnings()],
            "metrics": {
                "section_count": report.metrics.section_count,
                "total_node_count": report.metrics.total_node_count,
                "total_requirement_count": report.metrics.total_requirement_count,
                "missing_original_text_count": report.metrics.missing_original_text_count,
                "unhandled_table_count": report.metrics.unhandled_table_count,
            },
        }

    @staticmethod
    def _model_to_dict(model) -> dict:
        sections = []
        for section in model.sections:
            if hasattr(section, "stages"):
                stages_data = []
                for stage in section.stages:
                    domains_data = []
                    for domain in stage.evaluation_domains:
                        subs_data = []
                        for sub in domain.subdomains:
                            reqs_data = [
                                {
                                    "node_id": r.node_id,
                                    "clause_label": r.clause_label,
                                    "original_text": r.requirement.original_text,
                                    "normalized_text": r.requirement.normalized_text,
                                    "source_refs": [
                                        {"source_type": sr.source_type.value,
                                         "page": sr.page,
                                         "bbox": sr.bbox,
                                         "source_table_id": sr.source_table_id,
                                         "row_index": sr.row_index,
                                         "column_id": sr.column_id,
                                         "block_id": sr.block_id,
                                         "heading_path": sr.heading_path,
                                         "clause": sr.clause}
                                        for sr in r.requirement.source_refs
                                    ],
                                }
                                for r in sub.requirements
                            ]
                            subs_data.append({
                                "node_id": sub.node_id,
                                "name": sub.name,
                                "source_clause": sub.source_clause,
                                "requirements": reqs_data,
                            })
                        domains_data.append({
                            "node_id": domain.node_id,
                            "name": domain.name,
                            "subdomains": subs_data,
                        })
                    stages_data.append({
                        "node_id": stage.node_id,
                        "stage_name": stage.stage_name,
                        "stage_code": stage.stage_code,
                        "stage_order": stage.stage_order,
                        "evaluation_domains": domains_data,
                    })
                sections.append({
                    "section_id": section.section_id,
                    "section_type": section.section_type.value,
                    "stages": stages_data,
                })
            elif hasattr(section, "coordinates"):
                coords_data = [
                    {
                        "coordinate_id": c.coordinate_id,
                        "maturity_stage": c.maturity_stage,
                        "maturity_tier": c.maturity_tier,
                        "coverage_breadth": c.coverage_breadth,
                        "coverage_depth": c.coverage_depth,
                        "key_requirements": [
                            {"requirement_id": r.requirement_id,
                             "original_text": r.original_text,
                             "clause_label": r.clause_label,
                             "source_refs": [
                                 {"source_type": sr.source_type.value,
                                  "page": sr.page,
                                  "bbox": sr.bbox,
                                  "source_table_id": sr.source_table_id,
                                  "row_index": sr.row_index,
                                  "column_id": sr.column_id,
                                  "block_id": sr.block_id,
                                  "heading_path": sr.heading_path,
                                  "clause": sr.clause}
                                 for sr in r.source_refs
                             ]}
                            for r in c.key_requirements
                        ],
                        "source_refs": [
                            {"source_type": sr.source_type.value,
                             "page": sr.page,
                             "bbox": sr.bbox,
                             "source_table_id": sr.source_table_id,
                             "row_index": sr.row_index,
                             "column_id": sr.column_id,
                             "block_id": sr.block_id,
                             "heading_path": sr.heading_path,
                             "clause": sr.clause}
                            for sr in c.source_refs
                        ],
                    }
                    for c in section.coordinates
                ]
                sections.append({
                    "section_id": section.section_id,
                    "section_type": section.section_type.value,
                    "coordinates": coords_data,
                })
            elif hasattr(section, "raw_data"):
                sections.append({
                    "section_id": section.section_id,
                    "section_type": section.section_type.value,
                    "data": section.raw_data,
                })

        return {
            "meta": {
                "document_id": model.document_id,
                "schema_version": model.schema_version,
                "document_class": model.document_class,
                "model_structures": model.model_structures,
                "coverage": model.extraction_quality.coverage,
            },
            "assessment_policy": {
                "official_scoring_available": model.assessment_policy.official_scoring_available,
                "source_status": model.assessment_policy.source_status,
                "external_dependency": model.assessment_policy.external_dependency,
                "prohibited_inference": model.assessment_policy.prohibited_inference,
            },
            "generation_policy": {
                "instrument_generation_allowed": model.generation_policy.instrument_generation_allowed,
                "normative_status": model.generation_policy.normative_status,
                "disclaimer": model.generation_policy.disclaimer,
            },
            "sections": sections,
            "extraction_quality": {
                "coverage": model.extraction_quality.coverage,
                "source_table_count": model.extraction_quality.source_table_count,
                "unhandled_table_count": model.extraction_quality.unhandled_table_count,
                "unhandled_table_ids": model.extraction_quality.unhandled_table_ids,
                "source_requirement_count": model.extraction_quality.source_requirement_count,
                "issues": model.extraction_quality.issues,
            },
        }


# ═══════════════════════════════════════════════════════════════════════════
# rebuild_from_canonical() —— 前端"编辑树后重新生成问卷"闭环的后端入口
# ═══════════════════════════════════════════════════════════════════════════

_REBUILT_STAGE_NAMES = [
    "stage4_5", "stage5", "stage6", "stage6_5", "stage7", "stage8", "stage8_6", "stage9", "stage8_7",
]


def rebuild_from_canonical(
    document_id: str,
    canonical_model: dict[str, Any],
    output_dir: str,
    criteria_normalizer: Any | None = None,
    stage6_mode: str = "rule",
) -> RebuildResult:
    """从一份（可能经前端用户编辑的）canonical_source_model 出发，重跑
    Stage 4.5 到 Stage 9，不重新执行 Stage -1~4（不碰原始 PDF/表格数据）。

    canonical_model 只需要是 pipeline.py::_model_to_dict() 产出的同结构
    dict（前端/FastAPI 传进来天然就是这个形状的 JSON）。反序列化、
    Stage 4.5 校验、Stage 5-9 全部复用 Pipeline._run_from_model()——跟
    run() 走的是同一段代码，不是另外重新实现一遍。
    """
    cfg = PipelineConfig(
        document_id=document_id,
        flat_json_path="",
        raw_json_path="",
        output_dir=output_dir,
        criteria_normalizer=criteria_normalizer,
        stage6_mode=stage6_mode,
    )
    pipeline = Pipeline(cfg)
    model = canonical_model_from_dict(canonical_model)
    result = pipeline._run_from_model(model, normalized_tables=None)

    out = Path(output_dir)
    validation_warnings: list[str] = []

    validation_report_path = out / "validation_report.json"
    if validation_report_path.exists():
        vr = json.loads(validation_report_path.read_text(encoding="utf-8"))
        validation_warnings.extend(w["message"] for w in vr.get("warnings", []))

    semantic_validation_path = out / "semantic_validation_report.json"
    if semantic_validation_path.exists():
        sv = json.loads(semantic_validation_path.read_text(encoding="utf-8"))
        validation_warnings.extend(
            issue["message"] for issue in sv.get("issues", [])
            if issue.get("severity") == "warning"
        )

    blueprint_path = out / "assessment_blueprint.yaml"
    if blueprint_path.exists():
        bp = yaml.safe_load(blueprint_path.read_text(encoding="utf-8"))
        # severity=="error"（如 foundation_item_dropped_no_question_text）
        # 已经被 Pipeline._run_from_model() 汇入 result.errors、并让
        # result.success=False——这里只收非 error 的，避免同一条消息在
        # errors 和 warnings 里各出现一次，让调用方误以为"只是警告"。
        validation_warnings.extend(
            issue["message"] for issue in (bp.get("issues") or [])
            if issue.get("severity") != "error"
        )

    return RebuildResult(
        success=result.success,
        artifact_paths=result.output_files,
        validation_errors=result.errors,
        validation_warnings=validation_warnings,
        rebuilt_stages=list(_REBUILT_STAGE_NAMES),
    )
