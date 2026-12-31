"""AI 评测页面验收的回归用例，覆盖选取、执行、报告和复核之间的接口。"""
from datetime import datetime

import pytest

from app.evaluation import metrics
from app.models import Document, EvaluationRun, Requirement, TestCase, TestPoint
from tests.test_evaluation_truth import env, _make_case, _make_dataset, _run, _seed

API = "/api/evaluations"


def golden(project, dataset, **extra):
    return dict(
        project_id=project,
        chain="testcase",
        kind="match_golden",
        case_type="functional",
        dataset_id=dataset["id"],
        **extra,
    )


def against(project, dataset):
    return dict(
        project_id=project,
        source_type="dataset",
        source_ref=f"dataset:{dataset['id']}",
        target_type="functional_testcase",
        metrics={"reference_match": True},
    )


@pytest.mark.parametrize("edit", ["deleted", "stale", "api", "other_project"])
@pytest.mark.parametrize("same_name", [True, False])
def test_reference_never_replaces_a_missing_original_with_a_sibling(env, edit, same_name):
    client, factory = env
    pid, rid, pt = _seed(factory)
    original = _make_case(factory, pid, rid, pt, name="柜台退票到账")
    dataset = _make_dataset(client, pid, [original])
    _make_case(factory, pid, rid, pt, name="柜台退票到账" if same_name else "退票撤销", status="draft")
    with factory() as db:
        row = db.get(TestCase, original)
        if edit == "deleted":
            row.deleted_at = datetime.utcnow()
        elif edit == "stale":
            row.stale = True
        elif edit == "api":
            row.case_type = "api"
        else:
            row.project_id = pid + 1
        db.commit()
    result = client.post(f"{API}/runs", json=against(pid, dataset))
    assert result.status_code == 400, result.text
    assert "没有可对照的有效用例" in result.json()["detail"]
    assert client.get(f"{API}/runs").json()["total"] == 0
    info = client.get(f"{API}/datasets", params={"project_id": pid, "availability": True}).json()["items"][0]
    assert info["matched_count"] == 0 and info["sample_count"] == 1
    assert info["availability_note"]
    detail = client.get(f"{API}/datasets/{dataset['id']}?availability=true").json()
    assert detail["samples"][0]["comparison_note"] == "找不到唯一有效的原用例"
    rule = client.post(f"{API}/regressions", json=golden(pid, dataset))
    assert rule.status_code == 400 and "没有可对照" in rule.json()["detail"]


def test_partial_match_is_explicit_and_keeps_only_the_right_snapshot(env):
    client, factory = env
    pid, rid, pt = _seed(factory)
    gone = _make_case(factory, pid, rid, pt, name="已撤单")
    valid = _make_case(factory, pid, rid, pt, name="受理单")
    ds = _make_dataset(client, pid, [gone, valid])
    with factory() as db:
        db.get(TestCase, gone).stale = True
        db.commit()
    info = client.get(f"{API}/datasets?availability=true").json()["items"][0]
    assert (info["sample_count"], info["matched_count"]) == (2, 1)
    url = f"{API}/datasets/{ds['id']}"
    assert all("comparison_note" not in row for row in client.get(url).json()["samples"])
    annotated = client.get(url, params={"availability": True}).json()["samples"]
    assert {row["sample_key"]: row["comparison_note"] for row in annotated} == {
        f"case:{gone}": "找不到唯一有效的原用例",
        f"case:{valid}": "",
    }
    run_id, run = _run(client, against(pid, ds))
    assert run["total_samples"] == 1
    assert set(run["config_snapshot"]["reference_map"]) == {str(valid)}
    samples = client.get(f"{API}/runs/{run_id}/samples").json()
    assert samples["total"] == 1 and samples["items"][0]["target_ref"] == f"case:{valid}"
    assert samples["items"][0]["overall_status"] == "passed"
    report = client.get(f"{API}/runs/{run_id}/report").json()
    assert report["scope"]["matched"] == 1
    assert f"用例 {gone}" in report["config_snapshot"]["dataset_scope"]["unmatched_labels"][0]


def test_regression_revalidates_before_enable_and_explains_a_later_loss(env):
    client, factory = env
    pid, rid, pt = _seed(factory)
    cid = _make_case(factory, pid, rid, pt)
    ds = _make_dataset(client, pid, [cid])
    url = f"{API}/regressions"
    draft, active = [client.post(url, json=golden(pid, ds)).json()["id"] for _ in range(2)]
    assert client.patch(f"{url}/{active}", json={"status": "confirmed"}).status_code == 200
    assert client.post(url + "/check", params={"project_id": pid}).json()["passed"] == 1
    with factory() as db:
        db.get(TestCase, cid).deleted_at = datetime.utcnow()
        db.commit()
    blocked = client.patch(f"{url}/{draft}", json={"status": "confirmed"})
    assert blocked.status_code == 400 and "没有可对照" in blocked.json()["detail"]
    assert client.post(url + "/check", params={"project_id": pid}).json()["skipped"] == 1
    rules = {i["id"]: i for i in client.get(url, params={"project_id": pid}).json()["items"]}
    assert rules[draft]["status"] == "draft"
    assert rules[active]["last_check_status"] == "skipped"
    assert "没有可对照" in rules[active]["availability_note"]
    assert client.patch(f"{url}/{active}", json={"status": "dismissed"}).status_code == 200


def test_regression_document_without_original_is_not_executable(env):
    client, factory = env
    pid, rid, pt = _seed(factory)
    cid = _make_case(factory, pid, rid, pt)
    ds = _make_dataset(client, pid, [cid])
    with factory() as db:
        db.add(Document(id=10, project_id=pid, name="另一份文档", raw="另存", fmt="txt", content_hash="other"))
        db.commit()
    response = client.post(f"{API}/regressions", json=golden(pid, ds, document_id=10))
    assert response.status_code == 400 and "没有可对照" in response.json()["detail"]


@pytest.mark.parametrize(
    "value",
    [
        "页面显示待确认",
        "页面显示“待确认”",
        "状态栏显示成功",
        "状态栏显示“成功”",
        "状态字段显示成功",
        "退款状态显示待确认",
        "返回状态为成功",
        "操作成功，返回 2 条",
        "状态：通过",
    ],
)
def test_observable_expected(value):
    assert metrics.metric_expected_verifiability({"expected_result": value})["status"] == "passed"


@pytest.mark.parametrize("value", ["成功", "状态正常", "页面显示正常", "返回成功", "系统运行正常", "操作成功，结果正确", "待确认", "待补充"])
def test_generic_expected(value):
    assert metrics.metric_expected_verifiability({"expected_result": value})["status"] == "needs_review"


def test_blind_sampling_hides_answers_in_search_totals_and_details_until_review(env):
    client, factory = env
    pid, rid, pt = _seed(factory)
    with factory() as db:
        db.add(
            Document(id=1, project_id=pid, name="原文.txt", raw="退款成功后显示核对时间。", fmt="txt", content_hash="raw")
        )
        req = db.get(Requirement, rid)
        req.title = "不可提前透露的需求标题"
        req.review_status = "approved"
        db.get(TestPoint, pt).review_status = "approved"
        db.commit()
    plan = client.get(API + "/sampling-plan", params={"project_id": pid}).json()
    assert plan["counts"]["blind"] == 1 and len(plan["items"]) == 1
    assert "title" not in plan["items"][0]
    run = client.post(API + "/sampling", json={"project_id": pid, "judge_enabled": False}).json()
    base = f"{API}/runs/{run['id']}"
    assert run["status"] == "completed" and not run["metric_summary"]
    report = client.get(base + "/report").json()
    assert report["quality_conclusion"]["code"] == "blind_pending"
    assert not report["issue_distribution"] and not report["metric_summary"]
    assert not sum(report["sample_counts"].values()) and report["review_summary"]["pending"] == 1
    endpoint = base + "/samples"
    sample = client.get(endpoint + "?review_filter=pending").json()["items"][0]
    assert sample["target_snapshot"]["blind"] and not sample["overall_status"]
    assert not sample["rule_results"] and not sample["issue_codes"] and not sample["target_ref"]
    for params in [{"q": "不可提前透露"}, {"basis": "explicit"}, {"issue": "no_evidence"}] + [
        {"overall_status": status} for status in ("passed", "failed", "skipped", "needs_review")
    ]:
        assert client.get(endpoint, params=params).json()["total"] == 0, params
    sid = sample["id"]
    for q in (f"需求 #{rid}", f"requirement:{rid}"):
        assert client.get(endpoint, params={"q": q}).json()["total"] == 0
    assert client.get(endpoint, params={"q": f"#{sid}"}).json()["total"] == 1
    hidden = client.get(f"{endpoint}/{sid}").json()
    assert not hidden["evidence_context"]["requirements"]
    assert "退款成功" in hidden["evidence_context"]["documents"][0]["excerpt"]
    assert "不可提前透露" not in str(hidden)
    detail = client.get(f"{endpoint}/{sid}?reveal=true").json()
    assert detail["target_snapshot"]["title"] == "不可提前透露的需求标题"
    assert detail["overall_status"] and detail["rule_results"]
    assert not client.get(f"{endpoint}/{sid}").json()["overall_status"]
    assert client.patch(
        f"{endpoint}/{sid}/review", json={"human_review_status": "confirmed_clean"}
    ).is_success
    assert client.get(endpoint, params={"q": "不可提前透露"}).json()["total"] == 1
    report = client.get(base + "/report").json()
    assert report["sample_counts"][detail["overall_status"]] == 1 and report["review_summary"]["pending"] == 0
    assert report["quality_conclusion"]["code"] != "blind_pending"


def _rerun(client, run):
    path = f"{API}/runs/{run}/recheck"
    preview = client.post(path, json={"dry_run": True}).json()
    new = client.post(path, json={"dry_run": False, "expected_fingerprint": preview["fingerprint"]}).json()
    base = f"{API}/runs/{new['id']}"
    assert client.post(base + "/execute?wait=true").is_success
    return base


def test_recheck_api_field_changes_and_sensitive_values(env):
    from app.models import ApiSpec
    from tests.test_evaluation_dataset import _make_api, _make_spec

    client, factory = env
    pid, rid, pt = _seed(factory)
    specid = _make_spec(factory)
    with factory() as db:
        spec = db.get(ApiSpec, specid)
    a, b = [
        _make_api(factory, pid, rid, pt, spec, assertions=[{"type": "status_code", "expect": 200}])
        for _ in range(2)
    ]
    with factory() as db:
        case = db.get(TestCase, a)
        case.request = {
            **case.request,
            "query": {"page": 1, "ticket": "oldPrivate"},
            "headers": {"Authorization": "oldPrivate"},
            "body": {"amount": 0, "nested": {"password": "oldPrivate"}},
        }
        db.commit()
    run, _ = _run(
        client,
        dict(project_id=pid, target_type="api_testcase", source_type="manual_selection", case_ids=[a, b]),
    )
    with factory() as db:
        case = db.get(TestCase, a)
        case.request = {
            **case.request,
            "query": {"page": 2, "ticket": "newPrivate"},
            "headers": {"Authorization": "newPrivate"},
            "body": {"amount": 55, "nested": {"password": "newPrivate"}},
        }
        db.get(TestCase, b).assertions = [{"type": "status_code", "expect": 201}]
        db.commit()
    base = _rerun(client, run)
    items = client.get(base + "/report").json()["comparison"]["items"]
    assert len(items) == 2 and all(item["content_changed"] for item in items)
    rows = client.get(base + "/samples").json()["items"]
    assert all("previous_fields" not in row for row in rows)
    details = [client.get(f"{base}/samples/{r['id']}").json() for r in rows]
    assert "oldPrivate" not in str(details) and "newPrivate" not in str(details)
    assert "newPrivate" not in str(rows)
    changes = {d["path"]: (d["before"], d["after"]) for d in details[0]["previous_fields"]["api_changes"]}
    assert changes["request.query.page"] == ("1", "2")
    assert changes["request.body.amount"] == ("0", "55")
    assert changes["request.query.ticket"] == ("已隐藏", "已隐藏")
    assert changes["request.headers.Authorization"] == ("已隐藏", "已隐藏")
    assertion = details[1]["previous_fields"]["api_changes"]
    assert len(assertion) == 1 and assertion[0]["path"] == "assertions[0].expect"
    assert (assertion[0]["before"], assertion[0]["after"]) == ("200", "201")
    unchanged = _rerun(client, int(base.rsplit("/", 1)[1]))
    for row in client.get(unchanged + "/samples").json()["items"]:
        assert "previous_fields" not in client.get(f"{unchanged}/samples/{row['id']}").json()


def test_failed_run_can_never_claim_improvement(env):
    client, factory = env
    pid, rid, pt = _seed(factory)
    cid = _make_case(factory, pid, rid, pt, expected="成功")
    run, _ = _run(client, dict(project_id=pid, source_type="manual_selection", case_ids=[cid]))
    with factory() as db:
        db.get(EvaluationRun, run).status = "failed"
        db.get(TestCase, cid).expected_result = "订单状态为已支付"
        db.commit()
    path = f"{API}/runs/{run}/recheck"
    assert "不能直接比较" in client.post(path, json={"dry_run": True}).json()["note"]
    result = client.get(_rerun(client, run) + "/report").json()["comparison"]
    assert not result["comparable"] and not result["improved"] and not result["items"]


@pytest.mark.parametrize("missing_id", [False, True])
def test_historical_mismatch_is_visible_and_cannot_be_reused(env, missing_id):
    from copy import deepcopy

    client, factory = env
    pid, rid, pt = _seed(factory)
    case = _make_case(factory, pid, rid, pt)
    dataset = _make_dataset(client, pid, [case])
    run, _ = _run(client, against(pid, dataset))
    pending = client.post(API + "/runs", json=against(pid, dataset)).json()["id"]
    with factory() as db:
        for run_id in (run, pending):
            item = db.get(EvaluationRun, run_id)
            config = deepcopy(item.config_snapshot)
            reference = config["source_context"]["references"][str(case)]
            if missing_id:
                reference.pop("case_id")
            else:
                reference["case_id"] = case + 1
            item.config_snapshot = config
        db.commit()
    base = f"{API}/runs/{run}"
    report = client.get(base + "/report").json()
    assert report["quality_conclusion"]["code"] == "reference_mismatch"
    assert report["quality_conclusion"]["severity"] == "error"
    assert client.post(base + "/recheck", json={"dry_run": True}).status_code == 409
    assert client.post(f"{API}/runs/{pending}/execute?wait=true").status_code == 409
    assert client.get(f"{API}/runs/{pending}").json()["status"] == "pending"


def test_api_editor_defaults_and_sensitive_assertion_are_not_misleading():
    from app.evaluation.api_fields import api_changes, public_snapshot

    before = {"request": {"method": "GET", "path": "/voyages", "query": {"page": 1}}}
    after = {"request": {**before["request"], "path_template": "/voyages", "path_params": {}}}
    assert api_changes(before, after) == []
    before["assertions"] = [{"path": "$.user.token", "expect": "neverSerialize"}]
    after["assertions"] = [{"path": "$.user.token", "expect": "alsoHidden"}]
    changes = api_changes(before, after)
    assert len(changes) == 1 and changes[0]["protected"]
    assert "neverSerialize" not in str(public_snapshot(before))
    assert "alsoHidden" not in str(public_snapshot(after))
    assert "neverSerialize" not in str(changes) and "alsoHidden" not in str(changes)
    after["request"]["query"] = {"page": True}
    assert api_changes(before, after)[0]["after"] == "true"


def test_optional_basis_work_is_counted_separately_until_review_then_needs_info(env):
    client, factory = env
    pid, rid, pt = _seed(factory)
    ids = [
        _make_case(factory, pid, rid, pt, name=name, reasoning_type=kind, expected="退款为 39 元")
        for name, kind in [("审批重试", "unknown"), ("订单释放", "unknown"), ("普通审批", "explicit")]
    ]
    run, _ = _run(
        client,
        dict(
            project_id=pid,
            source_type="manual_selection",
            case_ids=ids,
            metrics={"expected_verifiability": True, "duplicate_detection": False},
        ),
    )
    path = f"{API}/runs/{run}"

    def counts():
        page = client.get(API + "/runs", params={"project_id": pid, "include_pending": True}).json()
        summary = client.get(path + "/report").json()["review_summary"]
        optional = page["basis_review_counts"].get(str(run), 0)
        pending = page["pending_counts"][str(run)]
        assert (optional, pending) == (summary["unreviewed_unknown"], summary["pending"])
        return optional, pending

    assert counts() == (2, 0)
    assert not client.get(API + "/runs", params={"project_id": pid, "pending_only": True}).json()["items"]
    first = client.get(path + "/samples?review_filter=unreviewed&basis=unknown").json()["items"][0]
    review = f"{path}/samples/{first['id']}/review"
    assert client.patch(review, json={"human_review_status": "needs_info", "note": "重复审批要去重吗"}).is_success
    assert counts() == (1, 1)
    incomplete = client.get(path + "/samples?review_filter=needs_info").json()
    assert incomplete["total"] == 1 and incomplete["items"][0]["human_review_note"] == "重复审批要去重吗"
    assert client.patch(review, json={"human_review_status": "confirmed_issue", "note": "已核实"}).is_success
    assert counts() == (1, 0)
    assert client.get(path + "/samples?review_filter=needs_info").json()["total"] == 0


def test_find_samples_by_original_number_or_sample_number_without_collisions(env):
    client, factory = env
    pid, rid, pt = _seed(factory)
    first = _make_case(factory, pid, rid, pt, name="同名")
    other = _make_case(factory, pid, rid, pt, name="同名")
    _run(client, dict(project_id=pid, source_type="manual_selection", case_ids=[first]))
    run, _ = _run(client, dict(project_id=pid, source_type="manual_selection", case_ids=[first, other]))
    endpoint = f"{API}/runs/{run}/samples"

    def matches(q):
        return [row["target_ref"] for row in client.get(endpoint, params={"q": q}).json()["items"]]

    assert len(matches("同名")) == 2
    assert set(matches(str(other))) == {f"case:{first}", f"case:{other}"}
    assert matches(f"用例 {other}") == [f"case:{other}"]
    assert matches(f"用例编号 {other}") == [f"case:{other}"]
    assert matches(f"样本 {other}") == [f"case:{first}"]
    assert matches(f"#{other}") == [f"case:{first}"]
    assert matches(f"样本 #{other}") == [f"case:{first}"]
    for keyword in (f"用例 #{other}", f"用例#{other}", f"case:{other}"):
        assert matches(keyword) == [f"case:{other}"]
    assert matches(f"测试点 #{other}") == []
    assert matches("用例 #" + "9" * 300) == []
    for kind, name, object_id in [("requirement", "需求", rid), ("testpoint", "测试点", pt)]:
        current, _ = _run(
            client,
            dict(project_id=pid, target_type=kind, source_type="manual_selection", case_ids=[object_id]),
        )
        endpoint = f"{API}/runs/{current}/samples"
        assert matches(f"{name} #{object_id}") == [f"{kind}:{object_id}"]
        assert matches(f"用例 #{object_id}") == []


def test_plain_numbers_and_legacy_hash_work_in_candidates_and_history(env):
    client, factory = env
    pid, rid, point = _seed(factory)
    first = _make_case(factory, pid, rid, point, name="操作员订单复核")
    second = _make_case(factory, pid, rid, point, name=f"标题含编号 {first} 的说明")
    base = dict(project_id=pid, target_type="functional_testcase")

    def find(q, **params):
        return [
            it["id"]
            for it in client.get(API + "/candidates", params={**base, "q": q, **params}).json()["items"]
        ]

    for q in (str(first), f"#{first}", f"编号 {first}", f"用例编号 {first}", f"用例 {first}", f"＃{first}"):
        assert find(q) == [first]
    assert find("标题含编号") == [second]
    assert find(f"需求编号 {first}") == []
    assert find(str(rid), target_type="requirement") == [rid]
    assert find(f"测试点编号 {point}", target_type="testpoint") == [point]
    assert find("9" * 1000) == []
    primary, _ = _run(
        client, dict(project_id=pid, source_type="manual_selection", case_ids=[first], name="发起退款")
    )
    _run(
        client,
        dict(project_id=pid, source_type="manual_selection", case_ids=[second], name=f"标题含数字 {primary}"),
    )
    for q in (str(primary), f"#{primary}", f"报告 {primary}", f"任务编号 {primary}", f"编号 {primary}"):
        rows = client.get(API + "/runs", params={"project_id": pid, "q": q}).json()
        assert rows["total"] == 1 and rows["items"][0]["id"] == primary


def test_unverified_reference_stays_visible_but_is_not_offered_for_comparison(env):
    from app.models import EvaluationDatasetSample

    client, factory = env
    pid, rid, pt = _seed(factory)
    original = _make_case(factory, pid, rid, pt)
    ds = _make_dataset(client, pid, [original])
    with factory() as db:
        row = db.query(EvaluationDatasetSample).filter_by(dataset_id=ds["id"]).one()
        row.is_verified = False
        db.commit()
    detail = client.get(f"{API}/datasets/{ds['id']}?availability=true").json()
    assert detail["samples"][0]["comparison_note"] == "快照未确认"
    assert client.post(f"{API}/runs", json=against(pid, ds)).status_code == 400


def test_legacy_baseline_freezes_original_number_from_verified_sample_key(env):
    from app.models import EvaluationDatasetSample

    client, factory = env
    pid, rid, pt = _seed(factory)
    cid = _make_case(factory, pid, rid, pt)
    ds = _make_dataset(client, pid, [cid])
    with factory() as db:
        sample = db.query(EvaluationDatasetSample).filter_by(dataset_id=ds["id"]).one()
        sample.reference_case_snapshot = {
            k: v for k, v in sample.reference_case_snapshot.items() if k != "case_id"
        }
        db.commit()
    run_id, _ = _run(client, against(pid, ds))
    with factory() as db:
        config = db.get(EvaluationRun, run_id).config_snapshot
        assert config["source_context"]["references"][str(cid)]["case_id"] == cid
        assert (
            "case_id"
            not in db.query(EvaluationDatasetSample)
            .filter_by(dataset_id=ds["id"])
            .one()
            .reference_case_snapshot
        )


def test_first_and_last_query_parameter_changes_are_readable_without_disclosing_hidden_values():
    from app.evaluation.api_fields import api_changes

    empty = {"request": {"query": {}}}
    populated = {"request": {"query": {"cabin": "A12", "ticket": "doNotShow"}}}
    added = api_changes(empty, populated)
    assert added == [
        {"path": "request.query.cabin", "before": "未设置", "after": "A12", "protected": False},
        {"path": "request.query.ticket", "before": "未设置", "after": "已隐藏", "protected": True},
    ]
    assert api_changes(populated, empty) == [
        {**item, "before": item["after"], "after": item["before"]} for item in added
    ]
