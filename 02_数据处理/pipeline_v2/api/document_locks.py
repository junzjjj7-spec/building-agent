"""
api/document_locks.py
========================
per-document 写锁：/documents/process（跑完整 pipeline）和
/documents/{id}/rebuild 都会写 output_all/{document_id}，两者若同时
落在同一个 document_id 上，产物会交错写入。这里只做"忙则拒绝"
（非阻塞获取，拿不到立即报 409），不做排队等待——rebuild 本身要同步
返回给前端，不应该让 HTTP 请求长时间挂起等另一个可能耗时几十秒到几分钟
的 process job 跑完。

只在单进程内有效（in-process dict + Lock），跟 api/jobs.py 的 job store
是同一个范围假设：当前 P0 是单进程部署，多进程/多副本部署需要换成
跨进程锁（比如文件锁或 Redis），不在这次范围内。
"""

from __future__ import annotations

import threading

_registry_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


class DocumentBusy(Exception):
    """指定 document_id 当前有另一个写操作正在进行。"""


def _get_lock(document_id: str) -> threading.Lock:
    with _registry_guard:
        lock = _locks.get(document_id)
        if lock is None:
            lock = threading.Lock()
            _locks[document_id] = lock
        return lock


class document_write_lock:
    """非阻塞的 per-document 写锁上下文管理器。

    支持两种用法：
      - 同步端点：`with document_write_lock(document_id): ...`
      - 异步 job：在提交任务*之前*的主线程里手动 `__enter__()`（非阻塞
        获取，拿不到立即抛 DocumentBusy，转 409），把这个已持有的锁对象
        传给后台任务，任务跑完在 finally 里手动 `__exit__()`。不能等
        任务真正开始执行时才在后台线程里获取锁——从"提交 job"到
        "worker 线程真正开始跑"之间有调度延迟，那个窗口期里检测"是否
        空闲"没意义，必须在提交前就把锁攥在手里。
    """

    def __init__(self, document_id: str):
        self._document_id = document_id
        self._lock = _get_lock(document_id)

    def __enter__(self) -> "document_write_lock":
        if not self._lock.acquire(blocking=False):
            raise DocumentBusy(
                f"document_id={self._document_id!r} 正在被另一个操作写入，请稍后重试"
            )
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._lock.release()
