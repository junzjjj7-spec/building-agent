"""
api/jobs.py
=============
进程内 job store：完整 pipeline 处理（Stage -1~9，可能调 LLM，耗时几十秒
到几分钟）用 job_id + 轮询（GET /jobs/{id}），不用 WebSocket——这是既定
架构决定（见 memory: frontend-backend-core-progress）。

rebuild_from_canonical() 和 score_assessment() 本身够快（不调 LLM），
在 api/main.py 里走同步端点，不经过这里。

当前只有单进程内存 job store（dict + 线程池），没有持久化、没有跨进程
共享——这跟"文件存储 output_all/{document_id}，暂不上数据库"的既定范围
一致；进程重启后未完成的 job 会丢失，这是薄封装阶段的已知限制，不是本
阶段要解决的问题。
"""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="pipeline-job")
_lock = threading.Lock()


@dataclass
class JobRecord:
    job_id: str
    status: str  # "queued" | "running" | "completed" | "failed"
    created_at: str
    future: Future | None = field(default=None, repr=False)
    result: dict[str, Any] | None = None
    error: str | None = None


_jobs: dict[str, JobRecord] = {}


def submit_job(fn: Callable[[], dict[str, Any]]) -> str:
    """提交一个后台任务，返回 job_id。fn 应返回可 JSON 序列化的 dict。

    先把 JobRecord 注册进 _jobs，再提交到线程池——不能反过来。如果先
    submit 再注册，worker 线程可能在主线程完成注册前就开始跑
    _run_and_record，访问一个还不存在的 _jobs[job_id] 抛 KeyError，
    且这个异常发生在 try 块之外、没人读 Future 的异常，会被静默吞掉，
    job 状态永远卡在初始值——轮询者会一直等到超时。这是实现时用真实
    单测（tests/test_jobs.py）跑出来的间歇性 bug，不是假设的风险。
    """
    job_id = uuid.uuid4().hex
    with _lock:
        _jobs[job_id] = JobRecord(
            job_id=job_id,
            status="queued",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
    future = _executor.submit(_run_and_record, job_id, fn)
    with _lock:
        _jobs[job_id].future = future
    return job_id


def _run_and_record(job_id: str, fn: Callable[[], dict[str, Any]]) -> None:
    with _lock:
        _jobs[job_id].status = "running"
    try:
        result = fn()
        with _lock:
            _jobs[job_id].status = "completed"
            _jobs[job_id].result = result
    except Exception as exc:  # noqa: BLE001 - 任务里的任何异常都要能在轮询里看到
        with _lock:
            _jobs[job_id].status = "failed"
            _jobs[job_id].error = str(exc)


def get_job(job_id: str) -> JobRecord | None:
    with _lock:
        return _jobs.get(job_id)
