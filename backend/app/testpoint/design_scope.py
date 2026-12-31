"""Live document lineage shared by navigation, list filters and Excel exports."""
from collections import Counter, defaultdict
from typing import NamedTuple

from sqlalchemy import and_, case, func, literal, select
from sqlalchemy.orm import Session

from app.core import fingerprint, review
from app.core.conflict import has_unresolved
from app.models import ApiSpec, Clarification, Document, DocumentVersion, Project, Requirement, TestCase, TestPoint


def requirement_filter(asset, document_id: int):
    """A document shortcut can only narrow the list, including for unassigned rows."""
    live = (select(Requirement.id).join(Document, Document.id == Requirement.document_id)
            .where(Document.id == document_id, Document.deleted_at.is_(None),
                   Requirement.deleted_at.is_(None),
                   Requirement.project_id.is_not_distinct_from(Document.project_id),
                   asset.project_id.is_not_distinct_from(Requirement.project_id)))
    return asset.requirement_id.in_(live)


class SourceChanged(ValueError):
    """The worker can no longer apply this plan to the selected source."""


class GenerationSource(NamedTuple):
    doc_id: int
    project_id: int | None
    version: int | None
    content_hash: str

    @classmethod
    def capture(cls, document):
        return cls(document.id, document.project_id, document.version, document.content_hash)

    def current(self, db, *, contract=None):
        """Run after reserving the writer, before applying a batch or each progress commit."""
        query = select(Document.id, Document.project_id, Document.version, Document.content_hash).where(
            Document.id == self.doc_id, Document.deleted_at.is_(None))
        if contract:
            api_id, spec_hash = contract
            query = query.join(ApiSpec, ApiSpec.document_id == Document.id).where(
                ApiSpec.id == api_id, ApiSpec.spec_hash == spec_hash)
        row = db.execute(query).first()
        return row is not None and tuple(row) == self


def guard_generation(db, doc_id, params, *, first=False):
    """Check the submitted scope against current rows, including after a background hand-off."""
    version = params.get("expected_version")
    pid = params.get("expected_project_id")
    if version is None and pid is None and not first:
        return
    row = db.execute(select(Document.version, Document.project_id, Document.doc_type, Project.status)
                     .outerjoin(Project, Project.id == Document.project_id)
                     .where(Document.id == doc_id, Document.deleted_at.is_(None))).first()
    if not row or (version is not None and row.version != version) or (
        pid is not None and row.project_id != pid
    ) or (row.project_id and row.status != "active"):
        raise SourceChanged("文档版本或所属项目已变化，请刷新列表后重新选择。")
    if first and (row.doc_type not in ("openapi", "api_markdown") or db.execute(
        select(TestPoint.id).join(ApiSpec, ApiSpec.id == TestPoint.api_spec_id)
        .where(ApiSpec.document_id == doc_id).limit(1)
    ).first()):
        raise ValueError("仅首次设计接口文档时可连续起草。检测到历史记录，请改用分步生成。")


def _points(*columns):
    return (select(*columns).select_from(TestPoint)
            .join(ApiSpec, ApiSpec.id == TestPoint.api_spec_id)
            .join(Document, Document.id == ApiSpec.document_id)
            .where(Document.deleted_at.is_(None), TestPoint.deleted_at.is_(None),
                   TestPoint.project_id.is_not_distinct_from(Document.project_id)))


def _cases(*columns):
    return (_points(*columns).join(TestCase, TestCase.test_point_id == TestPoint.id)
            .where(TestCase.deleted_at.is_(None), TestCase.case_type == "api",
                   TestCase.project_id.is_not_distinct_from(TestPoint.project_id)))


def point_filter(document_id: int):
    return TestPoint.id.in_(_points(TestPoint.id).where(Document.id == document_id))


def case_filter(document_id: int):
    return TestCase.id.in_(_cases(TestCase.id).where(Document.id == document_id))


class ReviewSources:
    """One request's lineage. A change to the source invalidates an open confirmation too."""

    # 执行清单也以同一条来源链核对只读用例行。其他入口只接收原模型。
    case_types = (TestCase,)

    def __init__(self, db: Session, items):
        self.db = db
        self.points = {row.id: row for row in items if isinstance(row, TestPoint)}
        point_ids = {row.test_point_id for row in items if isinstance(row, self.case_types)}
        self.points.update(self.load(TestPoint, point_ids - self.points.keys()))
        self.requirements = {row.id: row for row in items if isinstance(row, Requirement)}
        req_ids = {row.requirement_id for row in [*items, *self.points.values()] if not isinstance(row, Requirement)}
        self.requirements.update(self.load(Requirement, req_ids - self.requirements.keys()))
        self.contracts = {}
        api_points = [p.id for p in self.points.values() if p.api_spec_id]
        if api_points:
            query = _points(TestPoint.id, Document.id, Document.version, Document.content_hash, ApiSpec.spec_hash)
            self.contracts = {row[0]: tuple(row[1:]) for row in db.execute(query.where(TestPoint.id.in_(api_points)))}
        self.documents = {}
        if self.requirements:
            # Only headers here. Original text and quote/evidence are checked separately where required.
            headers = (select(Requirement.id, Document.id.label("doc_id"), Document.project_id, Document.deleted_at,
                              Document.version, Document.content_hash, DocumentVersion.version.label("linked"))
                       .join_from(Requirement, Document, Document.id == Requirement.document_id)
                       .outerjoin(DocumentVersion, (DocumentVersion.id == Requirement.document_version_id)
                                  & (DocumentVersion.document_id == Document.id))
                       .where(Requirement.id.in_(self.requirements.keys())))
            self.documents = {row.id: row for row in db.execute(headers)}
        self._revisions = {}

    def load(self, model, ids):
        ids.discard(None)
        if not ids:
            return {}
        return {row.id: row for row in self.db.query(model).filter(model.id.in_(ids)).populate_existing()}

    def revision(self, item):
        # Hash a shared parent once per page, never store a decision on the entity.
        if item not in self._revisions:
            point = self.points.get(item.test_point_id) if isinstance(item, TestCase) else None
            req = item if isinstance(item, Requirement) else self.requirements.get(item.requirement_id)
            self._revisions[item] = fingerprint.build({
                "record": review.revision(item),
                "point": self.revision(point) if point else None,
                "contract": self.contracts.get(item.id) if isinstance(item, TestPoint) else None,
                "requirement": self.revision(req) if req and req is not item else None,
                "document": tuple(self.documents.get(req.id, ())) if req is item else None,
            })
        return self._revisions[item]


def document_queue(db: Session, project_id: int, document_id: int, selected: set[int], point_ids: set[int]):
    """A navigation hint, never an approval decision. Two reads regardless of pagination.

    Only count the step to look at first on a branch. A draft under an unapproved
    point needs its point reviewed first. The destination still checks evidence.
    """
    focus_id = next(iter(selected)) if len(selected) == 1 else None
    # Only the selected branch needs a clarification count. A scalar query with
    # a fixed id avoids fetching questions for every requirement in the document.
    questions = (select(func.count(Clarification.id)).where(
        Clarification.requirement_id == focus_id, Clarification.status == "open",
    ).scalar_subquery() if focus_id is not None else literal(0))
    requirements = db.execute(
        select(Requirement.id, Requirement.title, Requirement.review_status, Requirement.stale,
               Requirement.meta["conflicts"].label("conflicts"), questions.label("questions"))
        .join(Document, Document.id == Requirement.document_id)
        .join(Project, Project.id == Document.project_id)
        .where(Project.id == project_id, Project.status == "active",
               Document.id == document_id, Document.deleted_at.is_(None),
               Requirement.project_id == project_id, Requirement.deleted_at.is_(None))
        .order_by(Requirement.priority, Requirement.id.desc())
    ).all()
    if not requirements or not selected.issubset({row.id for row in requirements}):
        return None
    by_requirement = defaultdict(Counter)
    chosen = {}
    outside = Counter()
    pending_case = and_(TestCase.status.in_(review.UNREVIEWED), TestCase.stale.is_(False))
    points = (
        select(TestPoint.id, TestPoint.requirement_id, TestPoint.review_status, TestPoint.stale,
               func.count(TestCase.id).label("cases"), func.sum(case((pending_case, 1), else_=0)).label("pending"))
        .join(Requirement, Requirement.id == TestPoint.requirement_id)
        .outerjoin(TestCase, and_(
            TestCase.test_point_id == TestPoint.id, TestCase.project_id == project_id,
            TestCase.requirement_id == TestPoint.requirement_id, TestCase.case_type == "functional",
            TestCase.deleted_at.is_(None)))
        .where(Requirement.project_id == project_id, Requirement.document_id == document_id,
               Requirement.deleted_at.is_(None), TestPoint.project_id == project_id, TestPoint.deleted_at.is_(None))
        .group_by(TestPoint.id)
    )
    for point in db.execute(points):
        if point.id in point_ids:
            chosen[point.id] = point.requirement_id
        work = by_requirement[point.requirement_id]
        if point.stale:
            continue
        if point.review_status in review.UNREVIEWED:
            work["review_point"] += 1
        elif point.review_status == "approved":
            work["review_case"] += point.pending
            if point_ids and point.id not in point_ids:
                outside[point.requirement_id] += point.pending
            if not point.cases:
                work["make_cases"] += 1
    if point_ids != chosen.keys() or (selected and not set(chosen.values()).issubset(selected)):
        return None
    current = selected or set(chosen.values())
    counts = Counter()
    first = {}
    sibling = None
    focus = None
    for row in requirements:
        if row.stale or has_unresolved(row.conflicts):
            continue
        if row.id in current:
            if row.id == focus_id and row.review_status == "approved":
                focus = {"requirement_id": row.id, "unreviewed_points": by_requirement[row.id]["review_point"],
                         "open_questions": row.questions}
            if len(current) == 1 and row.review_status == "approved" and outside[row.id]:
                sibling = {"requirement_id": row.id, "cases": outside[row.id]}
            continue
        if row.review_status in review.UNREVIEWED:
            work = {"review_requirement": 1}
        elif row.review_status == "approved":
            work = by_requirement.get(row.id, {"make_points": 1})
        else:
            continue
        for step, count in work.items():
            if count:
                counts[step] += count
                first.setdefault(step, {"id": row.id, "title": row.title, "step": step, "count": count})
    order = ("review_requirement", "review_case", "review_point", "make_cases", "make_points")
    return {
        "project_id": project_id, "document_id": document_id,
        "requirements": counts["review_requirement"], "points": counts["review_point"], "cases": counts["review_case"],
        "outside_points": sibling, "focus": focus,
        "next": next((first[step] for step in order if step in first), None),
    }


def summaries(db: Session, documents):
    ids = [d.id for d in documents if d.doc_type in ("openapi", "api_markdown")]
    if not ids:
        return {}
    specs = dict(db.execute(select(ApiSpec.document_id, func.count(ApiSpec.id))
                            .where(ApiSpec.document_id.in_(ids)).group_by(ApiSpec.document_id)).all())
    result = {i: dict(specs=specs.get(i, 0), points=0, available=0, cases=0) for i in ids}
    allowed = TestPoint.stale.is_(False) & (TestPoint.review_status != "rejected")
    counts = _points(Document.id, func.count(TestPoint.id), func.sum(case((allowed, 1), else_=0)))
    for doc, total, available in db.execute(counts.where(Document.id.in_(ids)).group_by(Document.id)):
        result[doc].update(points=total, available=available)
    cases = _cases(Document.id, func.count(TestCase.id))
    for doc, total in db.execute(cases.where(Document.id.in_(ids)).group_by(Document.id)):
        result[doc]["cases"] = total
    return result
