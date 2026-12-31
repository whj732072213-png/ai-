"""方案77 C1：固定集合复测和冻结依据，全部使用合成数据。"""
from datetime import datetime
import pytest
from tests.test_evaluation_truth import env, _seed, _make_case, _run
from app.models import TestCase, EvaluationRun, EvaluationSampleResult, Document, Evidence


def setup_case(client, factory):
    pid,rid,tp=_seed(factory)
    cid=_make_case(factory,pid,rid,tp,expected='')
    run,_=_run(client,{'project_id':pid,'source_type':'manual_selection','case_ids':[cid]})
    return pid,cid,run


def test_recheck_fixed_targets_new_snapshot_and_comparison(env):
    client,factory=env
    pid,cid,old=setup_case(client,factory)
    with factory() as db:
        case=db.get(TestCase,cid);case.expected_result='审批状态变为待审核';case.version+=1;db.commit()
    preview=client.post(f'/api/evaluations/runs/{old}/recheck',json={'dry_run':True})
    assert preview.status_code==200,preview.text
    assert preview.json()['target_count']==1
    created=client.post(f'/api/evaluations/runs/{old}/recheck',json={'dry_run':False})
    assert created.status_code==200,created.text
    new=created.json()['id']
    assert new!=old
    client.post(f'/api/evaluations/runs/{new}/execute?wait=true')
    report=client.get(f'/api/evaluations/runs/{new}/report').json()
    assert report['comparison']['baseline_run_id']==old
    assert report['comparison']['comparable'] is True
    assert report['comparison']['improved']==1
    assert report['comparison']['items'][0]['resolved_issues']==['empty_expected']
    with factory() as db:
        assert db.get(EvaluationRun,old).target_snapshot[0]['expected_result']==''
        assert db.get(EvaluationRun,new).target_snapshot[0]['version']==2
        assert db.query(EvaluationSampleResult).filter_by(run_id=new).first().human_review_status is None


@pytest.mark.parametrize('change',['deleted','stale','project','type'])
def test_recheck_rejects_unavailable_member_without_partial_task(env,change):
    client,factory=env
    pid,cid,old=setup_case(client,factory)
    with factory() as db:
        case=db.get(TestCase,cid)
        if change=='deleted':case.deleted_at=datetime.utcnow()
        if change=='stale':case.stale=True
        if change=='project':case.project_id=None
        if change=='type':case.case_type='api'
        db.commit();before=db.query(EvaluationRun).count()
    response=client.post(f'/api/evaluations/runs/{old}/recheck',json={'dry_run':False})
    assert response.status_code==409,response.text
    with factory() as db:assert db.query(EvaluationRun).count()==before


def test_recheck_incomplete_or_changed_metrics_not_comparable(env):
    client,factory=env
    _,_,old=setup_case(client,factory)
    created=client.post(f'/api/evaluations/runs/{old}/recheck',json={'dry_run':False})
    assert created.status_code==200,created.text
    new=created.json()['id']
    assert client.get(f'/api/evaluations/runs/{new}/report').json()['comparison']['comparable'] is False
    client.post(f'/api/evaluations/runs/{new}/execute?wait=true')
    with factory() as db:
        run=db.get(EvaluationRun,new);run.config_snapshot={**run.config_snapshot,'metrics':{'association':True}};db.commit()
    assert client.get(f'/api/evaluations/runs/{new}/report').json()['comparison']['comparable'] is False


def test_requirement_evidence_frozen_before_execution(env):
    client,factory=env
    pid,rid,_=_seed(factory)
    with factory() as db:
        db.add(Document(id=1,project_id=pid,name='冻结依据',content_hash='synthetic',raw='审批通过后创建账号。',doc_type='prd'))
        db.add(Evidence(target_type='requirement',target_id=rid,quote='审批通过后创建账号。',document_id=1))
        db.commit()
    created=client.post('/api/evaluations/runs',json={'project_id':pid,'target_type':'requirement','source_type':'manual_selection','case_ids':[rid]}).json()
    with factory() as db:
        doc=db.get(Document,1);doc.raw='新版本禁止创建账号';doc.version=2;db.commit()
    assert client.post(f'/api/evaluations/runs/{created["id"]}/execute?wait=true').status_code==200
    row=client.get(f'/api/evaluations/runs/{created["id"]}/samples').json()['items'][0]
    assert row['rule_results']['evidence_traceable']['status']=='passed'
    detail=client.get(f'/api/evaluations/runs/{created["id"]}/samples/{row["id"]}').json()
    assert detail['evidence_context']['frozen'] is True
    assert '审批通过后创建账号' in detail['evidence_context']['documents'][0]['excerpt']
    assert '新版本禁止' not in str(detail['evidence_context'])


def test_recheck_preview_rejects_changes_before_confirmation(env):
    client,factory=env
    _,cid,old=setup_case(client,factory)
    preview=client.post(f'/api/evaluations/runs/{old}/recheck',json={'dry_run':True}).json()
    with factory() as db:
        db.get(TestCase,cid).expected_result='预览之后改变';db.commit();count=db.query(EvaluationRun).count()
    result=client.post(f'/api/evaluations/runs/{old}/recheck',json={'dry_run':False,'expected_fingerprint':preview['fingerprint']})
    assert result.status_code==409,result.text
    with factory() as db:assert db.query(EvaluationRun).count()==count


def test_mixed_duplicates_use_chain_local_positions(env):
    from app.evaluation import service
    client,factory=env
    pid,rid,tp=_seed(factory)
    with factory() as db:
        run=EvaluationRun(name='混合去重回归',project_id=pid,target_type='mixed',source_type='sampling',config_snapshot={'judge':{'enabled':False}},target_snapshot=[{'chain':'requirement','requirement_id':rid,'title':'重复需求','description':'描述'},{'chain':'testpoint','test_point_id':tp,'title':'唯一测试点','requirement_id':rid,'expected_behavior':'显示成功'},{'chain':'requirement','requirement_id':rid+1,'title':'重复需求','description':'描述'}])
        db.add(run);db.commit();service._execute_mixed_samples(db,run)
        rows=db.query(EvaluationSampleResult).filter_by(run_id=run.id).order_by(EvaluationSampleResult.id).all()
        assert rows[0].rule_results['duplicate_candidate'] is False
        assert rows[1].rule_results['duplicate_candidate'] is False
        assert rows[2].rule_results['duplicate_candidate'] is True


def test_api_contract_snapshot_survives_source_change(env):
    from tests.test_evaluation_dataset import _make_spec, _make_api
    from app.models import ApiSpec
    client,factory=env
    pid,rid,tp=_seed(factory)
    spec_id=_make_spec(factory)
    with factory() as db: spec=db.get(ApiSpec,spec_id)
    cid=_make_api(factory,pid,rid,tp,spec,path='/v1/leave')
    response=client.post('/api/evaluations/runs',json={'project_id':pid,'target_type':'api_testcase','source_type':'manual_selection','case_ids':[cid]})
    assert response.status_code==200,response.text
    run=response.json()['id']
    with factory() as db: db.get(ApiSpec,spec_id).path='/changed-after-creation';db.commit()
    assert client.post(f'/api/evaluations/runs/{run}/execute?wait=true').status_code==200
    sample=client.get(f'/api/evaluations/runs/{run}/samples').json()['items'][0]
    assert sample['rule_results']['contract_conformance']['status']=='passed'
    detail=client.get(f'/api/evaluations/runs/{run}/samples/{sample["id"]}').json()
    assert detail['evidence_context']['specs'][0]['path']=='/v1/leave'


def test_reference_snapshot_survives_edit_and_recheck_disables_judge(env):
    from tests.test_evaluation_truth import _make_dataset
    from app.models import EvaluationDatasetSample
    client,factory=env
    pid,rid,tp=_seed(factory)
    cid=_make_case(factory,pid,rid,tp,expected='审批状态变为待审核')
    dataset=_make_dataset(client,pid,[cid])
    response=client.post('/api/evaluations/runs',json={'project_id':pid,'source_type':'dataset','source_ref':f"dataset:{dataset['id']}",'dataset_id':dataset['id']})
    assert response.status_code==200,response.text
    run=response.json()['id']
    with factory() as db:
        reference=db.query(EvaluationDatasetSample).filter_by(dataset_id=dataset['id']).first()
        reference.reference_case_snapshot={**reference.reference_case_snapshot,'expected_result':'后来修改的基准'}
        db.commit()
    client.post(f'/api/evaluations/runs/{run}/execute?wait=true')
    sample=client.get(f'/api/evaluations/runs/{run}/samples').json()['items'][0]
    detail=client.get(f'/api/evaluations/runs/{run}/samples/{sample["id"]}').json()
    assert detail['evidence_context']['reference']['expected_result']=='审批状态变为待审核'
    with factory() as db:
        baseline=db.get(EvaluationRun,run)
        baseline.config_snapshot={**baseline.config_snapshot,'judge':{'enabled':True}}
        db.commit()
    response=client.post(f'/api/evaluations/runs/{run}/recheck',json={'dry_run':False})
    assert response.status_code==200,response.text
    with factory() as db:
        config=db.get(EvaluationRun,response.json()['id']).config_snapshot
        assert config['judge']=={'enabled':False}
        assert config['source_context']['references'][str(cid)]['expected_result']=='审批状态变为待审核'


def test_mixed_recheck_preserves_target_order_and_chain(env):
    from app.evaluation.context import freeze_context
    client,factory=env
    pid,rid,tp=_seed(factory)
    with factory() as db:
        from app.evaluation import service
        from app.models import Requirement, TestPoint
        snapshots=[{**service._requirement_snapshot(db,db.get(Requirement,rid)),'chain':'requirement'},{**service._testpoint_snapshot(db,db.get(TestPoint,tp)),'chain':'testpoint'}]
        baseline=EvaluationRun(name='混合复测',project_id=pid,target_type='mixed',source_type='sampling',config_snapshot={'judge':{'enabled':False}},target_snapshot=snapshots,total_samples=2)
        freeze_context(db,baseline);db.add(baseline);db.commit();old=baseline.id
    response=client.post(f'/api/evaluations/runs/{old}/recheck',json={'dry_run':False})
    assert response.status_code==200,response.text
    with factory() as db:
        snapshots=db.get(EvaluationRun,response.json()['id']).target_snapshot
        assert [(s['chain'],s.get('requirement_id') if s['chain']=='requirement' else s['test_point_id']) for s in snapshots]==[('requirement',rid),('testpoint',tp)]


def test_legacy_reference_recheck_requires_frozen_reference(env):
    """历史任务只有参考ID，不能拿后来编辑的答案冒充原基准。"""
    from tests.test_evaluation_truth import _make_dataset
    from app.models import EvaluationDatasetSample
    client, factory = env
    pid, rid, tp = _seed(factory)
    cid = _make_case(factory, pid, rid, tp, expected='原参考答案')
    dataset = _make_dataset(client, pid, [cid])
    run, _ = _run(client, {'project_id': pid, 'source_type': 'dataset',
                          'source_ref': f"dataset:{dataset['id']}", 'dataset_id': dataset['id']})
    with factory() as db:
        baseline = db.get(EvaluationRun, run)
        baseline.config_snapshot = {k: v for k, v in baseline.config_snapshot.items()
                                    if k not in ('source_context', 'evaluator_version')}
        reference = db.query(EvaluationDatasetSample).filter_by(dataset_id=dataset['id']).first()
        reference.reference_case_snapshot = {**reference.reference_case_snapshot, 'expected_result': '修改后的答案'}
        db.commit()
        before = db.query(EvaluationRun).count()
    for dry_run in (True, False):
        response = client.post(f'/api/evaluations/runs/{run}/recheck', json={'dry_run': dry_run})
        assert response.status_code == 409, response.text
        assert '参考答案快照' in response.json()['detail']
    with factory() as db:
        assert db.query(EvaluationRun).count() == before
    assert client.get(f'/api/evaluations/runs/{run}/report').status_code == 200
