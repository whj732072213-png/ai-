"""127 · 覆盖、质量及原件往返。只启动本机临时库，复用七批的订单样本。"""
import argparse
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]


def seed(db):
    from app.models import Document, Project, Requirement, QualityCheck
    from app.quality.service import run_quality_check

    fixtures = runpy.run_path(str(ROOT / "scripts/verify-automation-quality.py"))
    db.add_all([Project(id=101, name="订单中心"), Project(id=102, name="物流服务"),
                Project(id=103, name="票务新项目"), Project(id=104, name="候补订票批量核对"),
                Project(id=105, name="退改设计")])
    db.flush()
    fixtures["api_sample"](db)
    sample = fixtures["quality_sample"](db)
    sample.update(fixtures["coverage_sample"](db))
    # 同名不同项目。先保存整份检查，再用多页局部检查覆盖第一页。
    db.get(Requirement, sample["fresh"]).title = "退款清单跨页核对"
    db.commit()

    def check(pid, scope):
        return run_quality_check(db, project_id=pid, scope=scope)["check_id"]

    sample["full"] = check(101, "all")
    sample["other"] = check(102, "all")
    for _ in range(21):
        check(101, "test_case")
    sample["recent"] = check(101, "requirement")
    # 分别覆盖保存上限和仅有局部报告两种情况。不得用局部报告替代整项目检查。
    for pid, total in ((104, 280), (105, 1)):
        title = "候补订单" if pid == 104 else "改签确认后退还差价"
        doc = Document(project_id=pid, name=title, fmt="text", raw=title, doc_type="prd", content_hash=str(pid) * 20)
        db.add(doc)
        db.flush()
        for index in range(total):
            req = Requirement(project_id=pid, document_id=doc.id, title=f"{title} {index+1}" if pid == 104 else title,
                              description="" if pid == 104 else title, review_status="draft" if pid == 104 else "approved",
                              module_name="售后", reasoning_type="explicit", fingerprint=f"flow-{pid}-{index}")
            db.add(req)
        db.flush()
        sample[f"req{pid}"] = req.id
        sample[f"report{pid}"] = check(pid, "all" if pid == 104 else "requirement")
    sample["count"] = db.query(QualityCheck).count()
    return sample


def verify(temp, out, preview, dist):
    os.chdir(temp)
    for name in list(os.environ):
        if name.startswith("ATP_"):
            del os.environ[name]
    os.environ.update(ATP_DATABASE_URL=f"sqlite:///{temp / 'isolated.db'}", ATP_SECRET_KEY="synthetic-only",
                      ATP_BROWSER_TEST_DIST=str(dist), ATP_LLM_BASE_URL="http://127.0.0.1:1", ATP_LLM_API_KEY="",
                      ATP_ALLURE_RESULTS_DIR=str(temp / "allure"), ATP_E2E_RUNS_ROOT=str(temp / "runs"),
                      PLAYWRIGHT_BROWSERS_PATH=str(ROOT / "e2e-runner/.pw-browsers"))
    sys.path.insert(0, str(ROOT / "backend"))
    import uvicorn
    from app.core.db import SessionLocal, engine, init_db
    from app.main import app
    from app.models import QualityCheck, Execution
    assert Path(engine.url.database).resolve() == temp / "isolated.db"
    init_db()
    with SessionLocal() as db:
        sample = seed(db)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            until = time.monotonic() + 15
            while thread.is_alive() and not server.started and time.monotonic() < until:
                time.sleep(0.05)
            assert server.started
            if preview:
                print(origin + "/reports?project_id=101", json.dumps(sample), flush=True)
                thread.join()
                return
            out.mkdir(parents=True, exist_ok=True)
            subprocess.run(["node", ROOT / "e2e-runner/scripts/verify-quality-flow.mjs",
                            origin, json.dumps(sample), out], check=True, timeout=300)
            with SessionLocal() as db:
                assert db.query(Execution).count() == 4
                assert db.query(QualityCheck).count() == sample["count"] + 1
        finally:
            server.should_exit = True
            thread.join(10)
            engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true", help="查看临时样本，按 Ctrl+C 退出。")
    parser.add_argument("--out", type=Path, help="保存复验截图的目录。")
    parser.add_argument("--dist", type=Path, default=ROOT / "frontend/dist")
    args = parser.parse_args()
    if not (args.dist / "index.html").is_file():
        parser.error("请先构建前端")
    with tempfile.TemporaryDirectory(prefix="atp-quality-") as directory:
        temp = Path(directory).resolve()
        try:
            verify(temp, args.out.resolve() if args.out else temp / "images", args.preview, args.dist.resolve())
        except KeyboardInterrupt:
            pass
