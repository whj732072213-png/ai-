"""N0 夜间隔离保护验证：测试进程/后台线程/LLM/旧脚本/构建都不得触碰正式环境。

运行 pytest 时 conftest 已在导入 app 前把 `ATP_DATABASE_URL` 指向会话临时 DB、清空 LLM Key、
把 Allure/E2E 根目录指向临时目录，并挂载正式 DB/storage 会话守卫；本文件验证这些隔离真实生效。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from pydantic import BaseModel

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
FORMAL_DB = (BACKEND_DIR / "storage" / "autotest.db").resolve()
FORMAL_DB_URL = f"sqlite:///{FORMAL_DB}"
PACKAGE_JSON = REPO_ROOT / "frontend" / "package.json"


class _Probe(BaseModel):
    ok: bool = True


def _formal_db_fingerprint() -> dict:
    if not FORMAL_DB.exists():
        return {"exists": False}  # 干净 checkout 下同样禁止意外创建正式库
    digest = hashlib.sha256()
    with FORMAL_DB.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    stat = FORMAL_DB.stat()
    return {"sha256": digest.hexdigest(), "size": stat.st_size, "mtime": stat.st_mtime}


def _sqlite_target(url: str) -> Path:
    from sqlalchemy.engine import make_url

    database = make_url(url).database or ""
    return Path(database).resolve()


def test_pytest_environment_isolated_before_app_import():
    from app.core.config import settings

    isolated = _sqlite_target(settings.database_url)
    assert isolated != FORMAL_DB, f"测试 DB 不得指向正式库：{isolated}"
    assert str(isolated).startswith(str(Path(os.environ["ATP_DATABASE_URL"]).parent.parent)) or "atp-pytest-isolation-" in str(isolated)
    assert "atp-pytest-isolation-" in str(isolated)

    assert settings.llm_api_key == ""
    assert settings.llm_base_url == "http://127.0.0.1:9/v1"
    assert settings.llm_embedding_model == ""
    assert settings.allow_private_networks is False
    assert settings.secret_key == "synthetic-pytest-isolation"

    # 环境变量基础隔离（allure 还会被既有 autouse fixture 每测试重定向到 tmp_path，故查环境变量）。
    for env_key, expected_name in (
        ("ATP_ALLURE_RESULTS_DIR", "allure-results"),
        ("ATP_E2E_RUNS_ROOT", "e2e-runs"),
    ):
        path = Path(os.environ[env_key]).resolve()
        assert "atp-pytest-isolation-" in str(path) and path.name == expected_name
        assert not str(path).startswith(str((BACKEND_DIR / "storage").resolve()))
    e2e_root = Path(settings.e2e_runs_root).resolve()
    assert "atp-pytest-isolation-" in str(e2e_root) and e2e_root.name == "e2e-runs"
    assert not str(e2e_root).startswith(str((BACKEND_DIR / "storage").resolve()))


def test_all_module_level_sessionlocal_bind_to_isolated_db():
    from app.core.config import settings
    from app.core import cache, llm_client, settings_store
    from app.e2e import service as e2e_service
    from app.evaluation import service as evaluation_service
    from app.runner import test_engine

    expected = settings.database_url
    isolated = _sqlite_target(expected)
    assert isolated != FORMAL_DB
    modules = {
        "core.cache": cache,
        "core.llm_client": llm_client,
        "core.settings_store": settings_store,
        "e2e.service": e2e_service,
        "evaluation.service": evaluation_service,
        "runner.test_engine": test_engine,
    }
    for name, module in modules.items():
        factory = getattr(module, "SessionLocal")
        with factory() as db:
            url = str(db.get_bind().url)
        target = _sqlite_target(url)
        assert target != FORMAL_DB, f"{name}.SessionLocal 指向正式库：{target}"
        # 核心/评测/LLM/缓存/设置/执行服务必须绑定会话隔离库；个别模块（如 runner.test_engine）
        # 可能被其他测试用临时 contract DB 重绑，只要求始终位于 pytest 临时目录、绝不指正式库。
        if name != "runner.test_engine":
            assert url == expected, f"{name}.SessionLocal 未绑定测试隔离 DB：{url}"
        assert "pytest-of-" in str(target) or "atp-pytest-isolation-" in str(target)


def test_llm_without_key_fails_fast_and_never_reads_formal_config():
    from app.core import llm_client
    from app.core.llm_client import LLMUnavailableError, llm_signature

    config = llm_client._resolve_config()
    assert config["api_key"] == ""
    assert config["base_url"] == "http://127.0.0.1:9/v1"
    assert config["embedding_model"] == ""
    signature = llm_signature()
    assert signature["model"] == config["model"]
    with pytest.raises(LLMUnavailableError):
        llm_client.call_structured("n0-probe-system", "n0-probe-user", _Probe, operation_id="n0-no-key", use_cache=False)


def test_background_evaluation_thread_writes_isolated_db_only():
    """真实后台线程（无 LLM、无 stub）执行评测：必须通过顶层 SessionLocal 写入临时 DB，正式 DB 不变。"""
    import threading

    from sqlalchemy import select

    from app.core.db import Base, SessionLocal, engine
    from app.evaluation import service as evaluation_service
    from app.evaluation.schemas import EvaluationRunIn
    from app.models import EvaluationRun, EvaluationSampleResult, Project, TestCase, TestPoint

    before = _formal_db_fingerprint()
    Base.metadata.create_all(engine)  # 仅作用于 conftest 临时 DB

    with SessionLocal() as db:
        project = Project(name=f"N0 隔离后台线程项目-{id(db)}")
        db.add(project)
        db.flush()
        point = TestPoint(
            project_id=project.id,
            title="N0 隔离测试点",
            source="requirement",
            fingerprint=f"n0-isolation-point-{id(db)}",
        )
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=project.id,
            test_point_id=point.id,
            name="N0 隔离用例",
            steps=["打开页面", "提交表单"],
            expected_result="审批状态变为已提交并生成员工账号记录",
            case_type="functional",
            status="approved",
        )
        db.add(case)
        db.commit()
        project_id, case_id = project.id, case.id

    with SessionLocal() as db:
        run, error = evaluation_service.create_run(
            db,
            EvaluationRunIn(
                project_id=project_id,
                source_type="manual_selection",
                case_ids=[case_id],
                name="N0 后台线程隔离验证",
            ),
        )
        assert error is None and run is not None
        run_id = run.id
        result, status_code = evaluation_service.execute_run(db, run_id, wait=False)
        assert status_code == 200 and result["ok"] is True and result["status"] == "running"

    # 后台线程由模块顶层 SessionLocal 驱动；轮询临时 DB，正式 DB 完全不动。
    deadline = time.time() + 20
    status = None
    while time.time() < deadline:
        with SessionLocal() as db:
            row = db.get(EvaluationRun, run_id)
            status = row.status if row else None
            if status == "completed":
                samples = db.execute(select(EvaluationSampleResult).where(EvaluationSampleResult.run_id == run_id)).scalars().all()
                assert len(samples) == 1
                break
        if status == "failed":
            break
        time.sleep(0.1)
    assert status == "completed", f"后台线程未在隔离 DB 中完成：status={status}"
    assert _formal_db_fingerprint() == before, "后台线程触碰了正式 DB"
    # 清理可能尚未结束的线程（正常情况下已结束）。
    for thread in threading.enumerate():
        if thread is not threading.main_thread() and thread.is_alive():
            thread.join(timeout=2)


def test_build_supports_isolated_output_dir_without_touching_default_dist():
    pkg = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    for name in ("build", "build:only"):
        assert "ATP_BUILD_OUT_DIR" in pkg["scripts"][name], f"{name} 未支持隔离构建输出目录"
        assert "vite build" in pkg["scripts"][name]
    # 默认（未设置环境变量）仍输出到 dist；现有门禁顺序/关键字保持。
    assert "--outDir \"${ATP_BUILD_OUT_DIR:-dist}\"" in pkg["scripts"]["build"]
    assert "npm run check:evaluation-contract" in pkg["scripts"]["build"]


def test_seed_script_refuses_missing_or_formal_database():
    script = REPO_ROOT / "scripts" / "seed-eval-audit-sandbox.py"
    base_env = {key: value for key, value in os.environ.items() if not key.startswith("ATP_")}
    base_env["PATH"] = os.environ.get("PATH", "")

    missing = subprocess.run(
        [sys.executable, str(script)], cwd=str(BACKEND_DIR), env=base_env, capture_output=True, text=True, timeout=60
    )
    assert missing.returncode == 2, f"{missing.stdout}\n{missing.stderr}"
    assert "必须显式设置 ATP_DATABASE_URL" in missing.stderr

    formal_env = dict(base_env)
    formal_env["ATP_DATABASE_URL"] = FORMAL_DB_URL
    formal = subprocess.run(
        [sys.executable, str(script)], cwd=str(BACKEND_DIR), env=formal_env, capture_output=True, text=True, timeout=60
    )
    assert formal.returncode == 2, f"{formal.stdout}\n{formal.stderr}"
    assert "正式库" in formal.stderr and "拒绝运行" in formal.stderr


@pytest.mark.node_contract
def test_legacy_evaluation_browser_scripts_require_safe_target_and_opt_in():
    node = shutil.which("node")
    assert node, "Node 20.11+/22 required for node_contract tests"
    scripts_dir = REPO_ROOT / "e2e-runner" / "scripts"
    base_env = {key: value for key, value in os.environ.items() if not key.startswith("ATP_")}
    base_env["PATH"] = os.environ.get("PATH", "")

    # 写操作脚本：默认 8100 但未 opt-in → 拒绝；指向正式端口 8000 → 拒绝（即使 opt-in）。
    for script_name, opt_in in (
        ("evaluation-truth-audit.mjs", "ATP_ALLOW_E2E_WRITE"),
        ("evaluation-manual-demo.mjs", "ATP_ALLOW_E2E_DEMO"),
    ):
        no_opt_in = subprocess.run(
            [node, str(scripts_dir / script_name)], cwd=str(REPO_ROOT / "e2e-runner"), env=base_env,
            capture_output=True, text=True, timeout=60,
        )
        assert no_opt_in.returncode == 2, f"{script_name} 未 opt-in 应拒绝：{no_opt_in.stdout}\n{no_opt_in.stderr}"
        assert opt_in in (no_opt_in.stdout + no_opt_in.stderr)

        prod_env = dict(base_env, **{opt_in: "1"})
        prod = subprocess.run(
            [node, str(scripts_dir / script_name), "http://127.0.0.1:8000"],
            cwd=str(REPO_ROOT / "e2e-runner"), env=prod_env, capture_output=True, text=True, timeout=60,
        )
        assert prod.returncode == 2, f"{script_name} 指向 8000 应拒绝：{prod.stdout}\n{prod.stderr}"
        assert "8000" in (prod.stdout + prod.stderr)

    # 只读截图脚本：指向正式端口 8000 也拒绝（默认沙箱 8100 不在此测试启动）。
    readonly_env = dict(base_env, ATP_SANDBOX_URL="http://127.0.0.1:8000")
    readonly = subprocess.run(
        [node, str(scripts_dir / "manual-v4-eval-capture.mjs")],
        cwd=str(REPO_ROOT / "e2e-runner"), env=readonly_env, capture_output=True, text=True, timeout=60,
    )
    assert readonly.returncode == 2, f"manual-v4 指向 8000 应拒绝：{readonly.stdout}\n{readonly.stderr}"
    assert "8000" in (readonly.stdout + readonly.stderr)


def test_storage_snapshot_detects_same_length_rewrite_and_ignores_runtime_noise(tmp_path, monkeypatch):
    from tests import conftest as guard

    monkeypatch.setattr(guard, "_FORMAL_STORAGE", tmp_path)
    monkeypatch.setattr(guard, "_FORMAL_DB", tmp_path / "autotest.db")
    asset = tmp_path / "sample.txt"
    asset.write_bytes(b"aaaa")
    before = guard._formal_snapshot()
    (tmp_path / "platform.log").write_bytes(b"log")
    assert guard._snapshot_diff(before, guard._formal_snapshot()) == []
    asset.write_bytes(b"bbbb")
    diffs = guard._snapshot_diff(before, guard._formal_snapshot())
    assert len(diffs) == 1 and "sample.txt" in diffs[0]
