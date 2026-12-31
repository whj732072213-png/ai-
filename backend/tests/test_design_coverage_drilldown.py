"""The user must be able to tell a citation count from a concrete, covered action."""
from app.casegen import exporter
from app.models import TestCase
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api


def test_no_unmatched_case_is_lost_or_exposed_in_export_preview(api, tmp_path, monkeypatch):
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path/"exports")
    c, sessions = api
    clause = "库管员必须复核特殊物料清单"
    rid, points, ids = prepare(api, "背景：过去使用纸质清单。\n"+clause+"。")
    approve_all(c, points, ids)
    state = progress(c,rid)
    checks = state["source_coverage"]["checks"]
    assert checks["planned"] == 0 and checks["unmapped"] == 1
    assert checks["gaps"] == [{"line":2,"quote":clause}]
    assert checks["unmatched_cases"] == len(ids) > 0
    assert checks["unmatched"] == [{"line":2,"case_id":i,"basis":clause} for i in sorted(ids)]
    preview = c.post("/api/testcases/export-excel?dry_run=true",json={"project_id":11,"case_ids":ids[:1]}).json()
    assert preview["design_checks"]["unmatched_cases"] == 1
    assert "unmatched" not in preview["design_checks"] and clause not in str(preview)
    with sessions() as db:
        db.get(TestCase, ids[0]).stale = True
        db.commit()
    reviewed = progress(c,rid)["source_coverage"]["checks"]
    assert ids[0] not in {s["case_id"] for s in reviewed["unmatched"]}


def test_unreviewed_and_open_questions_are_separate_from_unmatched(api):
    c,_ = api
    rid, points, ids = prepare(api,"会员支付成功后15分钟内可以申请退款。")
    assert len(ids) == 3
    approve_all(c,points,ids[:1])
    info = progress(c,rid)["source_coverage"]["checks"]
    assert info["unmatched_cases"] == 0 and info["unmatched"] == []
    assert info["planned"] + info["exploratory"] == 3 and info["exploratory"] > 0
    assert sum(item["case_id"] is None for item in info["rows"]) == 2
    assert all(r["question"] for r in info["rows"] if r["exploratory"])
