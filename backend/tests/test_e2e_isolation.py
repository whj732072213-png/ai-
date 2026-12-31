"""B1 存储隔离/备份副本/进程归属回归（P1-01、ADD-P1-01-A）。

覆盖：
- e2e_runs_root 配置化后生产/沙箱同 run_id 目录互不覆盖；
- 历史证据读回退 legacy 根，写/清理只用当前根；
- owner.json 校验（PID/启动时间/实例根/命令行/任务文件）；
- 恢复逻辑只杀可验证归属的进程，沙箱备份库中的生产 PID 不杀；
- 沙箱脚本显式设置证据根并在备份后净化活跃副本。
"""
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.core.config import settings
from app.core.db import Base
from app.e2e import paths, process_owner, service
from app.e2e.runner_manager import kill_tree
from app.models import E2ERun

ROOT = Path(__file__).resolve().parents[2]


def _file_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/iso.db", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(service, "_session_factory", factory)
    return factory


def test_runs_root_configurable_and_isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "e2e_runs_root", str(tmp_path / "prod"))
    prod = paths.ensure_run_dir(7)
    (prod / "task.json").write_text("prod", encoding="utf-8")

    monkeypatch.setattr(settings, "e2e_runs_root", str(tmp_path / "sandbox"))
    sandbox = paths.ensure_run_dir(7)
    (sandbox / "task.json").write_text("sandbox", encoding="utf-8")

    assert prod != sandbox
    assert (prod / "task.json").read_text(encoding="utf-8") == "prod"  # 同 run_id 互不覆盖
    assert (sandbox / "task.json").read_text(encoding="utf-8") == "sandbox"
    assert paths.run_dir(7) == sandbox


def test_default_runs_root_keeps_legacy_path(monkeypatch):
    monkeypatch.setattr(settings, "e2e_runs_root", "")
    assert paths.runs_root() == paths.LEGACY_RUNS_ROOT


def test_safe_artifact_falls_back_to_legacy_readonly(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "e2e_runs_root", str(tmp_path / "new"))
    legacy = tmp_path / "legacy"
    monkeypatch.setattr(paths, "LEGACY_RUNS_ROOT", legacy)
    legacy_run = legacy / "run-3"
    legacy_run.mkdir(parents=True)
    artifact = legacy_run / "shot.png"
    artifact.write_bytes(b"png")

    assert paths.safe_artifact_path(3, "shot.png") == artifact.resolve()
    # 写目录只落当前根，不写 legacy
    current = paths.ensure_run_dir(3)
    assert current.parent == (tmp_path / "new").resolve()
    assert not (legacy_run / "task.json").exists()
    # 路径穿越仍拒绝
    assert paths.safe_artifact_path(3, "../../etc/passwd") is None
    assert paths.safe_artifact_path(3, "missing.png") is None


def test_owner_requires_pid_start_time_command_and_task_file(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "e2e_runs_root", str(tmp_path / "runs"))
    monkeypatch.setattr(process_owner, "process_started_at", lambda pid: "START-1")
    monkeypatch.setattr(
        process_owner,
        "process_command",
        lambda pid: "node /repo/e2e-runner/src/main.mjs --task-file /runs/run-5/task.json",
    )
    task_file = paths.run_dir(5) / "task.json"
    process_owner.record_owner(5, "runner", 12345, task_file=task_file)

    assert process_owner.runner_owned(5, 12345, task_file) is True
    assert process_owner.runner_owned(5, 12345, paths.run_dir(5) / "other.json") is False
    assert process_owner.runner_owned(5, 99999, task_file) is False

    # PID 复用：启动时间变化 → 拒绝
    monkeypatch.setattr(process_owner, "process_started_at", lambda pid: "START-2")
    assert process_owner.runner_owned(5, 12345, task_file) is False


def test_chromium_owner_accepts_chromium_or_chrome(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "e2e_runs_root", str(tmp_path / "runs"))
    monkeypatch.setattr(process_owner, "process_started_at", lambda pid: "T")
    monkeypatch.setattr(process_owner, "process_command", lambda pid: "/tmp/Chromium Helper")
    process_owner.record_owner(6, "chromium", os.getpid())
    assert process_owner.chromium_owned(6, os.getpid()) is True

    monkeypatch.setattr(process_owner, "process_command", lambda pid: "/tmp/chrome --headless")
    assert process_owner.chromium_owned(6, os.getpid()) is True

    monkeypatch.setattr(process_owner, "process_command", lambda pid: "python app.py")
    assert process_owner.chromium_owned(6, os.getpid()) is False


def test_recovery_does_not_kill_unowned_copied_pids(tmp_path, monkeypatch):
    factory = _file_db(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "e2e_runs_root", str(tmp_path / "sandbox-runs"))
    db = factory()
    run = E2ERun(status="running", runner_pid=11111, chromium_pid=22222)
    db.add(run)
    db.commit()
    run_id = run.id
    db.close()

    killed = []
    monkeypatch.setattr(service, "kill_tree", lambda pid: killed.append(pid))
    service.recover_interrupted_runs()

    db = factory()
    recovered = db.get(E2ERun, run_id)
    assert recovered.status == "interrupted"
    assert killed == []  # 无 owner 文件（沙箱副本）→ 不杀生产 PID
    db.close()


def test_recovery_kills_only_owned_processes(tmp_path, monkeypatch):
    factory = _file_db(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "e2e_runs_root", str(tmp_path / "runs"))
    monkeypatch.setattr(process_owner, "process_started_at", lambda pid: "T")
    monkeypatch.setattr(process_owner, "process_command", lambda pid: "node e2e-runner/src/main.mjs Chromium")
    db = factory()
    run = E2ERun(status="running", runner_pid=os.getpid(), chromium_pid=os.getpid())
    db.add(run)
    db.commit()
    run_id = run.id
    db.close()

    task_file = paths.run_dir(run_id) / "task.json"
    process_owner.record_owner(run_id, "runner", os.getpid(), task_file=task_file)
    process_owner.record_owner(run_id, "chromium", os.getpid())

    killed = []
    monkeypatch.setattr(service, "kill_tree", lambda pid: killed.append(pid))
    service.recover_interrupted_runs()

    assert killed == [os.getpid(), os.getpid()]  # 可验证归属的 runner + chromium
    db = factory()
    assert db.get(E2ERun, run_id).status == "interrupted"
    db.close()


def test_cleanup_only_current_root(monkeypatch, tmp_path):
    factory = _file_db(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "e2e_runs_root", str(tmp_path / "current"))
    legacy = tmp_path / "legacy"
    monkeypatch.setattr(paths, "LEGACY_RUNS_ROOT", legacy)

    db = factory()
    run = E2ERun(status="passed", finished_at=datetime.now(timezone.utc) - timedelta(days=60))
    db.add(run)
    db.commit()
    run_id = run.id
    db.close()

    current_dir = paths.ensure_run_dir(run_id)
    (current_dir / "evidence.txt").write_text("current", encoding="utf-8")
    legacy_dir = legacy / f"run-{run_id}"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "evidence.txt").write_text("legacy", encoding="utf-8")

    service._cleanup_old_artifacts()

    assert not current_dir.exists()
    assert legacy_dir.exists()  # 沙箱清理不得删 legacy/生产证据


def test_kill_tree_terminates_process_group():
    """P2-09：Runner 独立进程组可终止；已退出 PID 不报错。"""
    proc = subprocess.Popen(["sh", "-c", "sleep 30 & wait"], start_new_session=True)
    kill_tree(proc.pid, grace_seconds=0.2)
    assert proc.wait(timeout=5) is not None
    kill_tree(proc.pid, grace_seconds=0.1)  # 已退出：幂等、无异常


def test_sandbox_script_sets_runs_root_and_sanitizes_copy():
    text = (ROOT / "scripts" / "start-e2e-sandbox.sh").read_text(encoding="utf-8")
    assert 'ATP_E2E_RUNS_ROOT="$RUNS"' in text
    assert 'RUNS="$SANDBOX_DIR/e2e-runs"' in text
    assert "UPDATE e2e_run" in text
    assert "runner_pid = NULL" in text and "chromium_pid = NULL" in text
