"""需求 → E2E 场景草稿（半自动生成）回归：LLM 路径、降级模板、非法输出、404、无副作用。"""
import json
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.e2e import ai
from app.e2e.validation import validate_scenario_steps
from app.main import app
from app.models import BusinessRule, Document, E2EEnvironment, E2EScenario, Project, Requirement

VALID_DRAFT = ai.E2EScenarioDraft(
    name="员工新增冒烟草稿",
    module="员工管理",
    description="新增员工并验证保存成功",
    priority="P1",
    steps=[
        ai.E2EDraftStep(action="navigate", url="/form"),
        ai.E2EDraftStep(action="fill", target={"type": "label", "name": "员工姓名"}, value="E2E测试"),
        ai.E2EDraftStep(action="click", target={"type": "role", "role": "button", "name": "保存"}),
        ai.E2EDraftStep(action="assert_text", target={"type": "text", "name": "保存成功"}, expected="保存成功"),
    ],
    cleanup_steps=[ai.E2EDraftStep(action="navigate", url="/list")],
    uncertainties=["按钮文案为推断，需人工校对"],
)


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), factory


def _seed(factory):
    db = factory()
    project = Project(name="HR")
    db.add(project)
    db.flush()
    document = Document(name="PRD", fmt="markdown", content_hash="h", raw="# PRD", project_id=project.id)
    db.add(document)
    db.flush()
    requirement = Requirement(
        project_id=project.id,
        document_id=document.id,
        module_name="员工管理",
        title="新增员工并保存",
        description="HR 录入员工信息并保存到列表",
        priority="P1",
    )
    db.add(requirement)
    db.commit()
    req_id = requirement.id
    db.close()
    return req_id


def _finish():
    app.dependency_overrides.clear()


def test_generate_draft_llm_path(monkeypatch):
    client, factory = _setup()
    req_id = _seed(factory)
    monkeypatch.setattr(ai, "call_structured", lambda *a, **k: (VALID_DRAFT, False))
    response = client.post("/api/e2e/ai/generate-draft", json={"requirement_id": req_id})
    assert response.status_code == 200
    data = response.json()
    assert data["degraded"] is False
    assert data["source"] == "ai"
    assert data["requires_write"] is True
    assert data["code"].startswith("AI-")
    assert validate_scenario_steps(data["steps"]) == []
    assert validate_scenario_steps(data["cleanup_steps"]) == []
    assert data["uncertainties"]

    db = factory()
    assert db.query(E2EScenario).count() == 0  # 只返回草稿，不落库
    db.close()
    _finish()


def test_generate_draft_degrades_to_template(monkeypatch):
    client, factory = _setup()
    req_id = _seed(factory)

    def boom(*a, **k):
        raise RuntimeError("no key")

    monkeypatch.setattr(ai, "call_structured", boom)
    response = client.post("/api/e2e/ai/generate-draft", json={"requirement_id": req_id})
    assert response.status_code == 200
    data = response.json()
    assert data["degraded"] is True
    assert validate_scenario_steps(data["steps"]) == []
    assert any(step["action"].startswith("assert_") for step in data["steps"])
    assert "占位" in "；".join(data["uncertainties"])
    _finish()


def test_generate_draft_invalid_llm_output_falls_back(monkeypatch):
    client, factory = _setup()
    req_id = _seed(factory)
    bad = ai.E2EScenarioDraft(
        name="坏草稿",
        steps=[ai.E2EDraftStep(action="eval", target={"type": "role", "role": "button", "name": "x"})],
        uncertainties=[],
    )
    monkeypatch.setattr(ai, "call_structured", lambda *a, **k: (bad, False))
    response = client.post("/api/e2e/ai/generate-draft", json={"requirement_id": req_id})
    data = response.json()
    assert response.status_code == 200
    assert data["degraded"] is True
    assert validate_scenario_steps(data["steps"]) == []
    _finish()


def test_generate_draft_missing_requirement_404():
    client, _ = _setup()
    assert client.post("/api/e2e/ai/generate-draft", json={"requirement_id": 9999}).status_code == 404
    _finish()


def test_llm_draft_without_assertion_gets_placeholder(monkeypatch):
    client, factory = _setup()
    req_id = _seed(factory)
    no_assert = ai.E2EScenarioDraft(
        name="无断言草稿",
        steps=[ai.E2EDraftStep(action="navigate", url="/login")],
        uncertainties=[],
    )
    monkeypatch.setattr(ai, "call_structured", lambda *a, **k: (no_assert, False))
    data = client.post("/api/e2e/ai/generate-draft", json={"requirement_id": req_id}).json()
    assert any(step["action"].startswith("assert_") for step in data["steps"])
    _finish()


def test_generate_draft_with_rules_ok(monkeypatch):
    """DEF-2 回归（39 号自测报告）：需求带 BusinessRule 时草稿生成不得 500
    （rules_text 取 rule.name，BusinessRule 无 title 字段）。"""
    client, factory = _setup()
    db = factory()
    project = Project(name="HR")
    db.add(project)
    db.flush()
    document = Document(name="PRD", fmt="markdown", content_hash="h2", raw="# PRD", project_id=project.id)
    db.add(document)
    db.flush()
    requirement = Requirement(
        project_id=project.id,
        document_id=document.id,
        module_name="员工管理",
        title="新增员工并保存",
        description="HR 录入员工信息并保存到列表",
        priority="P1",
    )
    db.add(requirement)
    db.flush()
    rule = BusinessRule(
        requirement_id=requirement.id, project_id=project.id,
        name="员工编号唯一", description="员工编号必须唯一",
    )
    db.add(rule)
    db.commit()
    req_id = requirement.id
    db.close()

    captured = {}

    def fake_call(system, user, schema, **kwargs):
        captured["user"] = user
        return (VALID_DRAFT, False)

    monkeypatch.setattr(ai, "call_structured", fake_call)
    response = client.post("/api/e2e/ai/generate-draft", json={"requirement_id": req_id})
    assert response.status_code == 200
    data = response.json()
    assert data["degraded"] is False
    assert "员工编号唯一" in captured["user"]  # 规则名进入提示词，证明 rules_text 正常构造
    _finish()


def _chain_llm():
    return ai.E2EChainDraft(
        setup=ai.E2EScenarioDraft(
            name="登录前置",
            steps=[
                ai.E2EDraftStep(action="navigate", url="/login"),
                ai.E2EDraftStep(action="fill", target={"type": "label", "name": "用户名"}, value="${auth_username}"),
                ai.E2EDraftStep(action="click", target={"type": "role", "role": "button", "name": "登录"}),
                ai.E2EDraftStep(action="assert_text", target={"type": "text", "name": "登录成功"}, expected="登录成功"),
            ],
            uncertainties=["地址需校对"],
        ),
        main=VALID_DRAFT,
        teardown=ai.E2EScenarioDraft(name="清理", steps=[ai.E2EDraftStep(action="navigate", url="/list")]),
        uncertainties=["整体需人工校对"],
    )


def test_generate_chain_draft_llm_path(monkeypatch):
    client, factory = _setup()
    req_id = _seed(factory)
    monkeypatch.setattr(ai, "call_structured", lambda *a, **k: (_chain_llm(), False))
    response = client.post("/api/e2e/ai/generate-chain-draft", json={"requirement_id": req_id})
    assert response.status_code == 200
    data = response.json()
    assert data["degraded"] is False
    assert data["setup"]["steps"] and validate_scenario_steps(data["setup"]["steps"]) == []
    assert data["main"]["steps"] and validate_scenario_steps(data["main"]["steps"]) == []
    assert data["teardown"]["steps"] and validate_scenario_steps(data["teardown"]["steps"]) == []
    assert data["codes"]["setup"].startswith("AI-")
    db = factory()
    assert db.query(E2EScenario).count() == 0  # 只返回草稿，不落库
    db.close()
    _finish()


def test_generate_chain_draft_degraded_fallback(monkeypatch):
    client, factory = _setup()
    req_id = _seed(factory)  # 标题「新增员工并保存」→ 主链含写 → 清理兜底
    monkeypatch.setattr(ai, "call_structured", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no key")))
    data = client.post("/api/e2e/ai/generate-chain-draft", json={"requirement_id": req_id}).json()
    assert data["degraded"] is True
    assert validate_scenario_steps(data["main"]["steps"]) == []
    assert data["main"]["requires_write"] is True
    assert data["teardown"] is not None
    assert data["setup"] is None  # 无登录/前置关键词、未给环境 → 不生成登录前置
    _finish()


def test_generate_chain_draft_login_env_setup(monkeypatch):
    client, factory = _setup()
    req_id = _seed(factory)
    db = factory()
    env = E2EEnvironment(name="f", code="f", base_url="http://127.0.0.1:9", auth_config={"mode": "form"})
    db.add(env)
    db.commit()
    env_id = env.id
    requirement = db.get(Requirement, req_id)
    requirement.title = "登录后新增员工"
    db.commit()
    db.close()
    monkeypatch.setattr(ai, "call_structured", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no key")))
    data = client.post("/api/e2e/ai/generate-chain-draft", json={"requirement_id": req_id, "environment_id": env_id}).json()
    assert data["login_supported"] is True
    assert data["setup"] is not None
    assert any("${auth_username}" in json.dumps(step) for step in data["setup"]["steps"])
    _finish()


def test_generate_chain_draft_missing_404():
    client, _ = _setup()
    assert client.post("/api/e2e/ai/generate-chain-draft", json={"requirement_id": 9999}).status_code == 404
    _finish()
