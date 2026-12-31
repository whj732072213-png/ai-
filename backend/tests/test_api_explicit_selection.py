"""Exact API selection must never fall back to project-wide execution."""
from datetime import datetime
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.api.routes import router
from app.core.db import Base, configure_sqlite_engine, get_db
from app.models import Environment, Execution, Project, TestCase, TestPoint
from app.runner import service

@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'selection.db'}")
    configure_sqlite_engine(engine); Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(service.settings, 'allure_results_dir', str(tmp_path / 'allure'))
    monkeypatch.setattr('app.core.db.SessionLocal', factory)
    def finish(db, execution, **kwargs):
        execution.status = 'completed'; execution.passed = execution.total
        execution.finished_at = datetime.utcnow(); db.commit(); return 0
    monkeypatch.setattr(service, '_run_subprocess_and_finalize', finish)
    with factory() as db:
        a, b = Project(name='精确A'), Project(name='精确B')
        db.add_all([a, b]); db.flush()
        env = Environment(name='精确A环境', project_id=a.id, base_url='http://127.0.0.1:9999', static_token='synthetic-secret')
        point = TestPoint(title='精确合成点'); db.add_all([env, point]); db.flush()
        rows = []
        for name, project, kind, status, stale, deleted, conflict in [
            ('one',a.id,'api','approved',False,False,False), ('two',a.id,'api','approved',False,False,False),
            ('three',a.id,'api','approved',False,False,False), ('other',b.id,'api','approved',False,False,False),
            ('functional',a.id,'functional','approved',False,False,False), ('draft',a.id,'api','draft',False,False,False),
            ('stale',a.id,'api','approved',True,False,False), ('deleted',a.id,'api','approved',False,True,False),
            ('conflict',a.id,'api','approved',False,False,True)]:
            row = TestCase(test_point_id=point.id,name=name,project_id=project,case_type=kind,status=status,
                level='P1',stale=stale,version=1,deleted_at=datetime.utcnow() if deleted else None,
                meta={'conflicts':[{'acked':False}]} if conflict else {}, request={'method':'GET','path':'/synthetic'},
                assertions=[{'type':'status_code','expect':200}])
            db.add(row); rows.append(row)
        db.commit(); ids = {row.name:row.id for row in rows} | {'env':env.id}
    def override():
        with factory() as db: yield db
    app=FastAPI(); app.include_router(router); app.dependency_overrides[get_db]=override
    with TestClient(app,raise_server_exceptions=False) as client: yield client,factory,ids
    engine.dispose()

def test_exact_preview_and_start_share_deduplicated_scope(sandbox):
    client,factory,ids=sandbox
    data={'environment_id':ids['env'],'case_ids':[ids['two'],ids['one'],ids['two']]}
    preview=client.post('/api/executions/preview',json=data)
    assert preview.status_code==200,preview.text
    body=preview.json(); assert body['total']==2 and body['selection_mode']=='explicit'
    assert sorted(body['case_ids'])==sorted([ids['one'],ids['two']])
    assert {c['id']:c['version'] for c in body['cases']}=={ids['one']:1,ids['two']:1}
    assert 'synthetic-secret' not in preview.text
    with factory() as db: assert db.query(Execution).count()==0
    started=client.post('/api/executions',json={**data,'wait':True,'expected_selection_digest':body['selection_digest']})
    assert started.status_code==200,started.text
    with factory() as db:
        run=db.get(Execution,started.json()['execution_id'])
        assert sorted(run.case_ids)==sorted(body['case_ids']) and run.total==2

@pytest.mark.parametrize('endpoint',['/api/executions/preview','/api/executions'])
@pytest.mark.parametrize('bad',['other','functional','draft','stale','deleted','conflict','missing'])
def test_invalid_member_blocks_entire_exact_selection(sandbox,endpoint,bad):
    client,factory,ids=sandbox; bad_id=ids.get(bad,999999)
    r=client.post(endpoint,json={'environment_id':ids['env'],'case_ids':[ids['one'],bad_id]})
    assert r.status_code==400,r.text
    assert str(bad_id) in r.text and isinstance(r.json()['detail']['errors'],list)
    with factory() as db: assert db.query(Execution).count()==0

@pytest.mark.parametrize('value',[[],[0],[-1],[True],['1'],[1.5],list(range(1,202))])
@pytest.mark.parametrize('endpoint',['/api/executions/preview','/api/executions'])
def test_malformed_selection_rejected_without_run(sandbox,endpoint,value):
    client,factory,ids=sandbox
    r=client.post(endpoint,json={'environment_id':ids['env'],'case_ids':value})
    assert r.status_code==422,r.text
    with factory() as db: assert db.query(Execution).count()==0

def test_legacy_filtered_mode_and_cannot_mix_levels(sandbox):
    client,_,ids=sandbox
    r=client.post('/api/executions/preview',json={'environment_id':ids['env']})
    assert r.status_code==200,r.text
    assert r.json()['total']==3 and r.json()['selection_mode']=='filtered'
    r=client.post('/api/executions/preview',json={'environment_id':ids['env'],'case_ids':[ids['one']],'levels':['P2']})
    assert r.status_code==400,r.text

@pytest.mark.parametrize('field,value',[('version',2),('status','draft'),('request',{'method':'GET','path':'/changed'})])
def test_edit_after_confirmation_never_expands_or_starts(sandbox,field,value):
    client,factory,ids=sandbox; data={'environment_id':ids['env'],'case_ids':[ids['one']]}
    digest=client.post('/api/executions/preview',json=data).json()['selection_digest']
    with factory() as db: setattr(db.get(TestCase,ids['one']),field,value); db.commit()
    r=client.post('/api/executions',json={**data,'expected_selection_digest':digest})
    assert r.status_code==(400 if field=='status' else 409),r.text
    with factory() as db: assert db.query(Execution).count()==0

def test_environment_secret_change_invalidates_confirmation_without_leak(sandbox):
    client,factory,ids=sandbox; data={'environment_id':ids['env'],'case_ids':[ids['one']]}
    digest=client.post('/api/executions/preview',json=data).json()['selection_digest']
    with factory() as db: db.get(Environment,ids['env']).static_token='synthetic-new-secret'; db.commit()
    r=client.post('/api/executions',json={**data,'expected_selection_digest':digest})
    assert r.status_code==409,r.text
    assert 'synthetic-new-secret' not in r.text

def test_two_hundred_distinct_ids_are_preserved_and_digest_is_normalized(sandbox):
    client,factory,ids=sandbox
    with factory() as db:
        template=db.get(TestCase,ids['one'])
        selected=[ids['one'],ids['two'],ids['three']]
        for index in range(197):
            row=TestCase(test_point_id=template.test_point_id,name=f'bound-{index}',project_id=template.project_id,
                case_type='api',status='approved',level='P1',request={'method':'GET','path':'/bound'},
                assertions=[{'type':'status_code','expect':200}])
            db.add(row);db.flush();selected.append(row.id)
        db.commit()
    data={'environment_id':ids['env'],'case_ids':selected}
    forward=client.post('/api/executions/preview',json=data)
    reverse=client.post('/api/executions/preview',json={**data,'case_ids':list(reversed(selected))})
    assert forward.status_code==reverse.status_code==200
    assert forward.json()['total']==200 and set(forward.json()['case_ids'])==set(selected)
    assert forward.json()['selection_digest']==reverse.json()['selection_digest']
    filtered=client.post('/api/executions/preview',json={'environment_id':ids['env']})
    assert filtered.json()['selection_digest']!=forward.json()['selection_digest']


def test_picker_unassigned_filter_does_not_mean_project_minus_one(sandbox):
    client,factory,ids=sandbox
    with factory() as db:
        point_id=db.get(TestCase,ids['one']).test_point_id
        row=TestCase(test_point_id=point_id,name='未归属接口',case_type='api',status='approved',project_id=None)
        db.add(row);db.commit();unassigned=row.id
    r=client.get('/api/testcases',params={'project_id':-1,'case_type':'api','status':'approved'})
    assert r.status_code==200,r.text
    assert [row['id'] for row in r.json()['items']]==[unassigned]


def test_background_start_preserves_exact_ids(sandbox):
    import time
    client,factory,ids=sandbox
    data={'environment_id':ids['env'],'case_ids':[ids['two']]}
    preview=client.post('/api/executions/preview',json=data).json()
    r=client.post('/api/executions',json={**data,'wait':False,'expected_selection_digest':preview['selection_digest']})
    assert r.status_code==200,r.text
    for _ in range(100):
        with factory() as db:
            row=db.get(Execution,r.json()['execution_id'])
            assert row.case_ids==[ids['two']]
            if row.status=='completed':break
        time.sleep(.01)
    else: pytest.fail('synthetic background worker did not finish')
