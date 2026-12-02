"""审查报告 P0 缺陷回归：fuzz 指纹碰撞 / stale 复活 / 干净检出缓存 / 重复 hash / 路径编码 / 导出模板。"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core import fingerprint
from app.core.db import Base
from app.runner.executor import _render_path


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


# ---------------------------------------------------------------- P0-1 fuzz 指纹


def test_fuzz_key_is_content_addressed():
    base = dict(owner="api_spec:1", method="GET", path_template="/users/{id}", mutation_class="valid")
    a = fingerprint.fuzz_key(**base, request={"path_params": {"id": {"value": "1"}}})
    b = fingerprint.fuzz_key(**base, request={"path_params": {"id": {"value": "2"}}})
    assert a != b
    same = fingerprint.fuzz_key(**base, request={"path_params": {"id": {"value": "2"}}})
    assert same == b


def test_generate_and_store_no_duplicate_rows_for_same_class_samples(monkeypatch):
    """同一变异类别的多个 schemathesis 样例必须产生多行不同指纹，而不是同指纹僵尸行。"""
    import pathlib

    from app.casegen.service import generate_cases_and_store  # noqa: F401
    from app.models import TestPoint
    from app.parsers.openapi import parse_document
    from app.testpoint import service as tp_service
    from app.testpoint import schemathesis_gen

    RAW = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")
    db = _session()
    document, _ = parse_document(db, "sample", RAW)

    def fake_schema_points(api, spec_dict=None):
        return [
            {
                "title": "样例A",
                "source": "schemathesis",
                "api_spec_id": api.id,
                "extra": {"request": {"method": "GET", "path": api.path, "query": {"page": "1"}}},
            },
            {
                "title": "样例B",
                "source": "schemathesis",
                "api_spec_id": api.id,
                "extra": {"request": {"method": "GET", "path": api.path, "query": {"page": "2"}}},
            },
        ]

    monkeypatch.setattr(schemathesis_gen, "generate_points", fake_schema_points)
    stats = tp_service.generate_and_store(db, document, use_schemathesis=True, use_llm=False)
    assert stats["to_insert"] >= 2

    points = db.query(TestPoint).filter(TestPoint.api_spec_id.isnot(None), TestPoint.deleted_at.is_(None)).all()
    fingerprints = [p.fingerprint for p in points]
    assert len(fingerprints) == len(set(fingerprints)), "同类别多样例指纹不得重复"


# ---------------------------------------------------------------- P0-2 stale 复活


def test_interface_point_regeneration_revives_stale(monkeypatch):
    import pathlib

    from app.models import TestPoint
    from app.parsers.openapi import parse_document
    from app.testpoint import schemathesis_gen
    from app.testpoint import service as tp_service

    RAW = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    tp_service.generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    point = db.query(TestPoint).filter(TestPoint.api_spec_id.isnot(None)).first()
    point.stale = True
    db.commit()

    tp_service.generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    db.expire_all()
    assert db.get(TestPoint, point.id).stale is False


def test_requirement_point_regeneration_revives_stale():
    from app.models import BusinessRule, Requirement, TestPoint
    from app.testpoint import requirement_rules

    db = _session()
    requirement = Requirement(
        document_id=1, module_name="员工管理", title="员工入职审批", description="审批通过后才能创建账号，存在状态流转。",
        priority="P1", reasoning_type="explicit", fingerprint="req-fp-rv",
    )
    db.add(requirement)
    db.flush()
    db.add(BusinessRule(requirement_id=requirement.id, name="审批通过后才能创建账号", description="未审批通过不得创建", rule_type="state", is_explicit=True, fingerprint="rule-fp-rv"))
    db.commit()

    requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=False)
    point = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).first()
    point.stale = True
    db.commit()

    requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=False)
    db.expire_all()
    assert db.get(TestPoint, point.id).stale is False


def test_interface_case_regeneration_revives_stale():
    import pathlib

    from app.casegen.service import generate_cases_and_store
    from app.models import TestCase
    from app.parsers.openapi import parse_document
    from app.testpoint import service as tp_service

    RAW = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    tp_service.generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    generate_cases_and_store(db, document, use_llm=False)
    case = db.query(TestCase).filter(TestCase.deleted_at.is_(None)).first()
    case.stale = True
    db.commit()

    generate_cases_and_store(db, document, use_llm=False)
    db.expire_all()
    assert db.get(TestCase, case.id).stale is False


def test_functional_case_regeneration_revives_stale(monkeypatch):
    from app.casegen.functional import FunctionalCase, FunctionalCaseResult, generate_cases_for_points
    from app.models import Requirement, TestCase, TestPoint

    db = _session()
    requirement = Requirement(document_id=1, module_name="员工管理", title="员工入职审批", fingerprint="req-fp-fr")
    db.add(requirement)
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id, title="正常流程", description="描述", source="requirement",
        category="positive", priority="P1", expected_behavior="行为", review_status="draft", fingerprint="pt-fp-fr",
    )
    db.add(point)
    db.commit()

    def canned(*args, **kwargs):
        return (
            FunctionalCaseResult(
                cases=[FunctionalCase(title="正常入职并创建账号", steps=["提交"], expected_result="成功", covered_rules=[])]
            ),
            False,
        )

    monkeypatch.setattr("app.casegen.functional.call_structured", canned)
    generate_cases_for_points(db, [point.id])
    case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
    case.stale = True
    db.commit()

    generate_cases_for_points(db, [point.id])
    db.expire_all()
    assert db.get(TestCase, case.id).stale is False


# ---------------------------------------------------------------- P0-3 干净检出缓存降级


def test_get_cached_missing_table_returns_none(monkeypatch):
    from app.core import cache

    empty_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    empty_factory = sessionmaker(bind=empty_engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(cache, "SessionLocal", empty_factory)

    assert cache.get_cached("any-key") is None
    # 写缓存失败也不抛异常
    cache.set_cached("any-key", "{}")


# ---------------------------------------------------------------- P0-4 重复 content_hash


def test_parse_document_duplicate_hash_across_projects_no_500():
    from app.parsers.openapi import parse_document

    raw = "openapi: 3.0.0\ninfo: {title: t, version: '1'}\npaths: {}\n"
    db = _session()
    doc1, created1 = parse_document(db, "same.yaml", raw, project_id=1)
    doc2, created2 = parse_document(db, "same.yaml", raw, project_id=2)
    assert created1 is False and created2 is False
    assert doc1.id != doc2.id

    # 不指定项目再次导入：命中重复行不再 500，取其中一条
    doc3, created3 = parse_document(db, "same.yaml", raw, project_id=None)
    assert created3 is True
    assert doc3.id in (doc1.id, doc2.id)


# ---------------------------------------------------------------- P0-6 路径参数编码


def test_render_path_encodes_path_params():
    request = {"path_template": "/users/{id}/posts/{post}", "path_params": {"id": {"value": "../admin/delete"}, "post": {"value": "1?role=admin#frag"}}}
    rendered = _render_path(request)
    assert rendered == "/users/..%2Fadmin%2Fdelete/posts/1%3Frole%3Dadmin%23frag"
    assert "../" not in rendered.split("/posts")[0] or "%2F" in rendered


def test_render_path_normal_values_unchanged():
    assert _render_path({"path_template": "/users/{id}", "path_params": {"id": {"value": "42"}}}) == "/users/42"
    assert _render_path({"path": "/plain"}) == "/plain"


# ---------------------------------------------------------------- P1-13 导出模板 json_schema


def test_pytest_template_renders_json_schema_assertion():
    from jinja2 import Environment, FileSystemLoader
    from pathlib import Path

    template_dir = Path(__file__).parent.parent / "templates"
    env = Environment(loader=FileSystemLoader(str(template_dir)), autoescape=False, keep_trailing_newline=True)
    template = env.get_template("pytest_case.py.j2")
    payload = [
        {
            "func_name": "case_json_schema",
            "request": {"method": "POST", "path": "/x", "body": {}},
            "assertions": [{"type": "json_schema", "expect": {"type": "object"}}],
        }
    ]
    content = template.render(template_version="test", base_url="http://127.0.0.1", token="", cases_repr=repr(payload))
    assert "jsonschema.validate" in content
    assert "不支持的断言类型" in content
