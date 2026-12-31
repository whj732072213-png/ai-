"""N2 / A2-3B：评测中心辅助 11 接口（datasets/batches/sampling/calibration/regressions）契约与行为。

覆盖：响应字段/可空/顶层数组/动态快照/错误约定；数据集历史 created_at=NULL；批次过滤与计数；
抽样计划确定性与抽样任务幂等/项目隔离；校准契约；回归约束生命周期、violations/incomplete/missing_golden；
不真实调用 LLM、不写正式 DB/storage。
"""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.db import _alembic_config, get_db
from app.evaluation import service as evaluation_service
from app.main import app
from app.models import (
    EvaluationDataset,
    EvaluationDatasetSample,
    EvaluationRun,
    GenerationBatch,
    Project,
    TestCase,
)
from tests.test_evaluation_truth import _make_case, _seed, env  # noqa: F401

DATASET_KEYS = ["id", "project_id", "name", "description", "target_type", "version", "status", "created_at"]
DATASET_LIST_KEYS = DATASET_KEYS + ["sample_count"]
DATASET_SAMPLE_KEYS = [
    "id", "sample_key", "requirement_id", "test_point_id", "is_verified", "reference_case_snapshot",
]
REGRESSION_KEYS = [
    "id", "project_id", "document_id", "dataset_id", "chain", "case_type", "kind", "note",
    "evidence_quote", "status", "last_check_status", "last_checked_at", "created_at",
]


def _project(factory, name: str = "N2 项目") -> int:
    with factory() as db:
        row = Project(name=f"{name}-{id(factory)}")
        db.add(row)
        db.commit()
        return row.id


# ===========================================================================
# datasets
# ===========================================================================


def test_n2_datasets_contract_create_list_detail_and_errors(env):  # noqa: F811
    client, factory = env
    pid, rid, tp = _seed(factory)
    case_id = _make_case(factory, pid, rid, tp, name="N2 金标用例", expected="审批通过并生成员工记录")
    created = client.post(
        "/api/evaluations/datasets",
        json={"project_id": pid, "target_type": "functional_testcase", "case_ids": [case_id], "name": "N2 数据集"},
    )
    assert created.status_code == 200, created.text
    dataset = created.json()
    assert list(dataset.keys()) == DATASET_KEYS
    assert dataset["name"] == "N2 数据集" and dataset["project_id"] == pid and dataset["target_type"] == "functional_testcase"
    assert dataset["version"] == 1 and dataset["status"] == "active"
    assert isinstance(dataset["created_at"], str) and dataset["created_at"]
    dataset_id = dataset["id"]

    listing = client.get("/api/evaluations/datasets", params={"project_id": pid, "target_type": "functional_testcase"})
    assert listing.status_code == 200, listing.text
    page = listing.json()
    assert set(page) == {"items", "total"} and page["total"] == 1
    item = page["items"][0]
    assert list(item.keys()) == DATASET_LIST_KEYS and item["sample_count"] == 1
    assert client.get("/api/evaluations/datasets", params={"project_id": 999999}).json() == {"items": [], "total": 0}

    detail_response = client.get(f"/api/evaluations/datasets/{dataset_id}")
    assert detail_response.status_code == 200, detail_response.text
    detail = detail_response.json()
    assert list(detail.keys()) == DATASET_KEYS + ["samples"]
    assert len(detail["samples"]) == 1
    sample = detail["samples"][0]
    assert list(sample.keys()) == DATASET_SAMPLE_KEYS
    assert sample["sample_key"] == f"case:{case_id}" and sample["is_verified"] is True
    assert isinstance(sample["reference_case_snapshot"], dict)
    assert sample["reference_case_snapshot"].get("name") == "N2 金标用例"

    # 错误契约：404/400/422；错误体保持 detail 字符串/默认校验结构，不因响应模型改文案。
    missing = client.get("/api/evaluations/datasets/999999")
    assert missing.status_code == 404 and missing.json() == {"detail": "数据集不存在"}
    bad_case = _make_case(factory, pid, rid, tp, name="N2 未审核用例", expected="审批成功")
    with factory() as db:
        row = db.get(TestCase, bad_case)
        row.status = "draft"
        db.commit()
    rejected = client.post(
        "/api/evaluations/datasets",
        json={"project_id": pid, "target_type": "functional_testcase", "case_ids": [bad_case], "name": "不合格"},
    )
    assert rejected.status_code == 400 and isinstance(rejected.json()["detail"], str) and rejected.json()["detail"]
    assert client.post("/api/evaluations/datasets", json={"target_type": "functional_testcase", "name": "缺项目"}).status_code == 422
    assert client.get("/api/evaluations/datasets", params={"project_id": "not-int"}).status_code == 422


@pytest.fixture()
def migrated_dataset_client(tmp_path, monkeypatch):
    """真实迁移 schema 临时库：dataset.created_at 列可空（历史 NULL 兼容验证）。"""
    db_path = tmp_path / "n2_migrated.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_path}")
    command.upgrade(_alembic_config(), "head")
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    try:
        yield factory, TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_n2_dataset_historical_created_at_null_serializes(migrated_dataset_client):
    factory, client = migrated_dataset_client
    with factory() as db:
        project = Project(name="N2 历史数据集项目")
        db.add(project)
        db.flush()
        dataset = EvaluationDataset(
            project_id=project.id, name="N2 历史 NULL 数据集", description=None,
            target_type="functional_testcase", version=1, status="active",
        )
        db.add(dataset)
        db.flush()
        db.add(
            EvaluationDatasetSample(
                dataset_id=dataset.id, sample_key="case:1", requirement_id=None, test_point_id=None,
                reference_case_snapshot={"name": "历史快照", "extra": {"nested": [1, 2]}}, is_verified=True,
            )
        )
        db.commit()
        dataset_id = dataset.id
        # 模拟迁移 0012 历史可空列：直接置 NULL（ORM 默认不会再写回）。
        db.execute(text("UPDATE evaluation_dataset SET created_at = NULL WHERE id = :id"), {"id": dataset_id})
        # 同迁移中 is_verified 亦为可空列（server_default=0）；历史 raw NULL 不得使详情 500。
        db.execute(text("UPDATE evaluation_dataset_sample SET is_verified = NULL WHERE dataset_id = :id"), {"id": dataset_id})
        db.commit()

    listing = client.get("/api/evaluations/datasets")
    assert listing.status_code == 200, listing.text
    item = next(row for row in listing.json()["items"] if row["id"] == dataset_id)
    assert item["created_at"] is None and item["description"] == ""
    detail = client.get(f"/api/evaluations/datasets/{dataset_id}")
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["created_at"] is None
    assert payload["samples"][0]["is_verified"] is None
    assert payload["samples"][0]["reference_case_snapshot"] == {"name": "历史快照", "extra": {"nested": [1, 2]}}


# ===========================================================================
# batches（顶层数组）
# ===========================================================================


def test_n2_batches_top_level_array_filter_and_count(env):  # noqa: F811
    client, factory = env
    pid, rid, tp = _seed(factory)
    other_pid = _project(factory, "N2 其他项目")
    with factory() as db:
        batch_a = GenerationBatch(source="llm", status="completed", started_at=datetime(2026, 12, 1, 8, 0, 0))
        batch_b = GenerationBatch(source="llm", status="completed", started_at=datetime(2026, 12, 2, 9, 0, 0))
        db.add_all([batch_a, batch_b])
        db.flush()

        def case(name, *, batch_id, project_id=pid, deleted=False, case_type="functional"):
            row = TestCase(
                project_id=project_id, requirement_id=rid, test_point_id=tp, name=name,
                steps=["s"], expected_result="页面显示审批成功", case_type=case_type, status="approved",
                batch_id=batch_id, deleted_at=datetime.utcnow() if deleted else None,
            )
            db.add(row)
            return row

        case("N2 批次一用例-1", batch_id=batch_a.id)
        case("N2 批次一用例-已删", batch_id=batch_a.id, deleted=True)
        case("N2 批次一接口用例", batch_id=batch_a.id, case_type="api")
        case("N2 批次二用例-1", batch_id=batch_b.id)
        case("N2 其他项目批次用例", batch_id=batch_b.id, project_id=other_pid)
        case("N2 无批次用例", batch_id=0)
        db.commit()
        batch_a_id, batch_b_id = batch_a.id, batch_b.id

    response = client.get("/api/evaluations/batches", params={"project_id": pid})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert isinstance(payload, list), "batches 必须保持顶层数组，不得包装成 {items,total}"
    assert [row["id"] for row in payload] == [batch_b_id, batch_a_id]
    assert all(list(row.keys()) == ["id", "sample_count", "started_at"] for row in payload)
    assert payload[0]["sample_count"] == 1 and payload[1]["sample_count"] == 1
    assert payload[0]["started_at"].startswith("2026-12-02T09:00:00")
    assert client.get("/api/evaluations/batches", params={"project_id": 999999}).json() == []
    assert client.get("/api/evaluations/batches", params={"project_id": "bad"}).status_code == 422


# ===========================================================================
# sampling-plan / sampling
# ===========================================================================


def test_n2_sampling_plan_contract_deterministic_and_error(env):  # noqa: F811
    client, factory = env
    pid, rid, tp = _seed(factory)
    other_pid = _project(factory, "N2 抽样其他项目")
    week = "2026-W51"
    first = client.get("/api/evaluations/sampling-plan", params={"project_id": pid, "week": week})
    assert first.status_code == 200, first.text
    plan = first.json()
    assert list(plan.keys()) == ["week", "items", "counts", "note"]
    assert plan["week"] == week and isinstance(plan["note"], str)
    assert set(plan["counts"]) == {"random", "risk", "blind", "testcase"}
    assert all(isinstance(value, int) for value in plan["counts"].values())
    assert isinstance(plan["items"], list) and all(isinstance(item, dict) for item in plan["items"])
    assert plan["counts"]["testcase"] == 0
    assert len(plan["items"]) == plan["counts"]["random"] + plan["counts"]["risk"] + plan["counts"]["blind"]
    second = client.get("/api/evaluations/sampling-plan", params={"project_id": pid, "week": week}).json()
    assert second == plan, "同项目同周抽样计划必须确定性"
    other = client.get("/api/evaluations/sampling-plan", params={"project_id": other_pid, "week": week}).json()
    assert other["items"] == [] and other["counts"] == {"random": 0, "risk": 0, "blind": 0, "testcase": 0}
    assert client.get("/api/evaluations/sampling-plan", params={"project_id": 999999}).status_code == 404
    assert client.get("/api/evaluations/sampling-plan", params={"project_id": "bad"}).status_code == 422


def test_n2_sampling_run_idempotent_project_isolation_and_errors(env):  # noqa: F811
    client, factory = env
    pid, _, _ = _seed(factory, name="N2 抽样项目A")
    other_pid, _, _ = _seed(factory, name="N2 抽样项目B")
    week = "2026-W51"
    first = client.post("/api/evaluations/sampling", json={"project_id": pid, "week": week})
    assert first.status_code == 200, first.text
    run = first.json()
    assert run["source_type"] == "sampling" and run["target_type"] == "mixed"
    assert run["calibration_eligible"] is True and run["source_ref"] == f"sampling:{pid}:{week}"
    assert run["status"] == "completed" and run["total_samples"] > 0
    assert isinstance(run["config_snapshot"], dict) and isinstance(run["metric_summary"], dict)
    repeat = client.post("/api/evaluations/sampling", json={"project_id": pid, "week": week})
    assert repeat.status_code == 200 and repeat.json()["id"] == run["id"], "同项目同周采样任务必须幂等"
    other = client.post("/api/evaluations/sampling", json={"project_id": other_pid, "week": week})
    assert other.status_code == 200, other.text
    assert other.json()["id"] != run["id"] and other.json()["project_id"] == other_pid
    assert client.post("/api/evaluations/sampling", json={"project_id": 999999}).status_code == 404
    # 无近期资产的空项目：明确 400，不创建空任务。
    empty_pid = _project(factory, "N2 空抽样项目")
    empty = client.post("/api/evaluations/sampling", json={"project_id": empty_pid, "week": week})
    assert empty.status_code == 400 and "暂无可抽样产出" in empty.json()["detail"]
    assert client.post("/api/evaluations/sampling", json={"week": week}).status_code == 422


# ===========================================================================
# judge-calibration
# ===========================================================================


def test_n2_judge_calibration_contract_and_project_filter(env):  # noqa: F811
    client, factory = env
    pid, _, _ = _seed(factory)
    response = client.get("/api/evaluations/judge-calibration", params={"project_id": pid})
    assert response.status_code == 200, response.text
    data = response.json()
    assert list(data.keys()) == [
        "reviewed", "eligible", "comparable", "unavailable", "excluded", "agree", "disagree", "target",
        "agreement_rate", "calibrated", "counts", "groups", "note",
    ]
    assert data["reviewed"] == 0 and data["comparable"] == 0 and data["calibrated"] is False
    assert isinstance(data["counts"], dict) and data["groups"] == []
    assert client.get("/api/evaluations/judge-calibration", params={"project_id": "bad"}).status_code == 422
    project_other = client.get("/api/evaluations/judge-calibration", params={"project_id": 999999}).json()
    assert project_other["reviewed"] == 0 and project_other["groups"] == []


# ===========================================================================
# regressions
# ===========================================================================


def test_n2_regressions_lifecycle_violations_and_project_isolation(env):  # noqa: F811
    client, factory = env
    pid, rid, tp = _seed(factory)
    other_pid = _project(factory, "N2 回归其他项目")
    created = client.post(
        "/api/evaluations/regressions",
        json={"project_id": pid, "chain": "requirement", "kind": "must_include", "note": "员工入职审批"},
    )
    assert created.status_code == 200, created.text
    row = created.json()
    assert list(row.keys()) == REGRESSION_KEYS
    assert row["status"] == "draft" and row["last_check_status"] == "pending"
    assert row["last_checked_at"] is None and isinstance(row["created_at"], str)
    assert row["case_type"] is None and row["document_id"] is None and row["dataset_id"] is None
    row_id = row["id"]

    failed = client.post(
        "/api/evaluations/regressions",
        json={"project_id": pid, "chain": "requirement", "kind": "must_include", "note": "绝不会出现的约束词"},
    )
    assert failed.status_code == 200, failed.text
    failed_id = failed.json()["id"]
    assert client.patch(f"/api/evaluations/regressions/{row_id}", json={"status": "confirmed"}).json()["status"] == "confirmed"
    assert client.patch(f"/api/evaluations/regressions/{failed_id}", json={"status": "confirmed"}).json()["status"] == "confirmed"
    assert client.patch(f"/api/evaluations/regressions/{row_id}", json={"status": "bogus"}).status_code == 422
    assert client.patch("/api/evaluations/regressions/999999", json={"status": "confirmed"}).status_code == 404

    listing = client.get("/api/evaluations/regressions", params={"project_id": pid})
    assert listing.status_code == 200, listing.text
    assert [item["id"] for item in listing.json()["items"]] == [failed_id, row_id]
    assert client.get("/api/evaluations/regressions", params={"project_id": other_pid}).json() == {"items": []}

    checked = client.post("/api/evaluations/regressions/check", params={"project_id": pid})
    assert checked.status_code == 200, checked.text
    result = checked.json()
    assert list(result.keys()) == ["checked", "failed", "passed", "skipped", "incomplete", "violations"]
    assert result["checked"] == 2 and result["passed"] == 1 and result["failed"] == 1
    assert result["incomplete"] == 0 and result["skipped"] == 0
    violation = result["violations"][0]
    assert violation["id"] == failed_id and violation["last_check_status"] == "failed"
    assert violation["violations"] == [f"requirement:{rid}"]
    assert "missing_golden" not in violation, "非 match_golden 约束不应注入 missing_golden 键"

    # 项目隔离：其他项目无 confirmed 约束，检查不得触及本项目约束。
    other_check = client.post("/api/evaluations/regressions/check", params={"project_id": other_pid}).json()
    assert other_check == {"checked": 0, "failed": 0, "passed": 0, "skipped": 0, "incomplete": 0, "violations": []}

    # 创建校验：空 note/不存在项目/跨项目文档/非法枚举。
    assert client.post("/api/evaluations/regressions", json={"project_id": pid, "chain": "requirement", "kind": "must_include", "note": " "}).status_code == 400
    assert client.post("/api/evaluations/regressions", json={"project_id": 999999, "chain": "requirement", "kind": "must_include", "note": "x"}).status_code == 400
    assert client.post("/api/evaluations/regressions", json={"project_id": pid, "kind": "bogus", "note": "x"}).status_code == 422
    assert client.get("/api/evaluations/regressions", params={"project_id": "bad"}).status_code == 422


def test_n2_regression_check_incomplete_and_missing_golden(env):  # noqa: F811
    client, factory = env
    pid, rid, tp = _seed(factory)
    case_id = _make_case(factory, pid, rid, tp, name="N2 金标对照用例", expected="审批通过并生成员工记录")
    dataset = client.post(
        "/api/evaluations/datasets",
        json={"project_id": pid, "target_type": "functional_testcase", "case_ids": [case_id], "name": "N2 金标对照数据集"},
    ).json()
    created = client.post(
        "/api/evaluations/regressions",
        json={
            "project_id": pid, "chain": "testcase", "case_type": "functional", "kind": "match_golden",
            "dataset_id": dataset["id"],
        },
    )
    assert created.status_code == 200, created.text
    row = created.json()
    assert row["dataset_id"] == dataset["id"] and row["chain"] == "testcase" and row["case_type"] == "functional"
    constraint_id = row["id"]
    client.patch(f"/api/evaluations/regressions/{constraint_id}", json={"status": "confirmed"})
    # 数据集创建后新增一条未纳入金标的有效用例 → 作用域内缺失金标，检查应为 incomplete 并显式报告。
    new_case = _make_case(factory, pid, rid, tp, name="N2 新增未入金标用例", expected="审批通过并生成员工记录")
    result = client.post("/api/evaluations/regressions/check", params={"project_id": pid})
    assert result.status_code == 200, result.text
    payload = result.json()
    assert payload["checked"] == 1 and payload["incomplete"] == 1 and payload["failed"] == 0
    entry = payload["violations"][0]
    assert entry["id"] == constraint_id and entry["last_check_status"] == "incomplete"
    assert entry["missing_golden"] == {"count": 1, "target_refs": [f"case:{new_case}"]}
    assert entry["violations"] == []

    # match_golden 校验：无 dataset_id/不存在数据集/类型不匹配 → 400。
    assert client.post(
        "/api/evaluations/regressions",
        json={"project_id": pid, "chain": "testcase", "case_type": "functional", "kind": "match_golden"},
    ).status_code == 400
    assert client.post(
        "/api/evaluations/regressions",
        json={"project_id": pid, "chain": "testcase", "case_type": "api", "kind": "match_golden", "dataset_id": dataset["id"]},
    ).status_code == 400


def test_n2_3b_openapi_operations_and_array_shape():
    spec = app.openapi()
    expected = {
        "/api/evaluations/datasets": {"get", "post"},
        "/api/evaluations/datasets/{dataset_id}": {"get"},
        "/api/evaluations/batches": {"get"},
        "/api/evaluations/sampling-plan": {"get"},
        "/api/evaluations/sampling": {"post"},
        "/api/evaluations/judge-calibration": {"get"},
        "/api/evaluations/regressions": {"get", "post"},
        "/api/evaluations/regressions/{constraint_id}": {"patch"},
        "/api/evaluations/regressions/check": {"post"},
    }
    for path, methods in expected.items():
        assert path in spec["paths"], path
        actual = {method for method in spec["paths"][path] if method in {"get", "post", "patch", "put", "delete"}}
        assert actual == methods, f"{path}: {actual}"
    batches_schema = spec["paths"]["/api/evaluations/batches"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert batches_schema["type"] == "array"
    assert batches_schema["items"]["$ref"].endswith("/EvaluationBatch")
    dataset_schema = spec["components"]["schemas"]["EvaluationDataset"]
    assert dataset_schema["properties"]["created_at"].get("anyOf") == [{"type": "string", "format": "date-time"}, {"type": "null"}]
    sample_schema = spec["components"]["schemas"]["EvaluationDatasetSample"]
    assert sample_schema["properties"]["is_verified"].get("anyOf") == [{"type": "boolean"}, {"type": "null"}]
    assert "missing_golden" not in spec["components"]["schemas"]["EvaluationRegressionCheckViolation"]["required"]
