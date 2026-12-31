"""评测依据快照：只存所需关联、契约与证据摘录，不复制整份原文。"""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

from app.evaluation import metrics
from app.models import ApiSpec, BusinessRule, Document, EvaluationDatasetSample, Requirement, TestPoint

CONTEXT_VERSION = 1
EVALUATOR_VERSION = 4  # 评测规则版本与可读取的依据快照格式分开维护
SPEC_FIELDS = ('id', 'document_id', 'method', 'path', 'operation_id', 'params_schema',
               'request_body_schema', 'response_schema', 'responses', 'security')


def snapshot_ref(snapshot, target_type):
    chain = snapshot.get('chain') or target_type
    if chain == 'requirement': return f"requirement:{snapshot.get('requirement_id')}"
    if chain == 'testpoint': return f"testpoint:{snapshot.get('test_point_id')}"
    return f"case:{snapshot.get('case_id')}"


def _excerpt(raw, quotes):
    chunks=[]
    for value in quotes:
        quote = value.get('quote', '') if isinstance(value,dict) else str(value)
        pos=raw.find(quote) if quote else -1
        if pos>=0:
            chunk=raw[max(0,pos-120):pos+min(len(quote),700)+120]
            if chunk not in chunks: chunks.append(chunk)
        if len(chunks)>=5: break
    return '\n…\n'.join(chunks) if chunks else raw[:900]


def freeze_context(db, run):
    """创建时固化规则所需事实。证据逐字校验当场计算，原文仅保存带hash的摘录。"""
    snapshots=run.target_snapshot or []
    valid_req_ids=[r[0] for r in db.query(Requirement.id).filter(Requirement.project_id==run.project_id,Requirement.deleted_at.is_(None),Requirement.stale.is_(False)).order_by(Requirement.id).all()]
    points=db.query(TestPoint.id,TestPoint.requirement_id,TestPoint.source).filter(TestPoint.project_id==run.project_id,TestPoint.deleted_at.is_(None),TestPoint.stale.is_(False)).order_by(TestPoint.id).all()
    valid_doc_ids=[d[0] for d in db.query(Document.id).filter(Document.project_id==run.project_id,Document.deleted_at.is_(None)).order_by(Document.id).all()]
    req_ids={s.get('requirement_id') for s in snapshots if s.get('requirement_id')}
    point_ids={s.get('test_point_id') for s in snapshots if s.get('test_point_id')}
    req_ids.update(p.requirement_id for p in points if p.id in point_ids and p.requirement_id)
    reqs=db.query(Requirement).filter(Requirement.id.in_(req_ids),Requirement.id.in_(valid_req_ids)).order_by(Requirement.id).all() if req_ids else []
    doc_ids={s.get('document_id') or s.get('api_document_id') for s in snapshots}
    doc_ids.update(r.document_id for r in reqs if r.id in req_ids)
    spec_ids={s.get('api_spec_id') for s in snapshots if s.get('api_spec_id')}
    specs=db.query(ApiSpec).filter(ApiSpec.id.in_(spec_ids)).all() if spec_ids else []
    doc_ids.update(s.document_id for s in specs)
    rules=db.query(BusinessRule).filter(BusinessRule.requirement_id.in_(req_ids),BusinessRule.stale.is_(False)).all() if req_ids else []
    docs=db.query(Document).filter(Document.id.in_(doc_ids),Document.id.in_(valid_doc_ids)).order_by(Document.id).all()
    texts={d.id:d.raw or '' for d in docs}
    quotes=[q for s in snapshots for q in (s.get('evidence') or [])]
    context={
        'version':CONTEXT_VERSION,
        'valid_requirement_ids':valid_req_ids,
        'valid_point_ids':[p.id for p in points],
        'valid_document_ids':valid_doc_ids,
        'point_to_requirement':{str(p.id):p.requirement_id for p in points},
        'point_source_by_id':{str(p.id):p.source or '' for p in points},
        'requirements':[{k:getattr(r,k) for k in ('id','title','description','document_id','document_version_id')} for r in reqs if r.id in req_ids],
        'rules':[{k:getattr(r,k) for k in ('id','requirement_id','name','description')} for r in rules],
        'documents':[{'id':d.id,'name':d.name,'version':d.version,'content_hash':sha256((d.raw or '').encode()).hexdigest(),'excerpt':_excerpt(d.raw or '',quotes),'excerpt_only':True} for d in docs if d.id in doc_ids],
        'specs':[{k:getattr(s,k) for k in SPEC_FIELDS} for s in specs],
        'evidence_results':{str(s['requirement_id']):metrics.metric_requirement_evidence(s,texts) for s in snapshots if (s.get('chain') or run.target_type)=='requirement'},
        'references':{},
    }
    # 旧准备单可能在识别冲突前已经起草。固化受影响的规则，执行时不再读取可变原文。
    if run.target_type == "functional_testcase":
        from app.requirement.preparation import analyze
        from app.requirement.preparation_rules import is_pasted
        disputed = {}
        for req in reqs:
            if is_pasted(req) and req.description:
                disputed[req.id] = set()
                analyze(req.description, disputed_quotes=disputed[req.id])
        context["disputed_rule_ids"] = sorted(
            r.id for r in rules if r.description in disputed.get(r.requirement_id, ())
        )
    if run.dataset_id:
        refs=db.query(EvaluationDatasetSample).filter(EvaluationDatasetSample.dataset_id==run.dataset_id,EvaluationDatasetSample.is_verified.is_(True),EvaluationDatasetSample.deleted_at.is_(None)).all()
        by_id={r.id:r for r in refs}
        for key,ref_id in (run.config_snapshot or {}).get('reference_map',{}).items():
            sample = by_id.get(int(ref_id))
            if sample is None:
                continue
            # 早期快照没有 case_id。只有新建对照时能从已验证的金标样本键确证身份，
            # 不使用目标编号填补历史报告缺失的原用例编号。
            reference = dict(sample.reference_case_snapshot or {})
            if reference and sample.sample_key == f"case:{key}":
                reference.setdefault("case_id", int(key))
            context["references"][str(key)] = reference
    context=deepcopy(context)
    context['hash']=sha256(json.dumps(context,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
    config = dict(run.config_snapshot or {})
    if run.target_type in ("functional_testcase", "api_testcase"):
        counts = {kind: sum(s.get("reasoning_type") == kind for s in snapshots)
                  for kind in ("unknown", "inferred", "explicit")}
        if sum(counts.values()):
            config["basis_counts"] = counts
        else:
            config.pop("basis_counts", None)
    run.config_snapshot = {**config, "source_context": context, "evaluator_version": EVALUATOR_VERSION}


def execution_context(run):
    value=(run.config_snapshot or {}).get('source_context')
    return value if isinstance(value,dict) and value.get('version')==CONTEXT_VERSION else None


def spec_map(context):
    return {s['id']:SimpleNamespace(**s) for s in context['specs']}


def rule_map(context):
    result={}
    for r in context['rules']:result.setdefault(r['requirement_id'],set()).add(r['id'])
    return result


def sample_evidence(run, sample):
    context=execution_context(run)
    if not context:return {'frozen':False,'note':'历史记录未保存依据快照；不能用当前原文冒充当时证据。','documents':[],'requirements':[],'rules':[],'specs':[],'reference':None}
    s=sample.target_snapshot or {}
    rid=s.get('requirement_id') or context['point_to_requirement'].get(str(s.get('test_point_id')))
    requirements=[r for r in context['requirements'] if r['id']==rid]
    specs=[item for item in context['specs'] if item['id']==s.get('api_spec_id')]
    doc_ids={s.get('document_id'),s.get('api_document_id')} | {r['document_id'] for r in requirements} | {item['document_id'] for item in specs}
    return {'frozen':True,'note':'以下依据保存于创建评测时；原文只展示摘录，不代表完整需求。','documents':[d for d in context['documents'] if d['id'] in doc_ids],'requirements':requirements,'specs':specs,'rules':[r for r in context['rules'] if r['requirement_id']==rid], 'reference':context['references'].get(str(s.get('case_id')))}
