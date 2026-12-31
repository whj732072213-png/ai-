"""用例直接引用的需求和测试点所属需求不能互相替代。"""
import pytest

from app.evaluation import metrics
from app.models import Requirement, TestCase, TestPoint
from tests.test_evaluation_truth import env, _make_case, _run, _seed


def test_review_uses_the_links_at_selection_and_preserves_the_prior_report(env):
    client, factory = env
    project, original, point = _seed(factory)
    with factory() as db:
        other = Requirement(project_id=project, document_id=1, title="离职交接",
                            description="离职生效后应停用账号。", fingerprint="different-basis")
        db.add(other)
        db.commit()
        another = other.id
    good = _make_case(factory, project, original, point, name="入职审批", expected="员工账号状态为已开通")
    bad = _make_case(factory, project, another, point, name="离职停用", expected="员工账号状态为已停用")
    body = {"project_id": project, "source_type": "manual_selection", "case_ids": [good, bad]}
    base = "/api/evaluations/runs"
    created = client.post(base, json=body)
    assert created.status_code == 200, created.text
    path = f"{base}/{created.json()['id']}"
    # 选样后纠正正式资产。旧任务仍须查出取样时的错挂，新任务应恢复。
    with factory() as db:
        second = TestPoint(project_id=project, requirement_id=another, source="requirement",
                           title="停用账号", expected_behavior="禁止使用已离职账号", fingerprint="leave-link")
        db.add(second)
        db.flush()
        db.get(TestCase, bad).test_point_id = second.id
        db.commit()
    done = client.post(path + "/execute", params={"wait": "true"})
    assert done.status_code == 200, done.text
    samples = client.get(path + "/samples").json()["items"]
    records = {x["target_snapshot"]["case_id"]: x for x in samples}
    assert records[good]["rule_results"]["traceability"]["status"] == "passed"
    issue = records[bad]["rule_results"]["traceability"]
    assert issue["status"] == "failed", issue
    assert records[bad]["issue_codes"].count("case_point_requirement_mismatch") == 1
    report = client.get(path + "/report").json()
    assert report["sample_counts"]["failed"] == 1
    assert report["metric_summary"]["traceability"]["value"] == 50.0
    corrected, detail = _run(client, body)
    assert detail["metric_summary"]["traceability"]["value"] == 100.0
    assert client.get(f"{base}/{corrected}/report").json()["sample_counts"]["failed"] == 0
    assert client.get(path + "/report").json()["sample_counts"]["failed"] == 1


@pytest.mark.parametrize("source", ["requirement", "rule", "schemathesis"])
def test_explicit_inconsistent_links_are_not_a_contract_only_exemption(source):
    mismatched = dict(requirement_id=3, test_point_id=7)
    info = metrics.metric_business_association(mismatched, source, {3, 4}, {7: 4})
    assert info["status"] == "failed", info
    assert info["issues"] == ["case_point_requirement_mismatch"]
    assert metrics.metric_business_association(mismatched, source, {3}, {7: 3})["status"] == "passed"
    contract = metrics.metric_business_association({"test_point_id": 7}, source, set(), {7: None})
    assert contract["status"] == ("failed" if source == "requirement" else "not_applicable")


@pytest.mark.parametrize("value, expected", [
    ({"requirement_id": 3}, "passed"),
    ({"test_point_id": 7}, "passed"),
    ({"requirement_id": 3, "test_point_id": 7}, "passed"),
    ({"requirement_id": 3, "test_point_id": 8}, "failed"),
    ({}, "skipped"),
])
def test_independent_traceability_and_unknown_evidence(value, expected):
    assert metrics.metric_traceability(value, {3, 4}, {7: 3, 8: 4})["status"] == expected
