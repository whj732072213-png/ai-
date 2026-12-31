"""N1 夜间缺陷修复：评测中心既有三个 P1 的失败测试先行（N1-1/N1-2/N1-3）。

- N1-1 历史未知样本状态质量误报：未知状态不得被计为通过/落入 no_issues；保留 sample_counts "null" 与既有语义。
- N1-2 testpoint + source_type=document：按文档有效需求确定测试点范围；空需求不得回退到未归属测试点。
- N1-3 评测分页/过滤归一：runs/samples 的 page/size 收敛到既有 _paginate 区间并回显生效值；SQL 与 Python 过滤分页同口径。
独立复核/真实迁移库 NULL 行为由本文件迁移库用例与 scripts/reproduce-evaluation-preexisting-p1.py 补充。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from types import SimpleNamespace

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.db import _alembic_config, get_db
from app.main import app
from app.models import (
    Document,
    EvaluationRun,
    EvaluationSampleResult,
    Project,
    Requirement,
    RequirementTestPoint,
    TestCase,
    TestPoint,
)
from tests.test_evaluation_truth import env  # noqa: F401


def _seed_basic(factory):
    """最小评测种子：项目 + 需求/测试点 + 通过/失败/待复核三条功能用例（返回可读 ids）。"""
    project = Project(name=f"N1 项目-{id(factory)}")
    with factory() as db:
        db.add(project)
        db.flush()
        requirement = Requirement(
            project_id=project.id, document_id=1, title="N1 需求", description="N1 描述",
            reasoning_type="explicit", review_status="draft", priority="P1", fingerprint=f"n1-req-{id(factory)}",
        )
        db.add(requirement)
        db.flush()
        point = TestPoint(
            project_id=project.id, requirement_id=requirement.id, title="N1 测试点",
            source="requirement", review_status="draft", priority="P1", expected_behavior="审批成功",
            fingerprint=f"n1-tp-{id(factory)}",
        )
        db.add(point)
        db.flush()
        cases = {
            "good": TestCase(
                project_id=project.id, requirement_id=requirement.id, test_point_id=point.id,
                name="N1 正常用例", steps=["打开页面", "提交申请"], expected_result="审批状态变为已提交并生成员工账号记录",
                case_type="functional", status="approved",
            ),
            "bad": TestCase(
                project_id=project.id, requirement_id=requirement.id, test_point_id=point.id,
                name="N1 缺预期用例", steps=[], expected_result="",
                case_type="functional", status="approved",
            ),
            "vague": TestCase(
                project_id=project.id, requirement_id=requirement.id, test_point_id=point.id,
                name="N1 模糊用例", steps=["打开"], expected_result="成功",
                case_type="functional", status="approved",
            ),
        }
        db.add_all(cases.values())
        db.commit()
        return {"project": project.id, "requirement": requirement.id, "point": point.id, "cases": {k: v.id for k, v in cases.items()}}


def _run_cases(client, project_id, case_ids):
    created = client.post(
        "/api/evaluations/runs",
        json={"project_id": project_id, "source_type": "manual_selection", "case_ids": case_ids, "name": "N1 回归任务"},
    )
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    assert executed.status_code == 200, executed.text
    return run_id


# ===========================================================================
# N1-1：历史未知状态质量误报
# ===========================================================================


def _conclusion(status, counts):
    from app.evaluation.service import _quality_conclusion

    return _quality_conclusion(SimpleNamespace(status=status, error_message="合成失败" if status == "failed" else ""), counts)


@pytest.mark.parametrize(
    "counts,label",
    [
        ({None: 2}, "全部 NULL"),
        ({"null": 2}, "全部 null 键"),
        ({"weird_status": 2}, "全部未知字符串"),
        ({"passed": 1, None: 1}, "通过 + NULL"),
        ({"passed": 1, "weird_status": 1}, "通过 + 未知字符串"),
        ({"skipped": 1, "weird_status": 1}, "跳过 + 未知"),
        ({"skipped": 1, None: 1}, "跳过 + NULL"),
    ],
)
def test_n1_1_unknown_statuses_never_no_issues(counts, label):
    result = _conclusion("completed", counts)
    assert result["code"] == "incomplete_results", f"{label}: 未知状态不得落入 no_issues：{result}"
    assert result["severity"] == "warning"
    assert result["label"] == "结果不完整"
    assert "未知" in result["text"] and "不等于通过" in result["text"]
    assert "未发现问题样本" not in result["text"]


@pytest.mark.parametrize(
    "counts,label",
    [
        ({"failed": 1, None: 1}, "失败 + NULL"),
        ({"failed": 1, "weird_status": 2}, "失败 + 未知"),
        ({"needs_review": 1, None: 1}, "待复核 + NULL"),
        ({"needs_review": 1, "weird_status": 1}, "待复核 + 未知"),
        ({"failed": 1, "needs_review": 1, None: 1}, "失败 + 待复核 + NULL"),
    ],
)
def test_n1_1_explicit_problems_not_masked_by_unknown(counts, label):
    result = _conclusion("completed", counts)
    assert result["code"] == "issues_found", f"{label}: 已发现问题不得被未知状态掩盖：{result}"
    assert result["severity"] == "warning"
    assert "失败" in result["text"] or "待复核" in result["text"]
    # 明确问题 + 未知：文本提示另有未知样本需核查，避免漏读。
    assert "未知" in result["text"], f"{label}: 应提示未知状态存在：{result}"


def test_n1_1_normal_no_issues_and_existing_semantics_unchanged():
    assert _conclusion("completed", {"passed": 3})["code"] == "no_issues"
    assert _conclusion("completed", {"passed": 3})["severity"] == "success"
    assert "不代表业务正确性已验证" in _conclusion("completed", {"passed": 3})["text"]
    assert _conclusion("completed", {"passed": 0, "failed": 0, "needs_review": 0, "skipped": 0})["code"] == "no_samples"
    assert _conclusion("completed", {"skipped": 3})["code"] == "all_skipped"
    assert _conclusion("completed", {"skipped": 3})["severity"] == "warning"
    failed = _conclusion("failed", {"passed": 3})
    assert failed["code"] == "execution_failed" and "不等于质量良好" in failed["text"]
    assert _conclusion("pending", {"passed": 3})["code"] == "pending"
    assert _conclusion("running", {"passed": 3})["code"] == "running"


def test_n1_1_unknown_string_status_end_to_end(env):  # noqa: F811
    client, factory = env
    seeded = _seed_basic(factory)
    run_id = _run_cases(client, seeded["project"], [seeded["cases"]["good"], seeded["cases"]["bad"]])
    with factory() as db:
        samples = db.query(EvaluationSampleResult).filter_by(run_id=run_id).order_by(EvaluationSampleResult.id).all()
        # 通过样本改成未知字符串；失败样本保持 failed：已有问题不得被未知状态掩盖。
        samples[0].overall_status = "weird_status"
        db.commit()
    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert report["sample_counts"]["weird_status"] == 1
    assert report["sample_counts"]["failed"] == 1
    assert report["quality_conclusion"]["code"] == "issues_found"
    assert "未知" in report["quality_conclusion"]["text"]

    with factory() as db:
        run = db.get(EvaluationRun, run_id)
        for sample in db.query(EvaluationSampleResult).filter_by(run_id=run_id).all():
            sample.overall_status = "weird_status"
            sample.issue_codes = []
        db.commit()
    report2 = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert report2["sample_counts"] == {"passed": 0, "failed": 0, "needs_review": 0, "skipped": 0, "weird_status": 2}
    assert report2["quality_conclusion"]["code"] == "incomplete_results"
    assert report2["quality_conclusion"]["label"] == "结果不完整"
    assert "未发现问题样本" not in report2["quality_conclusion"]["text"]


@pytest.fixture()
def migrated_db(tmp_path, monkeypatch):
    """真实 alembic head schema（overall_status 可空）临时库 + TestClient；不触碰正式库。"""
    db_path = tmp_path / "n1_migrated.db"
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
        yield db_path, TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def _insert_migrated_run(db_path, name: str, statuses: list[str | None], run_status: str = "completed") -> int:
    con = sqlite3.connect(str(db_path))
    try:
        cur = con.execute(
            "INSERT INTO evaluation_run (project_id, name, target_type, source_type, status, config_snapshot, target_snapshot, "
            "total_samples, completed_samples, failed_samples, skipped_samples, metric_summary, error_message, scope_total, scope_truncated, calibration_eligible) "
            "VALUES (1, ?, 'functional_testcase', 'manual_selection', ?, '{}', '[]', ?, ?, 0, 0, '{}', ?, ?, 0, 0)",
            (name, run_status, len(statuses), len(statuses), "合成失败" if run_status == "failed" else "", len(statuses)),
        )
        run_id = cur.lastrowid
        for index, status in enumerate(statuses):
            con.execute(
                "INSERT INTO evaluation_sample_result (run_id, target_ref, target_snapshot, rule_results, reference_results, judge_results, "
                "overall_status, issue_codes, human_review_status, human_review_note) VALUES (?, ?, '{}', '{}', '{}', '{}', ?, '[]', NULL, '')",
                (run_id, f"case:{index + 1}", status),
            )
        con.commit()
        return run_id
    finally:
        con.close()


def test_n1_1_real_migration_null_statuses_end_to_end(migrated_db):
    db_path, client = migrated_db
    cases = {
        "all_null": _insert_migrated_run(db_path, "N1-1 全部 NULL", [None]),
        "pass_null": _insert_migrated_run(db_path, "N1-1 通过+NULL", ["passed", None]),
        "failed_null": _insert_migrated_run(db_path, "N1-1 失败+NULL", ["failed", None, "passed"]),
        "skipped_null": _insert_migrated_run(db_path, "N1-1 跳过+NULL", ["skipped", None]),
        "normal": _insert_migrated_run(db_path, "N1-1 正常", ["passed", "passed"]),
    }
    all_null = client.get(f"/api/evaluations/runs/{cases['all_null']}/report").json()
    assert all_null["sample_counts"] == {"passed": 0, "failed": 0, "needs_review": 0, "skipped": 0, "null": 1}
    assert all_null["quality_conclusion"]["code"] == "incomplete_results"
    assert all_null["quality_conclusion"]["label"] == "结果不完整"
    assert "未知" in all_null["quality_conclusion"]["text"]

    pass_null = client.get(f"/api/evaluations/runs/{cases['pass_null']}/report").json()
    assert pass_null["sample_counts"]["null"] == 1 and pass_null["sample_counts"]["passed"] == 1
    assert pass_null["quality_conclusion"]["code"] == "incomplete_results"

    failed_null = client.get(f"/api/evaluations/runs/{cases['failed_null']}/report").json()
    assert failed_null["sample_counts"]["null"] == 1 and failed_null["sample_counts"]["failed"] == 1
    assert failed_null["quality_conclusion"]["code"] == "issues_found"
    assert "未知" in failed_null["quality_conclusion"]["text"]

    skipped_null = client.get(f"/api/evaluations/runs/{cases['skipped_null']}/report").json()
    assert skipped_null["quality_conclusion"]["code"] == "incomplete_results"
    assert skipped_null["quality_conclusion"]["code"] != "all_skipped"

    normal = client.get(f"/api/evaluations/runs/{cases['normal']}/report").json()
    assert normal["quality_conclusion"]["code"] == "no_issues"
    assert "null" not in normal["sample_counts"]


# ===========================================================================
# N1-2：testpoint + source_type=document
# ===========================================================================


def _seed_document_assets(client, factory):
    """构造两个项目/多文档/多需求/测试点与历史审计关联，覆盖 N1-2 边界。"""
    from app.models import BusinessRule  # noqa: F401  (保留模型关系检查)

    project = client.post("/api/projects", json={"name": "N1-2 文档测试点项目"}).json()["id"]
    other_project = client.post("/api/projects", json={"name": "N1-2 其他项目"}).json()["id"]
    with factory() as db:
        doc_main = Document(project_id=project, name="主文档.md", doc_type="markdown", raw="主文档", content_hash="n12-main", version=1)
        doc_other = Document(project_id=project, name="另一文档.md", doc_type="markdown", raw="另一文档", content_hash="n12-other", version=1)
        doc_empty = Document(project_id=project, name="空需求文档.md", doc_type="markdown", raw="空", content_hash="n12-empty", version=1)
        doc_cross = Document(project_id=other_project, name="跨项目文档.md", doc_type="markdown", raw="跨项目", content_hash="n12-cross", version=1)
        doc_deleted = Document(
            project_id=project, name="已删文档.md", doc_type="markdown", raw="已删", content_hash="n12-deleted", version=1,
            deleted_at=datetime.utcnow(),
        )
        db.add_all([doc_main, doc_other, doc_empty, doc_cross, doc_deleted])
        db.flush()

        def req(document, title, *, project_id=None, stale=False, deleted=False):
            row = Requirement(
                project_id=project_id or project, document_id=document.id, title=title, description=f"{title} 描述",
                reasoning_type="explicit", review_status="draft", priority="P1",
                fingerprint=f"n12-req-{title}-{document.id}", stale=stale,
                deleted_at=datetime.utcnow() if deleted else None,
            )
            db.add(row)
            db.flush()
            return row

        req_main_1 = req(doc_main, "主需求一")
        req_main_2 = req(doc_main, "主需求二")
        req_other = req(doc_other, "另一个文档需求")
        req_empty = req(doc_empty, "将失效的需求", stale=True)
        req_deleted = req(doc_main, "将删除的需求", deleted=True)
        req_cross = req(doc_cross, "跨项目需求", project_id=other_project)

        def point(requirement, title, *, project_id=None, stale=False, deleted=False):
            row = TestPoint(
                project_id=project_id or project, requirement_id=requirement.id if requirement else None,
                title=title, source="requirement", review_status="draft", priority="P1", expected_behavior="页面显示审批成功",
                fingerprint=f"n12-tp-{title}-{id(requirement)}", stale=stale,
                deleted_at=datetime.utcnow() if deleted else None,
            )
            db.add(row)
            db.flush()
            return row

        p_main_1 = point(req_main_1, "主需求一测试点")
        p_main_2 = point(req_main_2, "主需求二测试点")
        p_main_3 = point(req_main_2, "主需求二第二测试点")
        p_other_doc = point(req_other, "另一文档测试点")
        p_stale_point = point(req_main_1, "失效测试点", stale=True)
        p_deleted_point = point(req_main_1, "已删测试点", deleted=True)
        p_unassigned = point(None, "未归属测试点")
        p_deleted_req_point = point(req_deleted, "已删需求测试点")
        p_stale_req_point = point(req_empty, "失效需求测试点")
        p_cross = point(req_cross, "跨项目测试点", project_id=other_project)
        # 历史 RequirementTestPoint 仅为审计表，不是范围依据；仅此关联的测试点不得被纳入。
        p_audit_only = point(None, "仅历史审计表关联测试点")
        for req_row, pt_row in ((req_main_1, p_main_1), (req_main_2, p_main_2), (req_main_1, p_audit_only)):
            db.add(RequirementTestPoint(requirement_id=req_row.id, test_point_id=pt_row.id))
        db.commit()
        ids = {
            "project": project, "other_project": other_project,
            "doc_main": doc_main.id, "doc_other": doc_other.id, "doc_empty": doc_empty.id,
            "doc_cross": doc_cross.id, "doc_deleted": doc_deleted.id,
            "p_main_1": p_main_1.id, "p_main_2": p_main_2.id, "p_main_3": p_main_3.id,
            "p_other_doc": p_other_doc.id, "p_stale_point": p_stale_point.id, "p_deleted_point": p_deleted_point.id,
            "p_unassigned": p_unassigned.id, "p_deleted_req_point": p_deleted_req_point.id,
            "p_stale_req_point": p_stale_req_point.id, "p_cross": p_cross.id, "p_audit_only": p_audit_only.id,
        }
    return ids


def _create_testpoint_document_run(client, id_map, *, doc_key="doc_main", project_key="project", **extra):
    body = {
        "project_id": id_map[project_key],
        "target_type": "testpoint",
        "source_type": "document",
        "source_ref": f"doc:{id_map[doc_key]}",
        "name": "N1-2 测试点文档评测",
    }
    body.update(extra)
    return client.post("/api/evaluations/runs", json=body)


def test_n1_2_testpoint_document_scopes_to_document_valid_requirements(env):  # noqa: F811
    client, factory = env
    ids = _seed_document_assets(client, factory)
    response = _create_testpoint_document_run(client, ids)
    assert response.status_code == 200, response.text
    run = response.json()
    assert run["target_type"] == "testpoint"
    assert run["source_type"] == "document"
    assert run["scope_total"] == 3
    assert run["scope_truncated"] is False
    assert run["total_samples"] == 3
    with factory() as db:
        stored = db.get(EvaluationRun, run["id"])
        included = [item["test_point_id"] for item in (stored.target_snapshot or [])]
    assert included == [ids["p_main_1"], ids["p_main_2"], ids["p_main_3"]]
    for excluded in (
        "p_other_doc", "p_stale_point", "p_deleted_point", "p_unassigned", "p_deleted_req_point",
        "p_stale_req_point", "p_cross", "p_audit_only",
    ):
        assert ids[excluded] not in included, f"范围扩大/越界：{excluded} 不应进入文档评测"

    executed = client.post(f"/api/evaluations/runs/{run['id']}/execute", params={"wait": "true"})
    assert executed.status_code == 200, executed.text
    samples = client.get(f"/api/evaluations/runs/{run['id']}/samples", params={"size": 50}).json()
    assert samples["total"] == 3
    assert {item["target_ref"] for item in samples["items"]} == {
        f"testpoint:{ids['p_main_1']}", f"testpoint:{ids['p_main_2']}", f"testpoint:{ids['p_main_3']}",
    }


def test_n1_2_testpoint_document_empty_requirements_never_fallback_to_unassigned(env):  # noqa: F811
    client, factory = env
    ids = _seed_document_assets(client, factory)
    with factory() as db:
        before = db.query(EvaluationRun).count()

    # 空文档：无任何需求（但项目里存在未归属测试点/其他文档测试点）；不得扩大为全部/未归属测试点。
    empty = _create_testpoint_document_run(client, ids, doc_key="doc_empty")
    assert empty.status_code == 400, empty.text
    assert "没有匹配到可评测的测试点" in empty.json()["detail"]

    # 仅含失效需求（stale）的文档（doc_empty 里 req_empty 失效；p_stale_req_point 关联）同样无候选。
    with factory() as db:
        assert db.query(EvaluationRun).count() == before


def test_n1_2_testpoint_document_invalid_documents_are_rejected(env):  # noqa: F811
    client, factory = env
    ids = _seed_document_assets(client, factory)
    for doc_key, expected in (
        ("doc_deleted", "文档"),
        ("doc_cross", "文档"),
    ):
        response = _create_testpoint_document_run(client, ids, doc_key=doc_key)
        assert response.status_code == 400, f"{doc_key}: {response.text}"
        assert expected in response.json()["detail"]
    missing = client.post(
        "/api/evaluations/runs",
        json={
            "project_id": ids["project"], "target_type": "testpoint", "source_type": "document",
            "source_ref": "doc:999999", "name": "N1-2 缺失文档",
        },
    )
    assert missing.status_code == 400 and "文档不存在" in missing.json()["detail"]
    with factory() as db:
        assert db.query(EvaluationRun).count() == 0


def test_n1_2_testpoint_document_project_archived_and_scope_truncation(env):  # noqa: F811
    client, factory = env
    ids = _seed_document_assets(client, factory)
    # 样本上限截断：范围统计=截断前 3，只取 1 条；不静默少评。
    limited = _create_testpoint_document_run(client, ids, sample_limit=1)
    assert limited.status_code == 200, limited.text
    run = limited.json()
    assert run["scope_total"] == 3
    assert run["scope_truncated"] is True
    assert run["total_samples"] == 1
    with factory() as db:
        stored = db.get(EvaluationRun, run["id"])
        assert len(stored.target_snapshot or []) == 1

    with factory() as db:
        project = db.get(Project, ids["project"])
        project.status = "archived"
        db.commit()
    archived = _create_testpoint_document_run(client, ids)
    assert archived.status_code == 400
    assert "已归档" in archived.json()["detail"]


# ===========================================================================
# N1-3：评测分页/过滤归一
# ===========================================================================


def _insert_bulk_runs(factory, project_id: int, count: int) -> list[int]:
    with factory() as db:
        rows = [
            EvaluationRun(
                project_id=project_id, name=f"N1-3 批量任务-{index}", target_type="functional_testcase",
                source_type="manual_selection", status="completed", total_samples=0, config_snapshot={},
                target_snapshot=[], metric_summary={}, error_message="", scope_total=0,
            )
            for index in range(count)
        ]
        db.add_all(rows)
        db.commit()
        return [row.id for row in rows]


def _insert_bulk_samples(factory, run_id: int, count: int) -> None:
    with factory() as db:
        db.add_all(
            [
                EvaluationSampleResult(
                    run_id=run_id, target_ref=f"case:{index}", target_snapshot={}, rule_results={},
                    reference_results={}, judge_results={}, overall_status="passed", issue_codes=[],
                )
                for index in range(count)
            ]
        )
        db.commit()


def test_n1_3_runs_pagination_normalized_and_echoed(env):  # noqa: F811
    client, factory = env
    seeded = _seed_basic(factory)
    ids = _insert_bulk_runs(factory, seeded["project"], 505)
    assert len(ids) == 505

    expected_total = 505
    cases = [
        ({"page": 0, "size": 0}, 1, 1, 1),
        ({"page": -1, "size": -1}, 1, 1, 1),
        ({"page": 1, "size": 1}, 1, 1, 1),
        ({"page": 0, "size": 1}, 1, 1, 1),
        ({"page": 1, "size": 500}, 1, 500, 500),
        ({"page": 1, "size": 501}, 1, 500, 500),
        ({"page": 1, "size": 1000}, 1, 500, 500),
        ({"page": 2, "size": 500}, 2, 500, 5),
        ({"page": 1000, "size": 10}, 1000, 10, 0),
        ({"page": -5, "size": 1000}, 1, 500, 500),
    ]
    for params, exp_page, exp_size, exp_len in cases:
        payload = client.get("/api/evaluations/runs", params=params).json()
        assert payload["total"] == expected_total, params
        assert payload["page"] == exp_page and payload["size"] == exp_size, f"{params}: {payload['page']}/{payload['size']}"
        assert len(payload["items"]) == exp_len, params
        if exp_len:
            # 排序保持 id 倒序：第 1 页从最大 id 开始，后续页按偏移递减。
            expected_first = ids[-1 - (exp_page - 1) * exp_size]
            assert payload["items"][0]["id"] == expected_first, params
        if exp_len > 1:
            assert [item["id"] for item in payload["items"]] == sorted([item["id"] for item in payload["items"]], reverse=True)

    first = client.get("/api/evaluations/runs", params={"page": 0, "size": 0}).json()
    normal = client.get("/api/evaluations/runs", params={"page": 1, "size": 1}).json()
    assert first == normal, "page/size 归一后应与生效值首页一致"


def test_n1_3_samples_pagination_normalized_and_echoed(env):  # noqa: F811
    client, factory = env
    seeded = _seed_basic(factory)
    with factory() as db:
        run = EvaluationRun(
            project_id=seeded["project"], name="N1-3 大样本任务", target_type="functional_testcase",
            source_type="manual_selection", status="completed", total_samples=505, config_snapshot={},
            target_snapshot=[], metric_summary={}, error_message="", scope_total=505,
        )
        db.add(run)
        db.commit()
        run_id = run.id
    _insert_bulk_samples(factory, run_id, 505)

    cases = [
        ({"page": 0, "size": 0}, 1, 1, 1),
        ({"page": -1, "size": -1}, 1, 1, 1),
        ({"page": 0, "size": 1}, 1, 1, 1),
        ({"page": 1, "size": 1}, 1, 1, 1),
        ({"page": 1, "size": 500}, 1, 500, 500),
        ({"page": 1, "size": 501}, 1, 500, 500),
        ({"page": 1, "size": 1000}, 1, 500, 500),
        ({"page": 2, "size": 500}, 2, 500, 5),
        ({"page": 1000, "size": 10}, 1000, 10, 0),
        ({"page": -5, "size": 1000}, 1, 500, 500),
    ]
    for params, exp_page, exp_size, exp_len in cases:
        payload = client.get(f"/api/evaluations/runs/{run_id}/samples", params=params).json()
        assert payload["total"] == 505, params
        assert payload["page"] == exp_page and payload["size"] == exp_size, f"{params}: {payload['page']}/{payload['size']}"
        assert len(payload["items"]) == exp_len, params
        if exp_len:
            assert payload["items"][0]["id"] == min(item["id"] for item in payload["items"]), params
        if exp_len > 1:
            assert [item["id"] for item in payload["items"]] == sorted(item["id"] for item in payload["items"])


def test_n1_3_filtered_pagination_consistent_with_sql_pagination(env):  # noqa: F811
    client, factory = env
    seeded = _seed_basic(factory)
    run_id = _run_cases(client, seeded["project"], [seeded["cases"]["good"], seeded["cases"]["bad"], seeded["cases"]["vague"]])
    all_items = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"size": 500}).json()["items"]
    failed = next(item for item in all_items if item["overall_status"] == "failed")
    issue = failed["issue_codes"][0]
    client.patch(
        f"/api/evaluations/runs/{run_id}/samples/{failed['id']}/review",
        json={"human_review_status": "confirmed_issue", "note": "N1-3 分页回归", "duration_minutes": 1},
    )

    def sample_ids(params):
        payload = client.get(f"/api/evaluations/runs/{run_id}/samples", params=params).json()
        return payload, [item["id"] for item in payload["items"]]

    # issue 走 Python 过滤：page=0/size=0 归一后必须有结果且与第一页一致；total/items/page/size 同口径。
    p0, ids0 = sample_ids({"issue": issue, "page": 0, "size": 0})
    p1, ids1 = sample_ids({"issue": issue, "page": 1, "size": 1})
    assert p0["page"] == 1 and p0["size"] == 1 and p0["total"] == 1
    assert ids0 == ids1 == [failed["id"]]
    assert p0["total"] == len(ids0)

    # review_filter（Python 过滤）与 overall_status（SQL 过滤）各自及组合。
    for params in (
        {"review_filter": "reviewed", "page": 0, "size": 0},
        {"review_filter": "reviewed", "size": 501},
        {"review_filter": "pending", "page": 0, "size": 1},
        {"review_filter": "unreviewed", "page": -1, "size": 1000},
        {"overall_status": "failed", "page": 0, "size": 0},
        {"overall_status": "failed", "issue": issue, "page": 0, "size": 0},
        {"review_filter": "reviewed", "issue": issue, "page": 1, "size": 500},
        {"issue": "no_such_issue", "page": 0, "size": 0},
        {"review_filter": "pending", "page": 99, "size": 1},
    ):
        payload, ids = sample_ids(params)
        expected_size = 500 if params.get("size") in (501, 1000) else max(1, params.get("size", 20))
        expected_page = max(1, params.get("page", 1))
        assert payload["page"] == expected_page and payload["size"] == expected_size, f"{params}: {payload}"
        assert payload["total"] >= len(ids)
        # Python 过滤与 SQL 过滤的总数/页内容：对 total 做独立全量数组校验（同筛选、size=500）。
        full_params = {k: v for k, v in params.items() if k not in ("page", "size")}
        full = client.get(f"/api/evaluations/runs/{run_id}/samples", params={**full_params, "size": 500}).json()
        assert payload["total"] == full["total"], params
        if payload["total"] == 0:
            assert ids == []
        else:
            expected_ids = [item["id"] for item in full["items"]][(expected_page - 1) * expected_size : expected_page * expected_size]
            assert ids == expected_ids, f"{params}: 分页切片与过滤后全量不一致"

    # 无过滤 SQL 分支：page=0 归一后与 page=1 相同；size 越界回显生效值。
    no_filter_0, ids_nf0 = sample_ids({"page": 0, "size": 0})
    no_filter_1, ids_nf1 = sample_ids({"page": 1, "size": 1})
    assert no_filter_0["page"] == 1 and no_filter_0["size"] == 1
    assert ids_nf0 == ids_nf1 and len(ids_nf0) == 1
    assert no_filter_0["total"] == 3
    big = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"size": 1000}).json()
    assert big["size"] == 500 and big["total"] == 3 and len(big["items"]) == 3
