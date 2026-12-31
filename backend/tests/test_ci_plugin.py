"""114. 真实 pytest 子进程，不使用生产数据库或外部服务。"""
from pathlib import Path
import json
import os
import subprocess
import sys

import pytest

from app.reports import ci_contract as contract

ROOT = Path(__file__).resolve().parents[2]
SOURCE = """import pytest
from pathlib import Path
def touch(name):
    with Path("ran").open("a") as f:
        f.write(name+"\\n")

@pytest.mark.atp_case(project=101,case=7,version=2)
def test_first():
    touch("7")

@pytest.mark.atp_case(project=101,case=8,version=1)
def test_second():
    touch("8")
    BODY

@pytest.mark.atp_case(project=101,case=9,version=1)
def test_other():
    touch("9")

@pytest.mark.atp_case(project=102,case=7,version=2)
def test_cross_project():
    touch("cross")

def test_without_link():
    touch("unmarked")
"""


def plan():
    p = dict(
        schema=contract.PLAN,
        plan_id="b" * 32,
        project_id=101,
        build_id=709,
        cases=[dict(id=7, version=2), dict(id=8, version=1)],
        gap_count=1,
        manual_count=2,
        deferred_count=1,
        executed=False,
        release_authorized=False,
    )
    p["digest"] = contract.digest(p)
    return p


def invoke(tmp, source=SOURCE, original=None, build=709, extra=()):
    p = original or plan()
    (tmp / "plan.json").write_text(json.dumps(p))
    (tmp / "test_target.py").write_text(source.replace("BODY", "pass"))
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONPATH=str(ROOT))
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "scripts.ci_regression",
            "--atp-plan",
            "plan.json",
            "--atp-build",
            str(build),
            "--atp-attempt",
            "2",
            "--atp-receipt",
            "receipt.json",
            *extra,
            "test_target.py",
        ],
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
        cwd=tmp,
    )


@pytest.mark.parametrize(
    "body,status,code",
    [
        ("pass", "passed", 0),
        ("assert False,'raw-test-message'", "failed", 1),
        ("pytest.skip('raw-test-message')", "skipped", 1),
        ("pytest.xfail('raw-test-message')", "skipped", 1),
    ],
)
def test_actual_pytest_only_runs_declared_cases_and_reports_all_rows(tmp_path, body, status, code):
    result = invoke(tmp_path, SOURCE.replace("BODY", body))
    assert result.returncode == code, (result.stdout, result.stderr)
    assert (tmp_path / "ran").read_text().splitlines() == ["7", "8"]
    data = (tmp_path / "receipt.json").read_text()
    assert not any(v in data for v in ("raw-test-message", "test_target", "pytest", "SECRET", str(tmp_path)))
    receipt = contract.validate_receipt(contract.parse(data), plan())
    assert receipt["attempt"] == 2 and [x["status"] for x in receipt["results"]] == ["passed", status]
    assert "3 deselected" in result.stdout


@pytest.mark.parametrize(
    "case",
    [
        "unknown",
        "version",
        "duplicate",
        "project",
        "wrong_build",
        "crc",
        "exists",
        "marker",
        "collectonly",
        "bad_flag",
        "setupplan",
        "filtered",
    ],
)
def test_invalid_or_ambiguous_run_never_executes_a_test(tmp_path, case):
    p = plan()
    source = SOURCE
    extra = []
    if case == "unknown":
        p["cases"][0]["id"] = 999
    if case == "version":
        p["cases"][0]["version"] = 1
    if case == "duplicate":
        source = source.replace("case=9", "case=8")
    if case == "project":
        p["project_id"] = 8
    if case == "exists":
        (tmp_path / "receipt.json").write_text("previous")
    if case == "marker":
        source = source.replace("case=7", "case=True")
    if case == "collectonly":
        extra = ["--collect-only"]
    if case == "bad_flag":
        extra = ["--atp-attempt", "0"]
    if case == "setupplan":
        extra = ["--setup-plan"]
    if case == "filtered":
        extra = ["-k", "first"]
    if case != "crc":
        p["digest"] = contract.digest(p)
    else:
        p["manual_count"] = 11
    result = invoke(tmp_path, source, p, 710 if case == "wrong_build" else 709, extra)
    assert result.returncode != 0, (result.stdout, result.stderr)
    assert not (tmp_path / "ran").exists()
    if case == "exists":
        assert (tmp_path / "receipt.json").read_text() == "previous"
    else:
        assert not (tmp_path / "receipt.json").exists()


def test_first_failure_stops_and_unrun_rows_are_missing(tmp_path):
    source = SOURCE.replace('touch("7")', 'touch("7")\n    assert False')
    result = invoke(tmp_path, source, extra=["-x"])
    assert result.returncode == 1
    receipt = contract.parse((tmp_path / "receipt.json").read_text())
    summary = contract.summarize(receipt, plan())
    assert summary["failed"] == [7] and summary["missing"] == [8]


@pytest.mark.parametrize("phase", ["setup", "teardown"])
def test_setup_or_teardown_errors_cannot_become_passes(tmp_path, phase):
    body = "    yield\n" if phase == "teardown" else ""
    source = SOURCE.replace("def test_second():", "def test_second(broken):")
    source += "\n@pytest.fixture\ndef broken():\n" + body + "    raise RuntimeError('test-error')\n"
    result = invoke(tmp_path, source)
    assert result.returncode == 1
    receipt = contract.parse((tmp_path / "receipt.json").read_text())
    summary = contract.summarize(receipt, plan())
    assert summary["error"] == [8] and summary["passed"] == 1


@pytest.mark.parametrize("source,expected", [
    (SOURCE.replace("case=8", "case=18"), ["缺少", "8", "v1", "补充"]),
    (SOURCE.replace("case=9", "case=8"), ["重复", "8", "保留"]),
    (SOURCE.replace("case=8,version=1", "case=8,version=3"), ["版本不一致", "8", "v1", "v3", "核对"]),
    (SOURCE.replace("case=8", "case=True"), ["atp_case", "正整数"]),
])
def test_collection_error_is_actionable_and_does_not_start_tests(tmp_path, source, expected):
    result = invoke(tmp_path, source)
    output = result.stdout + result.stderr
    assert result.returncode == 4
    assert "收集后范围变化" not in output
    assert all(text in output for text in expected), output
    assert not (tmp_path / "ran").exists() and not (tmp_path / "receipt.json").exists()


def test_late_collection_change_still_blocks_execution(tmp_path):
    (tmp_path / "conftest.py").write_text("""import pytest
@pytest.hookimpl(hookwrapper=True)
def pytest_collection_modifyitems(items):
    yield
    items.pop()
""")
    result = invoke(tmp_path)
    assert result.returncode == 4 and "收集后范围变化" in result.stderr
    assert not (tmp_path / "ran").exists() and not (tmp_path / "receipt.json").exists()
