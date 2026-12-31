"""历史回读要求。接口用例只写接口字段，Web 场景保留来源和清理步骤。"""
from app.core.version_snapshots import api_case, web_scenario
from app.models import E2EScenario, TestCase as Case


def test_generated_and_backfilled_api_case_share_the_old_format():
    fields = dict(name="订单查询", request={"method": "GET"}, assertions=[{"status": 200}],
                  level="P1", status="draft", review_reason=None, version=3)
    case = Case(**fields, case_type="api", steps=["额外字段不能进入旧快照"])
    assert api_case(case) == fields


def test_web_history_keeps_steps_and_provenance_but_not_live_review_state():
    fields = dict(project_id=7, module="退款", name="申请退款", code="REF-1", description=None,
                  priority="P1", preconditions=[], steps=[{"action": "click"}],
                  cleanup_steps=[{"action": "reload"}], enabled=False, requires_write=True,
                  requirement_id=11, schema_version="1.0", suggested_mode="regression",
                  source_type="case", source_test_case_id=100, source_test_point_id=20,
                  source_case_version=3, source_case_hash="example", source_meta={"version": 1})
    scenario = E2EScenario(**fields, review_status="approved")
    assert web_scenario(scenario) == fields
    scenario.preconditions = scenario.steps = scenario.cleanup_steps = scenario.schema_version = None
    assert web_scenario(scenario) == {**fields, "steps": [], "cleanup_steps": []}
