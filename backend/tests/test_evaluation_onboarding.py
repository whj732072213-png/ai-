"""方案77：首次上手与复核可信度的业务回归。"""
import pytest
from tests.test_evaluation_truth import env, _seed, _make_case, _run
from app.models import EvaluationRun, EvaluationSampleResult, EvaluationDataset, ReviewRecord, TestCase
from app.evaluation import service
from app.schemas import EvaluationJudgeResult, EvaluationJudgeFinding


def sample_run(client,factory):
    pid,rid,point = _seed(factory)
    cid = _make_case(factory,pid,rid,point)
    run,_ = _run(client,{'project_id':pid,'source_type':'manual_selection','case_ids':[cid]})
    sample=client.get(f'/api/evaluations/runs/{run}/samples').json()['items'][0]
    return pid,cid,run,sample


def test_clean_review_is_not_asset_approval(env):
    client,factory=env
    pid,cid,run,sample=sample_run(client,factory)
    response=client.patch(f'/api/evaluations/runs/{run}/samples/{sample["id"]}/review',json={'human_review_status':'confirmed_clean','note':'已核实原文'})
    assert response.status_code==200,response.text
    report=client.get(f'/api/evaluations/runs/{run}/report').json()
    assert report['review_counts']['confirmed_clean']==1
    assert report['review_summary']['reviewed']==1
    assert report['sample_counts']['passed']==1
    with factory() as db:
        assert db.get(TestCase,cid).version==1
        assert db.query(ReviewRecord).filter_by(target_type='evaluation_result',target_id=sample['id']).count()==1


@pytest.mark.parametrize('endpoint,key',[('overview','total_runs'),('runs','total'),('datasets','total')])
def test_unassigned_scope(env,endpoint,key):
    client,factory=env
    sample_run(client,factory)
    with factory() as db:
        db.add(EvaluationRun(name='未归属历史',target_type='requirement',project_id=None))
        db.add(EvaluationDataset(name='未归属参考',project_id=None)); db.commit()
    assert client.get('/api/evaluations/'+endpoint,params={'project_id':-1}).json()[key]==1


def test_prior_review_changed_version(env):
    client,factory=env
    pid,cid,first,sample=sample_run(client,factory)
    client.patch(f'/api/evaluations/runs/{first}/samples/{sample["id"]}/review',json={'human_review_status':'misreport'})
    with factory() as db:
        case=db.get(TestCase,cid); case.expected_result='账号被冻结，禁止继续操作'; case.version+=1; db.commit()
    second,_=_run(client,{'project_id':pid,'source_type':'manual_selection','case_ids':[cid]})
    current=client.get(f'/api/evaluations/runs/{second}/samples').json()['items'][0]
    assert current['prior_review']['run_id']==first
    assert current['prior_review_compatible'] is False
    assert current['human_review_status'] is None


def test_same_snapshot_prior_review_is_explicitly_compatible(env):
    client,factory=env
    pid,cid,first,sample=sample_run(client,factory)
    client.patch(f'/api/evaluations/runs/{first}/samples/{sample["id"]}/review',json={'human_review_status':'confirmed_clean'})
    second,_=_run(client,{'project_id':pid,'source_type':'manual_selection','case_ids':[cid]})
    current=client.get(f'/api/evaluations/runs/{second}/samples').json()['items'][0]
    assert current['prior_review_compatible'] is True
    assert current['human_review_status'] is None


def test_legacy_reviews_without_frozen_evidence_are_display_only(env):
    client, factory = env
    pid, cid, first, sample = sample_run(client, factory)
    client.patch(f'/api/evaluations/runs/{first}/samples/{sample["id"]}/review',
                 json={'human_review_status': 'confirmed_clean'})
    second, _ = _run(client, {'project_id': pid, 'source_type': 'manual_selection', 'case_ids': [cid]})
    with factory() as db:
        for run_id in (first, second):
            run = db.get(EvaluationRun, run_id)
            run.config_snapshot = {k: v for k, v in run.config_snapshot.items() if k != 'source_context'}
        db.commit()
    current = client.get(f'/api/evaluations/runs/{second}/samples').json()['items'][0]
    assert current['prior_review']['status'] == 'confirmed_clean'
    assert current['prior_review_compatible'] is False


def test_pending_queue_ai_findings_and_review(env):
    client,factory=env
    _,_,run,sample=sample_run(client,factory)
    with factory() as db:
        db.get(EvaluationSampleResult,sample['id']).judge_results={'status':'ok','findings':[{'issue':'可能遗漏','quote':'打开页面'}]}; db.commit()
    assert client.get(f'/api/evaluations/runs/{run}/samples',params={'review_filter':'pending','size':1}).json()['total']==1
    assert client.get(f'/api/evaluations/runs/{run}/report').json()['review_summary']['pending']==1
    client.patch(f'/api/evaluations/runs/{run}/samples/{sample["id"]}/review',json={'human_review_status':'confirmed_clean'})
    assert client.get(f'/api/evaluations/runs/{run}/samples',params={'review_filter':'pending'}).json()['total']==0
    assert client.get(f'/api/evaluations/runs/{run}/samples').json()['total']==1


def test_invalid_review_filter(env):
    client,factory=env
    _,_,run,_=sample_run(client,factory)
    assert client.get(f'/api/evaluations/runs/{run}/samples',params={'review_filter':'unknown'}).status_code==422


@pytest.mark.parametrize('asset',[False,True])
def test_rejected_evidence_not_clean(monkeypatch,asset):
    monkeypatch.setattr(service,'call_structured',lambda *a,**k:(EvaluationJudgeResult(findings=[EvaluationJudgeFinding(issue='错误依据',severity='high',quote='未出现的证据')]),{}))
    monkeypatch.setattr(service,'llm_signature',lambda:{'model':'demo','prompt_version':'v1'})
    result=service._judge_asset_sample({'title':'正常内容'},'requirement',calibrated=False) if asset else service._judge_sample({'name':'正常内容'},None)
    assert result['status']=='invalid_evidence'
    assert result['rejected_findings']==1
    assert service._judge_flag(result) is None


@pytest.mark.parametrize('groups,expected',[([('a',10),('b',10)],False),([('a',20)],True),([('',20)],False)])
def test_calibration_groups(env,groups,expected):
    client,factory=env
    pid,_,_=_seed(factory)
    with factory() as db:
        for model,count in groups:
            run=EvaluationRun(name='校准',project_id=pid,target_type='functional_testcase',source_type='sampling',status='completed')
            db.add(run); db.flush()
            for i in range(count):
                db.add(EvaluationSampleResult(run_id=run.id,target_ref=f'case:{model}-{i}',human_review_status='confirmed_clean',judge_results={'status':'ok','findings':[],'signature':{'model':model,'prompt_version':'v1'}}))
        db.commit()
        result=service.judge_calibration_status(db,project_id=pid)
    assert result['calibrated'] is expected
    if expected: assert result['groups'][0]['calibrated'] is True


def test_mixed_calibration_does_not_transfer_between_chains_or_models(env):
    _,factory=env
    pid,_,_=_seed(factory)
    with factory() as db:
        run=EvaluationRun(name='混合抽样',project_id=pid,target_type='mixed',source_type='sampling',status='completed')
        db.add(run);db.flush()
        signature={'model':'old-model','prompt_version':'v1'}
        for i in range(20):
            db.add(EvaluationSampleResult(run_id=run.id,target_ref=f'requirement:{i}',target_snapshot={'chain':'requirement'},human_review_status='confirmed_clean',judge_results={'status':'ok','findings':[],'signature':signature}))
        db.commit()
        assert service.judge_calibration_status(db,pid,signature=signature,target_type='requirement')['calibrated'] is True
        assert service.judge_calibration_status(db,pid,signature=signature,target_type='testpoint')['calibrated'] is False
        assert service.judge_calibration_status(db,pid,signature={**signature,'model':'new-model'},target_type='requirement')['calibrated'] is False
