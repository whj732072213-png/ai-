from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.api.e2e import e2e_router
from app.api.reports import reports_router
from app.api.dashboard import dashboard_router
from app.core.db import init_db

DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"
# 仅隔离浏览器回归子进程指定本轮构建产物，正常启动始终使用默认目录。
if os.environ.get("ATP_BROWSER_TEST_DIST"):
    DIST_DIR = Path(os.environ["ATP_BROWSER_TEST_DIST"]).resolve()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # E2E 执行恢复：平台重启时活跃任务 → interrupted + 孤儿进程清理（失败不阻断启动）
    try:
        from app.e2e.service import recover_interrupted_runs

        recover_interrupted_runs()
    except Exception:  # noqa: BLE001
        pass
    yield


app = FastAPI(title="AutoTest Platform", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.include_router(e2e_router)
app.include_router(reports_router)
app.include_router(dashboard_router)


@app.get("/health")
def health():
    return {"status": "ok"}


# These routes are registered once. A later Vite build does not remount the app.
SPA_AT_STARTUP = (DIST_DIR / "index.html").exists()
if SPA_AT_STARTUP:
    assets_dir = DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/")
    def spa_root():
        return FileResponse(str(DIST_DIR / "index.html"), headers={"Cache-Control": "no-cache"})

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        candidate = (DIST_DIR / full_path).resolve()
        try:
            candidate.relative_to(DIST_DIR.resolve())
        except ValueError:
            return spa_root()
        if candidate.is_file():
            if candidate == (DIST_DIR / "index.html").resolve():
                return spa_root()
            return FileResponse(str(candidate))
        return spa_root()
