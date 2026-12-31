"""测试隔离兜底 + Node 契约测试环境门禁（N0 夜间加固）。

N0 隔离（在任何 app 模块/数据库连接加载之前执行）：
1. 在 pytest 收集测试模块前设置 `ATP_*` 环境变量（pydantic-settings 环境变量优先于 backend/.env）：
   - `ATP_DATABASE_URL` → pytest 会话临时 SQLite（不是正式 `backend/storage/autotest.db`）；
   - `ATP_LLM_API_KEY=""`、`ATP_LLM_BASE_URL=http://127.0.0.1:9/v1`、`ATP_LLM_EMBEDDING_MODEL=""`、
     `ATP_ALLOW_PRIVATE_NETWORKS=false`（无真实付费模型/外网调用）；
   - `ATP_ALLURE_RESULTS_DIR` / `ATP_E2E_RUNS_ROOT` → 会话临时目录；`ATP_SECRET_KEY` 合成值；
   - `ATP_BUILD_OUT_DIR` 不在此处设置（构建由调用方显式隔离，避免误改正式 dist）。
   app 模块随后导入时，模块顶层 `SessionLocal`（后台线程/LLM 配置读取/缓存等）都绑定到临时 DB。
2. 会话级守卫 `pytest_sessionfinish`：记录并在会话结束时比较正式 DB（sha256/size/mtime）与正式 storage
   文件清单（忽略运行日志/pid/SQLite WAL/SHM）；任何测试泄漏到正式 DB/storage 会使会话失败。
3. 保留既有 `_isolate_allure_results`（每测试 Allure 目录重定向临时）与 Node 门禁逻辑，不改变断言/严格度。

Node 门禁说明（既有）：仅对显式标记 `node_contract` 的测试生效；Node 环境不满足时保留 1 项明确环境失败、
其余 Node 测试不执行并列出数量（非 skip/xfail）；纯 Python 测试照常运行。
"""
from __future__ import annotations

import atexit
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

# ---------------------------------------------------------------------------
# 0) 隔离环境必须在导入任何 app 模块之前设置（pytest 加载 conftest 早于测试模块）
# ---------------------------------------------------------------------------
_TESTS_DIR = Path(__file__).resolve().parent
_BACKEND_DIR = _TESTS_DIR.parent
_FORMAL_DB = (_BACKEND_DIR / "storage" / "autotest.db").resolve()
_FORMAL_STORAGE = (_BACKEND_DIR / "storage").resolve()
_ISOLATION_ROOT = Path(tempfile.mkdtemp(prefix="atp-pytest-isolation-")).resolve()
_ISOLATED_DB = _ISOLATION_ROOT / "tests.db"
_ISOLATED_DB.parent.mkdir(parents=True, exist_ok=True)

os.environ.update(
    {
        "ATP_DATABASE_URL": f"sqlite:///{_ISOLATED_DB}",
        "ATP_LLM_API_KEY": "",
        "ATP_LLM_BASE_URL": "http://127.0.0.1:9/v1",
        "ATP_LLM_EMBEDDING_MODEL": "",
        "ATP_ALLOW_PRIVATE_NETWORKS": "false",
        "ATP_SECRET_KEY": "synthetic-pytest-isolation",
        "ATP_ALLURE_RESULTS_DIR": str(_ISOLATION_ROOT / "allure-results"),
        "ATP_E2E_RUNS_ROOT": str(_ISOLATION_ROOT / "e2e-runs"),
    }
)

import pytest  # noqa: E402



# 正式隔离：临时 DB 路径必须与正式库不同（防止配置被 .env/外部环境覆盖成生产库）。
_FORMAL_DB_URL = f"sqlite:///{_FORMAL_DB}"
assert str(_ISOLATED_DB) != str(_FORMAL_DB), "pytest 临时 DB 不得指向正式库"
assert os.environ["ATP_DATABASE_URL"] != _FORMAL_DB_URL
assert os.environ["ATP_LLM_API_KEY"] == ""


def _formal_snapshot() -> dict:
    """正式 DB/storage 指纹：忽略运行日志、pid 与 SQLite WAL/SHM 瞬态文件。"""
    ignored_names = {"platform.log", "platform.pid"}
    ignored_suffixes = (".db-wal", ".db-shm")
    files: dict[str, tuple[int, str]] = {}
    if _FORMAL_STORAGE.is_dir():
        for path in sorted(_FORMAL_STORAGE.rglob("*")):
            if not path.is_file():
                continue
            if path.name in ignored_names or path.name.endswith(ignored_suffixes):
                continue
            if path == _FORMAL_DB:
                continue  # 下方单独比较数据库
            with path.open("rb") as handle:
                files[str(path.relative_to(_FORMAL_STORAGE))] = (
                    path.stat().st_size, hashlib.file_digest(handle, "sha256").hexdigest()
                )
    db = {
        "sha256": None,
        "size": None,
        "mtime": None,
    }
    if _FORMAL_DB.is_file():
        digest = hashlib.sha256()
        with _FORMAL_DB.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        db = {"sha256": digest.hexdigest(), "size": _FORMAL_DB.stat().st_size, "mtime": _FORMAL_DB.stat().st_mtime}
    return {"db": db, "files": files}


def _snapshot_diff(before: dict, after: dict) -> list[str]:
    diffs: list[str] = []
    if before["db"] != after["db"]:
        diffs.append(f"正式 DB 变化：before={before['db']} after={after['db']}")
    old_files, new_files = before["files"], after["files"]
    for name in sorted(set(new_files) - set(old_files)):
        diffs.append(f"正式 storage 新增文件：{name}（{new_files[name][0]} bytes）")
    for name in sorted(set(old_files) - set(new_files)):
        diffs.append(f"正式 storage 文件消失：{name}")
    for name in sorted(set(old_files) & set(new_files)):
        if old_files[name] != new_files[name]:
            diffs.append(f"正式 storage 文件内容变化：{name}（{old_files[name][0]} → {new_files[name][0]} bytes）")
    return diffs


# 早于第一个 app 导入和测试模块收集。收集报错或仅收集时也会在会话末尾检查。
_FORMAL_START = _formal_snapshot()

from app.core.runtime_env import CheckResult, check_node, format_check_failure  # noqa: E402


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    diffs = _snapshot_diff(_FORMAL_START, _formal_snapshot())
    if diffs:
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        message = "测试触碰了正式 DB/storage（N0 隔离失败）\n- " + "\n- ".join(diffs)
        if reporter:
            reporter.write_line(message, red=True)
        else:
            print(message)
        if session.exitstatus in (pytest.ExitCode.OK, pytest.ExitCode.NO_TESTS_COLLECTED):
            session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(scope="session", autouse=True)
def _formal_isolation_guard():
    """会话级正式数据隔离守卫 + 临时 DB schema 就绪。

    临时 DB 必须建表：部分既有测试会触发后台线程，线程内使用模块顶层 SessionLocal（现指向临时 DB）；
    若无表会抛 "no such table" 后台异常（虽然不会写正式库，但会产生未处理线程异常噪声）。
    建表只作用于会话临时 DB，不触碰正式库。
    """
    import app.models  # noqa: F401  (加载全部模型)
    from app.core.db import Base, engine as isolated_engine

    if Path(isolated_engine.url.database).resolve() != _ISOLATED_DB:
        pytest.fail("测试数据库与隔离配置不一致，拒绝建表")
    Base.metadata.create_all(isolated_engine)


@atexit.register
def _cleanup_isolation_root() -> None:
    shutil.rmtree(_ISOLATION_ROOT, ignore_errors=True)


@pytest.fixture(autouse=True)
def _isolate_allure_results(tmp_path, monkeypatch):
    """既有兜底（保留）：执行相关测试不得把 input-contract / Allure 产物写入正式 storage。"""
    from app.runner import service as runner_service

    monkeypatch.setattr(runner_service.settings, "allure_results_dir", str(tmp_path / "allure-results"))


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "node_contract: 依赖 Node 运行环境（Node 20.11+/22）的跨端契约检查测试",
    )


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):
    """Node 环境无效时，让保留的 Node 契约测试在 call 阶段以完整环境说明失败（计为 failed 而非 setup error）。"""
    if pyfuncitem.get_closest_marker("node_contract") is None:
        return None
    report: CheckResult | None = getattr(pyfuncitem.config, "_node_contract_report", None)
    if report is not None and not report.ok:
        pytest.fail(format_check_failure(report), pytrace=False)
    return None


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    if getattr(config.option, "collectonly", False):
        return
    node_items = [item for item in items if item.get_closest_marker("node_contract") is not None]
    if not node_items:
        return
    report = check_node()
    if report.ok:
        return
    kept = node_items[0]
    omitted = node_items[1:]
    omitted_ids = {id(item) for item in omitted}
    items[:] = [item for item in items if id(item) not in omitted_ids]
    config._node_contract_report = report
    config._node_contract_total = len(node_items)
    config._node_contract_omitted = len(omitted)
    config._node_contract_kept = kept.nodeid
    terminal = config.pluginmanager.get_plugin("terminalreporter")
    if terminal is not None:
        terminal.write_line("")
        terminal.write_line("[Node 环境预检失败] Node 契约测试无法完整执行；环境检查如下：")
        terminal.write_line(format_check_failure(report))
        terminal.write_line(
            f"Node 依赖契约测试共 {len(node_items)} 项：保留 1 项用于报告环境错误（{kept.nodeid}），"
            f"其余 {len(omitted)} 项未执行（不是跳过、不是通过）；纯 Python 测试不受影响。"
        )


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    report: CheckResult | None = getattr(config, "_node_contract_report", None)
    if report is None:
        return
    omitted = getattr(config, "_node_contract_omitted", 0)
    total = getattr(config, "_node_contract_total", 0)
    kept = getattr(config, "_node_contract_kept", "")
    terminalreporter.write_sep("=", "Node 运行环境不满足：Node 契约测试未完整执行")
    terminalreporter.write_line(format_check_failure(report))
    terminalreporter.write_line(
        f"Node 依赖契约测试：共 {total} 项；保留 1 项用于报告环境错误（{kept}）；"
        f"其余 {omitted} 项未执行（不是跳过、不是通过）。"
    )
    terminalreporter.write_line("其余纯 Python 测试不受影响；满足 Node 20.11+/22 后重跑即可完整执行。")
