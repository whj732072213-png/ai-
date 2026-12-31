"""跨需求核对退款受理方向。仅提问，不裁决退款权，也不改已审资产。"""
import re
from collections import defaultdict

from sqlalchemy.orm import Session

from app.models import Requirement, TestPoint
from app.requirement.ambiguity import _persist_findings
from app.requirement.permissions import roles_in

_STATE = re.compile(r"未(?:完成)?(?:自动)?核销|已(?:完成)?(?:自动)?核销|完成核销|核销完成")
_PRODUCT = re.compile(r"期票|门票|船票|机票|定金|尾款|订单")
_EXCEPTION = re.compile(r"特批|例外|除外|超时|征用|部分退|分次|特殊|人工|待确认|现状|历史|如果|\d")
_ACCEPT = re.compile(r"退款(?:请求|申请)(?:可|允许|被)?(?:正常|成功)?受理|允许(?:发起|申请)?退款")
_DENY = re.compile(r"(?:拒绝|拦截)(?:该笔)?退款(?:请求|申请)|退款(?:请求|申请)(?:被)?(?:拒绝|拦截)|不允许(?:发起|申请)?退款")


def _direction(point):
    expected = point.expected_behavior or ""
    scene = point.title + " " + expected
    if "退款" not in scene or _EXCEPTION.search(scene):
        return
    states = {"未核销" if m.startswith("未") else "已核销" for m in _STATE.findall(scene)}
    objects = set(_PRODUCT.findall(scene))
    if len(states) != 1 or len(objects) != 1:
        return
    allow = bool(_ACCEPT.search(expected)) and "不允许" not in expected
    deny = bool(_DENY.search(expected))
    if allow == deny:
        return
    roles = roles_in(scene) or roles_in(point.description)
    return (objects.pop(), states.pop(), roles), allow


def _conditions(owner, point, product):
    # 需求可描述初始状态，测试点明确完成状态转换后才申请退款。仅归一化纯兑换
    # 前置，保留渠道、角色、人工特批等限制，并在问题中列出原前置供人核对。
    for condition in owner.preconditions or []:
        exchange = re.fullmatch(rf"(.*?){re.escape(product)}(?:已|完成)兑换(?:但未核销)?", str(condition))
        yield exchange[1] + product + "完成兑换" if exchange else str(condition)
    yield from (str(item) for item in point.preconditions or [])


def review_refund_points(db: Session, requirement: Requirement) -> list[str]:
    """仅比对同项目、同一文档版本和模块中的有效测试点，跳过状态转换和资金到账等不同阶段。"""
    rows = (
        db.query(TestPoint, Requirement)
        .join(Requirement, TestPoint.requirement_id == Requirement.id)
        .filter(
            Requirement.document_id == requirement.document_id,
            Requirement.project_id == requirement.project_id,
            Requirement.document_version_id == requirement.document_version_id,
            Requirement.module_name == requirement.module_name,
            Requirement.deleted_at.is_(None),
            Requirement.stale.is_(False),
            Requirement.review_status != "rejected",
            TestPoint.deleted_at.is_(None),
            TestPoint.stale.is_(False),
            TestPoint.review_status != "rejected",
            TestPoint.expected_behavior.contains("退款"),
        )
        .order_by(TestPoint.id)
    )
    groups = defaultdict(lambda: {True: [], False: []})
    owners = {}
    for point, owner in rows:
        match = _direction(point)
        if match:
            (product, state, roles), allow = match
            conditions = tuple(_conditions(owner, point, product))
            groups[product, state, roles, conditions][allow].append(point)
            owners[owner.id] = owner
    findings = []
    for (product, state, roles, conditions), sides in groups.items():
        ids = sorted({p.requirement_id for p in sides[True] + sides[False]})
        if not sides[True] or not sides[False] or requirement.id not in ids:
            continue
        context = "、".join(str(x) for x in (*conditions, *roles, product + state))
        accept = "、".join(f"#{p.id}" for p in sides[True])
        deny = "、".join(f"#{p.id}" for p in sides[False])
        source = "。".join(
            f"需求 #{rid} 的前置为{'、'.join(map(str, owners[rid].preconditions))}"
            for rid in ids
            if owners[rid].preconditions
        )
        findings.append(
            dict(
                kind="inconsistency",
                requirement_ids=ids,
                question=f"{context}时，退款申请应受理还是拒绝？请核对适用条件。",
                reason=f"测试点 {accept} 预期受理，{deny} 预期拒绝。请先核实两组场景是否同一条件。{source}",
            )
        )
    _persist_findings(db, list(owners.values()), findings)
    return [f["question"] for f in findings]
