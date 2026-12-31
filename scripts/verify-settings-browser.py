"""在本机独立库中核对项目、AI 配置和需求原句。模型连通性回执由浏览器模拟。"""
import argparse
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parents[1]


def verify(temp: Path, dist: Path, out: Path):
    # 即使启动者使用了日常环境变量，也不能带入本次临时演练。
    os.chdir(temp)
    for name in list(os.environ):
        if name.upper().startswith("ATP_"):
            del os.environ[name]
    db = temp / "settings.sqlite3"
    os.environ.update(
        ATP_DATABASE_URL="sqlite:///" + str(db), ATP_BROWSER_TEST_DIST=str(dist),
        ATP_SECRET_KEY=secrets.token_urlsafe(32), ATP_LLM_API_KEY="", ATP_LLM_BASE_URL="http://127.0.0.1:1",
        ATP_E2E_RUNS_ROOT=str(temp / "runs"), ATP_ALLURE_RESULTS_DIR=str(temp / "allure"),
        PLAYWRIGHT_BROWSERS_PATH=str(ROOT / "e2e-runner/.pw-browsers"),
    )
    sys.path.insert(0, str(ROOT / "backend"))
    import uvicorn
    from app.core.db import engine
    from app.main import app, SPA_AT_STARTUP

    if Path(engine.url.database).resolve() != db or not SPA_AT_STARTUP:
        raise RuntimeError("请确认独立演练库和前端构建")

    # 临时后端专用标记。测试入口即使被误传其他本机地址，也不能在那里写入样例。
    marker = secrets.token_hex(20)

    @app.middleware("http")
    async def fixture(request, call_next):
        response = await call_next(request)
        if request.url.path == "/health":
            response.headers["X-Settings-Fixture"] = marker
        return response

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = "http://127.0.0.1:" + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, proxy_headers=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 45
            while not server.started:
                if not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("独立服务未就绪")
                time.sleep(0.05)
            subprocess.run(
                ["node", ROOT / "e2e-runner/scripts/verify-settings.mjs", out, origin],
                env={**os.environ, "SETTINGS_FIXTURE": marker}, check=True, timeout=320,
            )
        finally:
            server.should_exit = True
            thread.join(12)
            engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="复验截图和结果目录，留空时只存于临时目录。")
    parser.add_argument("--dist", type=Path, default=ROOT / "frontend/dist")
    args = parser.parse_args()
    dist = args.dist.resolve()
    if not (dist / "index.html").is_file():
        parser.error("请先构建前端")
    here = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="atp-settings-") as folder:
        base = Path(folder).resolve()
        try:
            verify(base, dist, args.out.resolve() if args.out else base / "screenshots")
        finally:
            os.chdir(here)
