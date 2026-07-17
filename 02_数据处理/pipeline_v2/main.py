"""
main.py
========
一键启动：单端口同时提供后端 API 和前端界面，不需要分别开两个终端。

跟 `uvicorn api.main:app --reload` + `npm run dev` 的两进程开发模式并存，
不冲突——需要前端热更新时继续用那套；只是想直接把整个工具跑起来看效果，
用这个。

用法：
    cd 02_数据处理/pipeline_v2
    python main.py
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT / "frontend"
DIST_DIR = FRONTEND_DIR / "dist"


def _dist_is_stale() -> bool:
    """只检查"存在"不够——实测发现旧的 dist/ 可能是几次前端改动之前的产物，
    静默展示过期界面还不报错。用 mtime 比较：dist/index.html 比 src/ 下任意
    源文件都新，才认为不需要重新构建。"""
    index_html = DIST_DIR / "index.html"
    if not index_html.exists():
        return True
    dist_mtime = index_html.stat().st_mtime
    src_dir = FRONTEND_DIR / "src"
    return any(
        f.stat().st_mtime > dist_mtime
        for f in src_dir.rglob("*")
        if f.is_file()
    )


def _ensure_frontend_built() -> None:
    # 同步阻塞调用（check=True），npm build 跑完才会往下走到 uvicorn.run()——
    # 所以 Windows 下 shell=True 不会有"Ctrl+C 杀不干净子进程"的坑（那个坑
    # 只在子进程是常驻的情况下才会出现，比如换成 npm run dev 这种不会退出
    # 的进程）。以后如果有人把这个函数改成异步/常驻子进程，要重新考虑子
    # 进程生命周期管理。
    if not _dist_is_stale():
        return
    print("前端未构建或已过期，正在执行 npm run build ...")
    subprocess.run(
        ["npm", "run", "build"],
        cwd=FRONTEND_DIR,
        shell=(sys.platform == "win32"),
        check=True,
    )


def _open_browser_later(url: str, delay: float = 1.5) -> None:
    def _open() -> None:
        time.sleep(delay)
        webbrowser.open(url)

    threading.Thread(target=_open, daemon=True).start()


def _mount_frontend(app) -> None:
    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    @app.get("/{full_path:path}")
    def _spa(full_path: str):
        # 防路径穿越：解析后必须仍在 DIST_DIR 内，跟 api/main.py 的
        # _document_dir() 用同一套 resolve()-based 检查方式。
        candidate = (DIST_DIR / full_path).resolve()
        dist_resolved = DIST_DIR.resolve()
        if dist_resolved not in candidate.parents and candidate != dist_resolved:
            raise HTTPException(status_code=404)
        # 不写死 favicon.svg/icons.svg 这类具体文件名——用"这个路径在 dist/
        # 里是否真实存在"通用判断，不存在才落回 index.html（SPA 前端路由
        # createWebHistory() 需要的 fallback：/canonical、/questionnaire 等
        # 深层路由本来就不对应任何物理文件）。
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(DIST_DIR / "index.html")


if __name__ == "__main__":
    _ensure_frontend_built()

    from api.main import app  # api/main.py 自己会把 pipeline_v2 根目录塞进 sys.path

    _mount_frontend(app)
    _open_browser_later("http://localhost:8000")

    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
