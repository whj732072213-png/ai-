"""HTTP confirmation contract: preview is read-only and never widens environment scope."""
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes import router
from app.core.db import Base, get_db
from app.models import Environment, Execution, Project, TestCase, TestPoint


@pytest.fixture
def sandbox(monkeypatch):
    from app.runner import service
    monkeypatch.setattr(service, '_run_subprocess_and_finalize', lambda *args, **kwargs: 0)
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        a, b = Project(name='预演项目A'), Project(name='预演项目B')
        db.add_all([a, b]); db.flush()
        env = Environment(name='预演A环境', project_id=a.id, base_url='http://127.0.0.1:9999', static_token='synthetic-preview-secret')
        point = TestPoint(title='预演合成点')
        db.add_all([env, point]); db.flush()
        cases = []
        for project_id, level, status, stale in [(a.id,'P1','approved',False), (a.id,'P2','approved',False),
                (a.id,'P1','approved',True), (b.id,'P1','approved',False), (None,'P1','approved',False),
                (a.id,'P1','draft',False)]:
            case = TestCase(test_point_id=point.id, name='预演合成用例', project_id=project_id,
                            level=level,status=status,stale=stale,case_type='api',request={'method':'GET','path':'/synthetic'},
                            assertions=[{'type':'status_code','expect':200}])
            db.add(case);cases.append(case)
        db.commit()
        ids = {'project':a.id, 'other_project':b.id,'env':env.id,'case':cases[0].id}
    def override():
        with factory() as db:
            yield db
    app = FastAPI(); app.include_router(router); app.dependency_overrides[get_db] = override
    with TestClient(app,raise_server_exceptions=False) as client:
        yield client,factory,ids
    engine.dispose()


def test_preview_is_read_only_scoped_and_redacted(sandbox):
    client,factory,ids=sandbox
    r=client.post('/api/executions/preview',json={'environment_id':ids['env'],'levels':['P1']})
    assert r.status_code == 200, r.text
    body=r.json()
    assert body['project_id']==ids['project']
    assert body['total']==1 and body['skipped_stale']==1 and body['skipped_conflict']==0
    assert body['project_name']=='预演项目A' and body['environment_name']=='预演A环境'
    assert body['base_url']=='http://127.0.0.1:9999'
    assert isinstance(body['selection_digest'],str) and body['selection_digest']
    assert 'synthetic-preview-secret' not in r.text and 'static_token' not in r.text
    with factory() as db:
        assert db.query(Execution).count()==0


def test_preview_no_environment_means_only_unassigned(sandbox):
    client,_,_=sandbox
    r=client.post('/api/executions/preview',json={})
    assert r.status_code==200,r.text
    assert r.json()['total']==1 and r.json()['project_id'] is None


@pytest.mark.parametrize('endpoint',['/api/executions','/api/executions/preview'])
def test_nonapproved_status_rejected_without_execution(sandbox,endpoint):
    client,factory,ids=sandbox
    r=client.post(endpoint,json={'environment_id':ids['env'],'statuses':['draft']})
    assert r.status_code==400,r.text
    with factory() as db:
        assert db.query(Execution).count()==0


def test_changed_preview_requires_reconfirmation(sandbox):
    client,factory,ids=sandbox
    preview=client.post('/api/executions/preview',json={'environment_id':ids['env']})
    assert preview.status_code==200,preview.text
    with factory() as db:
        db.get(TestCase,ids['case']).version=2
        db.commit()
    r=client.post('/api/executions',json={'environment_id':ids['env'],
        'expected_selection_digest':preview.json()['selection_digest']})
    assert r.status_code==409,r.text
    with factory() as db:
        assert db.query(Execution).count()==0


@pytest.mark.parametrize('invalid',['deleted','archived','missing'])
def test_preview_rejects_unusable_environment(sandbox,invalid):
    client,factory,ids=sandbox
    with factory() as db:
        if invalid=='deleted': db.get(Environment,ids['env']).deleted_at=datetime.utcnow()
        elif invalid=='archived': db.get(Project,ids['project']).status='archived'
        db.commit()
    r=client.post('/api/executions/preview',json={'environment_id':999999 if invalid=='missing' else ids['env']})
    assert r.status_code==400,r.text
