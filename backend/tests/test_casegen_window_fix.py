import threading
import time

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.functional import FunctionalCase, FunctionalCaseResult, generate_cases_for_points
from app.core.config import settings
from app.core.db import Base
from app.core.llm_client import LLMGenerationError
from app.models import BusinessRule, Requirement, TestCase, TestPoint


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _seed_points(db, count=10):
    ids = []
    for i in range(1, count + 1):
        requirement = Requirement(document_id=1, module_name="模块", title=f"需求{i}", fingerprint=f"wf-r-{i}")
        db.add(requirement)
        db.flush()
        db.add(
            BusinessRule(
                requirement_id=requirement.id,
                name=f"规则{i}",
                description="规则描述",
                is_explicit=True,
                fingerprint=f"wf-rule-{i}",
            )
        )
        point = TestPoint(
            requirement_id=requirement.id,
            module_name="模块",
            title=f"测试点{i}",
            description="描述",
            source="requirement",
            category="positive",
            priority="P1",
            expected_behavior="行为",
            review_status="draft",
            fingerprint=f"wf-pt-{i}",
        )
        db.add(point)
        db.flush()
        ids.append(point.id)
    db.commit()
    return ids


def _install_mock(monkeypatch, fail_ids, delay=0.02):
    calls: list[int] = []
    lock = threading.Lock()

    def mock_call(*args, **kwargs):
        operation_id = kwargs.get("operation_id", "")
        point_id = int(operation_id.rsplit(":", 1)[-1])
        with lock:
            calls.append(point_id)
        time.sleep(delay)
        if point_id in fail_ids:
            raise LLMGenerationError("boom")
        return (
            FunctionalCaseResult(
                cases=[
                    FunctionalCase(
                        title="正常流程用例",
                        steps=["提交测试申请步骤"],
                        expected_result="结果符合预期",
                        covered_rules=[f"规则{point_id}"],
                    )
                ]
            ),
            False,
        )

    monkeypatch.setattr("app.casegen.functional.call_structured", mock_call)
    return calls


def test_scenario_a_all_success_ten_points_processed(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)
    db = _session()
    ids = _seed_points(db, 10)
    calls = _install_mock(monkeypatch, set())
    stats = generate_cases_for_points(db, ids)
    assert sorted(calls) == sorted(ids)
    assert stats["inserted"] == 10
    assert stats["failed"] == 0
    assert db.query(TestCase).count() == 10


def test_scenario_b_failure_in_initial_window_no_omission(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)
    db = _session()
    ids = _seed_points(db, 10)
    # 窗口 = workers*2 = 4；让初始窗口内的第 2 个点失败
    calls = _install_mock(monkeypatch, {ids[1]})
    stats = generate_cases_for_points(db, ids)
    assert sorted(calls) == sorted(ids), f"遗漏测试点：{set(ids) - set(calls)}"
    assert stats["failed"] == 1
    assert stats["inserted"] == 9
    assert db.query(TestCase).count() == 9
    error_ids = {item["point_id"] for item in stats["errors"]}
    assert error_ids == {ids[1]}


def test_scenario_c_multiple_failures_all_processed(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)
    db = _session()
    ids = _seed_points(db, 10)
    fail_ids = {ids[0], ids[3], ids[7]}
    calls = _install_mock(monkeypatch, fail_ids)
    stats = generate_cases_for_points(db, ids)
    assert sorted(calls) == sorted(ids), f"遗漏测试点：{set(ids) - set(calls)}"
    assert stats["failed"] == 3
    assert stats["inserted"] == 7
    assert db.query(TestCase).count() == 7
    error_ids = {item["point_id"] for item in stats["errors"]}
    assert error_ids == fail_ids


def test_scenario_d_fewer_points_than_window(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)
    db = _session()
    ids = _seed_points(db, 2)
    calls = _install_mock(monkeypatch, set())
    stats = generate_cases_for_points(db, ids)
    assert sorted(calls) == sorted(ids)
    assert stats["inserted"] == 2
    assert stats["failed"] == 0
    assert db.query(TestCase).count() == 2
