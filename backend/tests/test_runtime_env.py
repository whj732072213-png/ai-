"""运行环境可复现性测试（Node/Python/npm 版本前置与环境门禁）。

覆盖：
- Node 版本策略边界（20.10 拒绝 / 20.11 通过 / 21 拒绝 / 22 通过）及与 scripts/check-node-version.mjs 一致；
- Node 缺失、版本过低、满足三类模拟：明确失败/通过，输出当前版本、解析路径、最低要求、原因、解决办法；
- Python/npm 检查（venv 通过、低版本/缺失失败）；
- 后端 Node 契约测试门禁：缺失/过低时保留 1 项报错并明确列出未执行数量（非 skip/xfail），
  纯 Python 测试照常运行；Node 满足时全部执行；
- 统一环境检查与质量入口在任意 cwd 下结果一致；纯 Python 测试不依赖 Node。

说明：依赖当前真实 Node 的用例标记 `node_contract`；模拟 Node 缺失/纯 Python 的用例不标记，
因此即使当前环境 Node 不可用，也能验证“Node 缺失”路径与纯 Python 独立性。
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
FIXTURE = BACKEND_DIR / "tests" / "_node_env_fixture.py"
ENV_CLI = REPO_ROOT / "scripts" / "check-runtime-env.py"
QUALITY_CLI = REPO_ROOT / "scripts" / "quality-check.py"
CHECK_NODE_SCRIPT = REPO_ROOT / "scripts" / "check-node-version.mjs"
CONTRACT_TEST_FILES = [
    BACKEND_DIR / "tests" / "test_jobs_contract.py",
    BACKEND_DIR / "tests" / "test_project_contract.py",
    BACKEND_DIR / "tests" / "test_execution_contract.py",
]
NODE_MIN = "20.11"
NODE_RULE = "20.11"


def _env_module():
    from app.core import runtime_env

    return runtime_env


def _combined(proc: subprocess.CompletedProcess) -> str:
    return f"{proc.stdout}\n{proc.stderr}"


def _empty_bin(tmp_path: Path) -> str:
    d = tmp_path / "empty-bin"
    d.mkdir(exist_ok=True)
    return str(d)


def _low_node_bin(tmp_path: Path, force_version: str = "v20.10.0") -> tuple[str, str]:
    """构造一个只对版本预检报告低版本的 node 包装器（真实执行当前 Node + FORCE 注入）。"""
    real_node = shutil.which("node")
    assert real_node, "模拟低版本需要当前测试环境存在可用 Node"
    bindir = tmp_path / f"node-{force_version.replace('.', '_')}"
    bindir.mkdir()
    wrapper = bindir / "node"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"CHECK_NODE_VERSION_FORCE={shlex.quote(force_version)} exec {shlex.quote(real_node)} \"$@\"\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return str(bindir), str(wrapper)


def _run_pytest_on_fixture(tmp_path: Path, path_env: str, *extra_args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PATH"] = path_env
    return subprocess.run(
        [sys.executable, "-m", "pytest", str(FIXTURE), "-q", "-p", "no:cacheprovider", *extra_args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _run_cli(script: Path, path_env: str, cwd: Path, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PATH"] = path_env
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


# ---------------------------------------------------------------------------
# Python 侧纯策略 / 缺失模拟（不需要真实 Node）
# ---------------------------------------------------------------------------


def test_node_version_policy_boundaries_python():
    mod = _env_module()
    assert mod.NODE_MIN_VERSION == "20.11.0"
    assert mod.is_supported_node_version("v22.18.0") is True
    assert mod.is_supported_node_version("v20.11.0") is True
    assert mod.is_supported_node_version("v20.11.1") is True
    assert mod.is_supported_node_version("v20.19.0") is True
    assert mod.is_supported_node_version("v22.0.0") is True
    assert mod.is_supported_node_version("v23.1.0") is True
    assert mod.is_supported_node_version("v20.10.0") is False
    assert mod.is_supported_node_version("v20.9.0") is False
    assert mod.is_supported_node_version("v16.20.2") is False
    assert mod.is_supported_node_version("v21.0.0") is False
    assert mod.is_supported_node_version("v21.2.0") is False
    assert mod.is_supported_node_version("garbage") is False
    assert mod.is_supported_node_version("") is False


def test_check_node_missing_outputs_actionable_error(tmp_path):
    mod = _env_module()
    result = mod.check_node(path_env=_empty_bin(tmp_path))
    assert result.ok is False
    assert result.path is None
    assert result.current is None
    assert NODE_MIN in result.minimum
    text = mod.format_check_failure(result)
    assert "Node" in text and "未找到" in text
    assert "解析路径" in text and "最低要求" in text
    assert NODE_MIN in text and "import.meta.dirname" in text
    assert "解决办法" in text and "PATH" in text
    with pytest.raises(mod.RuntimeEnvironmentError) as exc:
        mod.require_node_toolchain(path_env=_empty_bin(tmp_path))
    assert "未找到" in str(exc.value) and NODE_MIN in str(exc.value)


def test_check_python_venv_ok_low_and_missing(tmp_path):
    mod = _env_module()
    ok = mod.check_python(python_path=sys.executable)
    assert ok.ok is True
    assert ok.current == ".".join(map(str, sys.version_info[:3]))
    assert sys.version_info[:2] >= (3, 11)

    # 3.11 是下限。即便开发机运行更高版本，也独立校验最低可用版本。
    boundary = tmp_path / "python-boundary"
    boundary.write_text("#!/bin/sh\necho 'Python 3.11.0'\n", encoding="utf-8")
    boundary.chmod(0o755)
    min_result = mod.check_python(python_path=str(boundary))
    assert min_result.ok and min_result.current == "3.11.0"
    assert ok.path == sys.executable

    low = tmp_path / "python-low"
    low.write_text("#!/bin/sh\necho 'Python 3.10.3'\n", encoding="utf-8")
    low.chmod(0o755)
    low_result = mod.check_python(python_path=str(low))
    assert low_result.ok is False
    assert low_result.current and "3.10.3" in low_result.current
    assert low_result.path == str(low)
    text = mod.format_check_failure(low_result)
    assert "当前" in text and "3.10.3" in text and "解析路径" in text
    assert "3.11" in text and "解决办法" in text

    missing = mod.check_python(python_path=str(tmp_path / "no-python"))
    assert missing.ok is False and missing.current is None
    assert "未找到" in mod.format_check_failure(missing)


def test_check_npm_missing_and_rule(tmp_path):
    mod = _env_module()
    missing = mod.check_npm(path_env=_empty_bin(tmp_path))
    assert missing.ok is False and missing.current is None and missing.path is None
    assert "10" in missing.minimum
    text = mod.format_check_failure(missing)
    assert "npm" in text and "未找到" in text and "最低要求" in text and "解决办法" in text


def test_check_npm_low_version_is_rejected(tmp_path):
    mod = _env_module()
    bindir = tmp_path / "npm-8-bin"
    bindir.mkdir()
    fake_npm = bindir / "npm"
    fake_npm.write_text("#!/bin/sh\necho '8.19.4'\n", encoding="utf-8")
    fake_npm.chmod(0o755)
    low = mod.check_npm(path_env=str(bindir))
    assert low.ok is False
    assert low.current == "8.19.4" and low.path == str(fake_npm)
    assert "10" in low.minimum
    text = mod.format_check_failure(low)
    assert "8.19.4" in text and str(fake_npm) in text and "解决办法" in text


def test_check_node_fallback_when_version_script_unavailable(tmp_path, monkeypatch):
    """版本预检脚本缺失时回退到 `node --version` 并用同一 Python 策略判定（不静默通过）。"""
    mod = _env_module()
    missing_script = tmp_path / "missing-check-node-version.mjs"
    monkeypatch.setattr(mod, "NODE_CHECK_SCRIPT", missing_script)

    low_dir = tmp_path / "fallback-low"
    low_dir.mkdir()
    low_node = low_dir / "node"
    low_node.write_text("#!/bin/sh\nif [ \"$1\" = \"--version\" ]; then echo v16.20.2; exit 0; fi\necho fallback\n", encoding="utf-8")
    low_node.chmod(0o755)
    low = mod.check_node(path_env=str(low_dir))
    assert low.ok is False and low.current == "v16.20.2"
    assert low.path == str(low_node)
    assert low.details.get("fallback") is True
    assert "20.11" in low.minimum and "import.meta.dirname" in low.reason

    ok_dir = tmp_path / "fallback-ok"
    ok_dir.mkdir()
    ok_node = ok_dir / "node"
    ok_node.write_text("#!/bin/sh\nif [ \"$1\" = \"--version\" ]; then echo v22.18.0; exit 0; fi\necho fallback\n", encoding="utf-8")
    ok_node.chmod(0o755)
    ok = mod.check_node(path_env=str(ok_dir))
    assert ok.ok is True and ok.current == "v22.18.0"
    assert ok.details.get("fallback") is True


def test_quality_and_env_cli_help():
    help_env = subprocess.run([sys.executable, str(ENV_CLI), "--help"], capture_output=True, text=True, timeout=30)
    assert help_env.returncode == 0, _combined(help_env)
    help_quality = subprocess.run([sys.executable, str(QUALITY_CLI), "--help"], capture_output=True, text=True, timeout=30)
    assert help_quality.returncode == 0, _combined(help_quality)
    text = _combined(help_quality)
    for token in ("--env-only", "--contracts-only", "--with-e2e", "--with-eval-browser"):
        assert token in text


def test_quality_contracts_suite_and_eval_browser_flag():
    """A2-3A：--contracts-only 保持既有 3 文件并纳入核心/Golden/评测契约；--with-eval-browser 可选且不与专项冲突。"""
    source = QUALITY_CLI.read_text(encoding="utf-8")
    for name in (
        "tests/test_jobs_contract.py",
        "tests/test_project_contract.py",
        "tests/test_execution_contract.py",
        "tests/test_contract_core.py",
        "tests/test_contract_core_golden.py",
        "tests/test_evaluation_contract.py",
    ):
        assert name in source, f"--contracts-only 未包含 {name}"
    assert "scripts/verify-evaluation-browser-regression.py" in source
    for extra in ("--with-e2e", "--with-eval-browser"):
        conflict = subprocess.run(
            [sys.executable, str(QUALITY_CLI), "--contracts-only", extra],
            capture_output=True, text=True, timeout=30,
        )
        assert conflict.returncode == 2 and "不能与" in _combined(conflict) and extra in _combined(conflict)


def test_env_cli_missing_node_from_multiple_cwds(tmp_path):
    empty = _empty_bin(tmp_path)
    outputs = []
    for cwd in (Path("/tmp"), REPO_ROOT, BACKEND_DIR, REPO_ROOT / "frontend"):
        proc = _run_cli(ENV_CLI, empty, cwd)
        assert proc.returncode == 1, (cwd, _combined(proc))
        text = _combined(proc)
        for token in ("Node", "未找到", NODE_MIN, "解析路径", "最低要求", "解决办法"):
            assert token in text, (cwd, token, text)
        outputs.append(text)
    assert outputs[0] == outputs[1] == outputs[2] == outputs[3], "环境检查输出不应依赖启动目录"


def test_quality_cli_missing_node_fails_before_tests(tmp_path):
    proc = _run_cli(QUALITY_CLI, _empty_bin(tmp_path), Path("/tmp"), "--env-only")
    assert proc.returncode == 1, _combined(proc)
    text = _combined(proc)
    assert "未找到" in text and NODE_MIN in text and "解决办法" in text
    assert "后端 pytest" not in text and "frontend build" not in text


def test_pure_python_test_runs_without_node(tmp_path):
    proc = _run_pytest_on_fixture(tmp_path, _empty_bin(tmp_path), "-k", "test_pure_python_does_not_need_node")
    assert proc.returncode == 0, _combined(proc)
    assert "1 passed" in _combined(proc)
    assert "Node 运行环境" not in _combined(proc)


def test_node_contract_markers_and_counts():
    env = os.environ.copy()
    selected = subprocess.run(
        [sys.executable, "-m", "pytest", *[str(p) for p in CONTRACT_TEST_FILES], "--collect-only", "-q", "-m", "node_contract", "-p", "no:cacheprovider"],
        cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True, timeout=120,
    )
    assert selected.returncode == 0, _combined(selected)
    selected_text = _combined(selected)
    non_selected = subprocess.run(
        [sys.executable, "-m", "pytest", *[str(p) for p in CONTRACT_TEST_FILES], "--collect-only", "-q", "-m", "not node_contract", "-p", "no:cacheprovider"],
        cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True, timeout=120,
    )
    assert non_selected.returncode == 0, _combined(non_selected)
    non_text = _combined(non_selected)

    def count(text: str) -> int:
        matches = re.findall(r"(\d+)(?:/\d+)? tests? collected", text)
        if matches:
            return int(matches[-1])
        return len([line for line in text.splitlines() if "::" in line and not line.startswith(" ")])

    # A1 6 + A2 项目 10 + A2 执行 33 = 49 个 Node 依赖测试。
    assert count(selected_text) == 49, selected_text
    # 原有纯 Python 契约和启动时有/无首页的两个路由契约都必须独立于 Node。
    assert count(non_text) == 56, non_text
    for present in (False, True):
        node_id = f"test_execution_contract.py::test_route_contract_uses_index_at_startup_even_during_rebuild[{present}]"
        assert node_id in non_text and node_id not in selected_text, node_id
    assert "test_outcome_warnings_opt_in_and_frozen_before_case_edit" in non_text
    assert "test_unknown_saved_evidence_code_stays_visible_without_echoing_it" in non_text


# ---------------------------------------------------------------------------
# 真实 Node 相关：策略脚本、低版本/满足模拟、hook 聚合、质量入口
# ---------------------------------------------------------------------------


@pytest.mark.node_contract
def test_node_version_script_force_boundaries_and_python_policy_agree():
    mod = _env_module()
    node = shutil.which("node")
    assert node, "当前环境需要可用 Node 运行版本策略脚本"
    cases = [
        ("v16.20.2", False),
        ("v20.9.0", False),
        ("v20.10.0", False),
        ("v20.11.0", True),
        ("v20.11.1", True),
        ("v21.2.0", False),
        ("v22.0.0", True),
        ("v22.18.0", True),
        ("v23.1.0", True),
        ("garbage", False),
    ]
    for version, expected_ok in cases:
        env = os.environ.copy()
        env["CHECK_NODE_VERSION_FORCE"] = version
        proc = subprocess.run(
            [node, str(CHECK_NODE_SCRIPT), "--json"],
            cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=30,
        )
        assert (proc.returncode == 0) is expected_ok, (version, _combined(proc))
        payload = __import__("json").loads(proc.stdout)
        assert payload["ok"] is expected_ok, (version, payload)
        assert payload["current"] == version
        assert NODE_MIN in payload["minimum"]
        assert payload["nodePath"]
        if not expected_ok:
            assert payload["reason"]
            assert payload["remedy"]
            assert "Node" in payload["message"] and payload["current"] in payload["message"]
        assert mod.is_supported_node_version(version) is expected_ok, version


@pytest.mark.node_contract
def test_check_node_current_low_and_supported_20_11(tmp_path):
    mod = _env_module()
    ok = mod.check_node()
    assert ok.ok is True
    assert ok.path and Path(ok.path).exists()
    assert ok.current and mod.is_supported_node_version(ok.current)
    assert mod.require_node_toolchain() == ok.path

    low_bin, low_wrapper = _low_node_bin(tmp_path, "v20.10.0")
    low = mod.check_node(path_env=low_bin)
    assert low.ok is False
    assert low.current == "v20.10.0"
    assert low.path == low_wrapper
    text = mod.format_check_failure(low)
    assert "v20.10.0" in text and low_wrapper in text and NODE_MIN in text
    assert "import.meta.dirname" in text and "解决办法" in text
    with pytest.raises(mod.RuntimeEnvironmentError) as exc:
        mod.require_node_toolchain(path_env=low_bin)
    assert "v20.10.0" in str(exc.value) and low_wrapper in str(exc.value)

    supported_bin, supported_wrapper = _low_node_bin(tmp_path, "v20.11.0")
    supported = mod.check_node(path_env=supported_bin)
    assert supported.ok is True
    assert supported.current == "v20.11.0"
    assert supported.path == supported_wrapper


@pytest.mark.node_contract
def test_hook_low_node_keeps_one_failure_and_pure_test(tmp_path):
    low_bin, low_wrapper = _low_node_bin(tmp_path, "v20.10.0")
    proc = _run_pytest_on_fixture(tmp_path, f"{low_bin}:/usr/bin:/bin")
    text = _combined(proc)
    assert proc.returncode == 1, text
    assert "1 failed" in text and "1 passed" in text, text
    assert "2 failed" not in text
    for token in ("v20.10.0", low_wrapper, NODE_MIN, "import.meta.dirname", "解决办法", "未执行", "不是跳过"):
        assert token in text, (token, text)
    assert "test_marked_node_b" not in text, text


def test_hook_missing_node_keeps_one_failure_and_pure_test(tmp_path):
    proc = _run_pytest_on_fixture(tmp_path, _empty_bin(tmp_path))
    text = _combined(proc)
    assert proc.returncode == 1, text
    assert "1 failed" in text and "1 passed" in text, text
    assert "2 failed" not in text
    for token in ("未找到", NODE_MIN, "解析路径", "最低要求", "解决办法", "未执行", "不是跳过"):
        assert token in text, (token, text)


@pytest.mark.node_contract
def test_hook_satisfied_node_runs_all_marked_and_pure_tests(tmp_path):
    proc = _run_pytest_on_fixture(tmp_path, os.environ.get("PATH", ""))
    text = _combined(proc)
    assert proc.returncode == 0, text
    assert "3 passed" in text, text
    assert "未执行" not in text


@pytest.mark.node_contract
def test_env_and_quality_cli_low_and_satisfied(tmp_path):
    low_bin, low_wrapper = _low_node_bin(tmp_path, "v20.10.0")
    low_env = _run_cli(ENV_CLI, f"{low_bin}:/usr/bin:/bin", Path("/tmp"))
    low_text = _combined(low_env)
    assert low_env.returncode == 1, low_text
    assert "v20.10.0" in low_text and low_wrapper in low_text and NODE_MIN in low_text
    assert "解决办法" in low_text

    low_quality = _run_cli(QUALITY_CLI, f"{low_bin}:/usr/bin:/bin", Path("/tmp"), "--env-only")
    low_quality_text = _combined(low_quality)
    assert low_quality.returncode == 1, low_quality_text
    assert "v20.10.0" in low_quality_text and NODE_MIN in low_quality_text
    assert "后端 pytest" not in low_quality_text

    outputs = []
    for cwd in (Path("/tmp"), REPO_ROOT, BACKEND_DIR, REPO_ROOT / "frontend"):
        proc = _run_cli(ENV_CLI, os.environ.get("PATH", ""), cwd)
        assert proc.returncode == 0, (cwd, _combined(proc))
        text = _combined(proc)
        for token in ("Node", "Python", "npm", NODE_MIN, "通过"):
            assert token in text, (cwd, token, text)
        outputs.append(text)
    assert outputs[0] == outputs[1] == outputs[2] == outputs[3], "满足环境时输出不应依赖启动目录"

    quality = _run_cli(QUALITY_CLI, os.environ.get("PATH", ""), Path("/tmp"), "--env-only")
    quality_text = _combined(quality)
    assert quality.returncode == 0, quality_text
    assert "Node" in quality_text and NODE_MIN in quality_text and "通过" in quality_text
    assert "后端 pytest" not in quality_text
