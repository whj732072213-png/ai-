"""只被 verify-change-review.py 的临时库调用。真实需求文字，接口、风险、回执均为本机演练。"""


def seed(db):
    from app.models import TestCase, Project

    db.get(Project, 101).name = "游轮期票 · 模拟接口"
    first = db.get(TestCase, 1)
    first.request = {"method": "GET", "path": "/redemptions", "query": {"ticket": "A"}}
    first.assertions = [{"type": "jsonpath", "path": "$.redeemed", "expect": True}]
    db.get(TestCase, 3).level = "P0"
    for i, ticket, field, value, name in (
        (4, "B", "redeemed", False, "同单乙票未兑换，仍未核销"),
        (5, "B", "redeemed", False, "同单乙票未兑换，仍未核销"),
        (6, "C", "redeemed", False, "他单丙票未兑换，仍未核销"),
        (7, "C", "redeemed", False, "他单丙票未兑换，仍未核销"),
        (9, "A", "times", 1, "重复回执后只核销一次"),
    ):
        db.add(
            TestCase(
                id=i,
                test_point_id=1,
                project_id=101,
                requirement_id=1,
                name=name,
                case_type="api",
                status="approved",
                assertions=[{"type": "jsonpath", "path": "$." + field, "expect": value}],
                request={"method": "GET", "path": "/redemptions", "query": {"ticket": ticket}},
            )
        )
    db.add(
        TestCase(
            id=8,
            test_point_id=1,
            project_id=101,
            requirement_id=1,
            name="待确认 · 回执迟到期间的退款策略",
            case_type="functional",
            status="needs_review",
            meta={"assistant_question": "回执迟到是否先挂起退款？"},
        )
    )
