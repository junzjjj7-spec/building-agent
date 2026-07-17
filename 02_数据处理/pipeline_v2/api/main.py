"""
api/main.py
=============
FastAPI 薄封装：前端"编辑 canonical 树 → 重建问卷 → 提交答卷计分"闭环的
后端入口，以及"上传新文档跑完整 pipeline"的异步入口。

核心原则：这一层只做 HTTP 编解码 + 文件读写，不重新实现任何业务逻辑——
真正的活全部委托给已经过测试的纯函数/类：
  - Pipeline / rebuild_from_canonical（pipeline.py）
  - score_assessment（scoring.py）

存储：文件系统 output_all/{document_id}/，不接数据库（P0 范围内的既定
决定，见 memory: frontend-backend-core-progress）。

启动方式（必须在 pipeline_v2 目录下执行，因为 stages/contracts/utils 等
模块用的是相对于这个目录的隐式 sys.path 导入）：
    cd 02_数据处理/pipeline_v2
    uvicorn api.main:app --reload --port 8000
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

PIPELINE_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PIPELINE_ROOT.parent.parent
if str(PIPELINE_ROOT) not in sys.path:
    sys.path.insert(0, str(PIPELINE_ROOT))

import yaml
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from api.document_locks import DocumentBusy, document_write_lock
from api.jobs import get_job, submit_job
from pipeline import Pipeline, PipelineConfig, RebuildResult, rebuild_from_canonical
from scoring import score_assessment
from stages.stage5_normalizer import CriteriaNormalizer

OUTPUT_ALL = PIPELINE_ROOT / "output_all"

_DOCUMENT_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

app = FastAPI(title="pipeline_v2 API", version="0.1.0")

# 本地开发：Vite dev server（默认 5173）跨域调用这个 API（默认 8000）。
# MVP 阶段没有认证/多环境部署，先放开常见本地端口；真正上线前要收紧成
# 实际前端域名的 allowlist，不能带着 "*" 或本地端口白名单上生产。
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── 请求/响应模型 ────────────────────────────────────────────────────────────

class ProcessDocumentRequest(BaseModel):
    document_id: str
    flat_json_path: str
    raw_json_path: str
    stage1_mode: str = "llm"  # "llm" | "fixture"
    stage1_fixture: dict[str, Any] | None = None
    stage6_mode: str = "rule"


class JobAccepted(BaseModel):
    job_id: str
    status: str


class JobStatusResponse(BaseModel):
    job_id: str
    status: str
    result: dict[str, Any] | None = None
    error: str | None = None


class RebuildRequest(BaseModel):
    canonical_model: dict[str, Any] | None = Field(
        default=None,
        description="前端编辑后的 canonical model；不传则用磁盘上现有的 canonical_source_model.yaml 原样重建。",
    )
    stage6_mode: str = "rule"


class ScoreRequest(BaseModel):
    answers: dict[str, Any]


# ── 工具函数 ──────────────────────────────────────────────────────────────

def _document_dir(document_id: str) -> Path:
    """校验 document_id 并解析出它在 output_all/ 下的目录。

    document_id 来自请求（路径参数或 body 字段），不能直接拼路径——
    `../../etc/passwd` 这类值会让 `OUTPUT_ALL / document_id` 逃出
    output_all/ 目录，读到/写到服务器上任意可访问路径（code review
    2026-07-06 指出的真实风险，不是假设）。先用白名单正则挡掉路径
    分隔符/`..`，再 resolve() 后二次确认结果确实是 OUTPUT_ALL 的
    直接子目录（双保险：即使正则以后被改松了，resolve 检查依然兜底）。

    必须是"直接子目录"而不是"resolve 结果落在 OUTPUT_ALL 下即可"——
    否则 document_id="." 会 resolve 成 OUTPUT_ALL 本身，把
    /documents/process 的输出直接写进 output_all/ 根目录（code review
    2026-07-06 第二轮指出）。更麻烦的是 Windows 上 "..."、"...." 这类
    纯点号字符串会被系统解析成当前目录，不是字面量目录名——不是
    linux/mac 上那种可以用字符串规则单独特判的坑，只有基于
    `doc_dir.parent == resolved_root` 的路径关系判断才能连这种平台
    特有的解析行为一起挡住。

    光有 parent 检查还不够：Windows 上 "SME_2024."、"SME_2024.."（合法
    document_id 后面多几个点）会被系统直接解析成 "SME_2024" 本身——
    parent 检查会放行（父目录确实是 OUTPUT_ALL），但这是一个跟真正的
    "SME_2024" 完全同名的物理目录别名（code review 2026-07-06 第三轮
    指出）。这不只是路径问题：如果调用方拿原始 document_id 字符串当
    锁的 key（下面 process/rebuild 两处都是），"SME_2024" 和
    "SME_2024." 会被当成两个不同的文档拿两把不同的锁，实际却写同一个
    物理目录，等于锁没起作用。用 `doc_dir.name == document_id` 挡掉这
    类别名——resolve 后的最终目录名必须跟原始字符串完全一致，不能有
    任何系统级别名转换发生。
    """
    if not _DOCUMENT_ID_RE.match(document_id):
        raise HTTPException(
            status_code=400,
            detail=f"非法 document_id: {document_id!r}（只允许字母、数字、下划线、点、短横线）",
        )
    resolved_root = OUTPUT_ALL.resolve()
    doc_dir = (OUTPUT_ALL / document_id).resolve()
    if doc_dir.parent != resolved_root or doc_dir.name != document_id:
        raise HTTPException(status_code=400, detail=f"非法 document_id: {document_id!r}")
    return doc_dir


def _safe_input_path(raw_path: str, field_name: str) -> str:
    """校验完整 pipeline 处理请求里的输入文件路径限制在仓库根目录下，
    不允许指向系统任意路径——这两个字段目前是"引用服务器本地路径"
    （不是文件上传），在没有认证/授权层的当前阶段，至少先做这一层
    allowlist 兜底。真正的文件上传/已登记文件 ID 机制是后续加固项。
    """
    resolved = (REPO_ROOT / raw_path).resolve() if not Path(raw_path).is_absolute() else Path(raw_path).resolve()
    repo_root_resolved = REPO_ROOT.resolve()
    if resolved != repo_root_resolved and repo_root_resolved not in resolved.parents:
        raise HTTPException(
            status_code=400,
            detail=f"{field_name} 必须指向仓库目录内的文件: {raw_path!r}",
        )
    return str(resolved)


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"文件不存在: {path}")
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _questionnaire_path(doc_dir: Path) -> Path:
    assessment_path = doc_dir / "assessment_questionnaire.yaml"
    if assessment_path.exists():
        return assessment_path
    return doc_dir / "questionnaire.yaml"


def _rebuild_result_to_dict(result: RebuildResult) -> dict[str, Any]:
    return {
        "success": result.success,
        "artifact_paths": result.artifact_paths,
        "validation_errors": result.validation_errors,
        "validation_warnings": result.validation_warnings,
        "rebuilt_stages": result.rebuilt_stages,
    }


# ── 路由 ──────────────────────────────────────────────────────────────────

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/documents")
def list_documents() -> dict[str, list[str]]:
    """列出 output_all/ 下已经跑过 Stage 4 及以后、有 canonical model 的
    文档——前端文档选择器用这个填下拉列表。只列有 canonical_source_model.yaml
    的目录，跳过半途失败、只有部分产物的目录。"""
    if not OUTPUT_ALL.exists():
        return {"document_ids": []}
    document_ids = sorted(
        child.name
        for child in OUTPUT_ALL.iterdir()
        if child.is_dir() and (child / "canonical_source_model.yaml").exists()
    )
    return {"document_ids": document_ids}


@app.post("/documents/process", response_model=JobAccepted, status_code=202)
def process_document(req: ProcessDocumentRequest) -> JobAccepted:
    """跑完整 Stage -1~9（可能调 LLM，耗时较长）。异步：立即返回 job_id，
    前端轮询 GET /jobs/{job_id} 拿结果。

    输入校验（document_id 白名单、路径 allowlist）必须在这里、提交 job
    之前做完，不能放进下面 _run() 闭包——那是在后台线程里跑的，
    HTTPException 到了那里只会变成一条 job.error，前端要等轮询才能
    发现输入是非法的，还丢了 400 该有的语义。

    同 document_id 的写锁同理：必须在提交 job *之前*、在这个主线程里
    非阻塞获取（拿不到立即 409），不能等 worker 线程真正开始跑时才去
    抢——提交 job 到 worker 真正执行之间有调度延迟，那个窗口期里"看起来
    空闲"没有意义，必须从提交的这一刻就把锁攥住，直到任务跑完才释放。

    锁的 key 用 resolve 后的 out_dir（而不是原始 document_id 字符串）：
    `_document_dir()` 已经挡掉了大部分别名，但锁的正确性不应该依赖
    "document_id 校验永远滴水不漏"这个假设——用真正落盘的物理路径当
    key，即使将来冒出校验没覆盖到的别名，同一个物理目录也始终只对应
    同一把锁（code review 2026-07-06 第三轮指出）。
    """
    out_dir = _document_dir(req.document_id)  # 校验 document_id，非法则 400
    flat_json_path = _safe_input_path(req.flat_json_path, "flat_json_path")
    raw_json_path = _safe_input_path(req.raw_json_path, "raw_json_path")

    lock = document_write_lock(str(out_dir))
    try:
        lock.__enter__()
    except DocumentBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    def _run() -> dict[str, Any]:
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            config = PipelineConfig(
                document_id=req.document_id,
                flat_json_path=flat_json_path,
                raw_json_path=raw_json_path,
                output_dir=str(out_dir),
                criteria_normalizer=CriteriaNormalizer(llm_client=None, enabled=False),
                stage6_mode=req.stage6_mode,
                stage1_mode=req.stage1_mode,
            )
            result = Pipeline(config).run(stage1_fixture=req.stage1_fixture)
            return {
                "success": result.success,
                "document_id": result.document_id,
                "output_files": result.output_files,
                "errors": result.errors,
                "validation_status": result.validation_status,
                "section_count": result.section_count,
                "requirement_count": result.requirement_count,
            }
        finally:
            lock.__exit__(None, None, None)

    job_id = submit_job(_run)
    return JobAccepted(job_id=job_id, status="queued")


@app.get("/jobs/{job_id}", response_model=JobStatusResponse)
def job_status(job_id: str) -> JobStatusResponse:
    record = get_job(job_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"未知 job_id: {job_id}")
    return JobStatusResponse(
        job_id=record.job_id,
        status=record.status,
        result=record.result,
        error=record.error,
    )


@app.get("/documents/{document_id}/canonical_model")
def get_canonical_model(document_id: str) -> dict[str, Any]:
    return _load_yaml(_document_dir(document_id) / "canonical_source_model.yaml")


@app.get("/documents/{document_id}/questionnaire")
def get_questionnaire(document_id: str) -> dict[str, Any]:
    """前端问卷页渲染题目用——跟 /documents/{id}/score 读的是同一份文件
    （_questionnaire_path 优先 assessment_questionnaire.yaml），保证前端
    看到的题目和提交作答时后端校验用的是同一份数据。"""
    return _load_yaml(_questionnaire_path(_document_dir(document_id)))


@app.post("/documents/{document_id}/rebuild")
def rebuild(document_id: str, req: RebuildRequest) -> dict[str, Any]:
    """前端"编辑 canonical 树后重新生成问卷"闭环的入口。够快（不调
    LLM，只重跑 Stage 4.5~9），同步返回，不走 job/轮询。

    跟 /documents/process 共用同一把 per-document 写锁（key 用 resolve
    后的 doc_dir，理由同 process 端点）——两者都会写
    output_all/{document_id}，拿不到锁说明有另一个写操作正在跑，直接
    409，不排队等待（rebuild 是同步端点，不该把 HTTP 请求挂在一个可能
    耗时几十秒到几分钟的 process job 后面）。

    磁盘上现有 canonical_source_model.yaml 的读取必须放在拿到锁*之后*
    ——不然如果另一个 process/rebuild 正在写这份文件，这个请求可能读到
    半写的/过期的内容甚至直接解析出错，而不是干净地拿到 409（code
    review 2026-07-06 第三轮指出）。
    """
    doc_dir = _document_dir(document_id)

    try:
        with document_write_lock(str(doc_dir)):
            canonical_model = req.canonical_model
            if canonical_model is None:
                canonical_model = _load_yaml(doc_dir / "canonical_source_model.yaml")
            result = rebuild_from_canonical(
                document_id=document_id,
                canonical_model=canonical_model,
                output_dir=str(doc_dir),
                criteria_normalizer=CriteriaNormalizer(llm_client=None, enabled=False),
                stage6_mode=req.stage6_mode,
            )
    except DocumentBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except HTTPException:
        # _load_yaml 的 404（canonical_source_model.yaml 不存在）要原样
        # 透传，不能被下面兜底的 except Exception 误吞成 422。
        raise
    except Exception as exc:  # noqa: BLE001 - canonical_model 格式非法时转 422，而不是 500
        raise HTTPException(status_code=422, detail=f"canonical_model 解析失败: {exc}") from exc

    return _rebuild_result_to_dict(result)


@app.post("/documents/{document_id}/score")
def score(document_id: str, req: ScoreRequest) -> dict[str, Any]:
    """提交答卷计分闭环的入口。纯计算，不调 LLM，同步返回。"""
    doc_dir = _document_dir(document_id)
    scoring_spec = _load_yaml(doc_dir / "scoring_spec.yaml")
    questionnaire = _load_yaml(_questionnaire_path(doc_dir))

    result = score_assessment(scoring_spec, questionnaire, req.answers)

    return {
        "success": result.success,
        "mode": result.mode,
        "validation_errors": result.validation_errors,
        "foundation_score": result.foundation_score,
        "foundation_max": result.foundation_max,
        "question_scores": result.question_scores,
        "scenario_answers": result.scenario_answers,
        "scenario_level_counts": result.scenario_level_counts,
        "scenario_constraint_level_counts": result.scenario_constraint_level_counts,
        "achieved_level": result.achieved_level,
        "achieved_level_label": result.achieved_level_label,
        "grading_rule_evaluations": result.grading_rule_evaluations,
    }
