"""固定目标集合的当前版本复测与规则结果比较。"""
from copy import deepcopy
from hashlib import sha256
import json

from fastapi import HTTPException
from app.core.project_assets import validate_project_ref
from app.evaluation.api_fields import api_changes
from app.runner.assertions import json_equal
from app.evaluation.golden import frozen_reference_error
from app.evaluation.context import execution_context, freeze_context, snapshot_ref
from app.models import EvaluationRun, EvaluationSampleResult, Requirement, TestCase, TestPoint


def _content_changed(original, fresh):
    # 旧用例快照没有依据类型。缺少这一字段本身不代表用户改写了用例。
    if "case_id" in original and "reasoning_type" not in original:
        fresh = {key: value for key, value in fresh.items() if key != "reasoning_type"}
    return not json_equal(original, fresh)


def prepare_recheck(db, baseline, *, dry_run=True, expected_fingerprint=None):
    from app.evaluation import service
    if not baseline.project_id:
        raise HTTPException(409,'历史记录未归属项目，请为当前资产选择项目后新建评测')
    validate_project_ref(db,baseline.project_id)
    if baseline.status=='running':raise HTTPException(409,'原评测仍在运行，请等待结束后复测')
    if baseline.dataset_id and execution_context(baseline) is None:
        raise HTTPException(409, '历史报告未保存参考答案快照，无法保证沿用原基准；请重新创建一次参考基准评测')
    if error := frozen_reference_error(baseline):
        raise HTTPException(409, error)
    original=baseline.target_snapshot or []
    if not original:raise HTTPException(409,'原评测没有可复测的目标快照')
    if len(original)>500:raise HTTPException(409,'原任务超出单次复测上限，请按明确范围重新创建')
    fresh=[];invalid=[];seen=set()
    for snapshot in original:
        chain=snapshot.get('chain') or baseline.target_type
        ref=snapshot_ref(snapshot,baseline.target_type)
        if ref in seen:raise HTTPException(409,'原任务存在重复目标身份，不能可靠比较，请重新创建评测')
        seen.add(ref)
        if chain=='requirement':model,key=Requirement,'requirement_id'
        elif chain=='testpoint':model,key=TestPoint,'test_point_id'
        elif chain in ('functional_testcase','api_testcase'):model,key=TestCase,'case_id'
        else:raise HTTPException(409,'原任务类型不支持复测，请选择具体评测对象')
        row=db.get(model,snapshot.get(key)) if snapshot.get(key) else None
        invalid_type=model is TestCase and row and row.case_type != ('api' if chain=='api_testcase' else 'functional')
        if not row or row.deleted_at or row.stale or row.project_id!=baseline.project_id or invalid_type:
            invalid.append(ref);continue
        if model is Requirement:item=service._requirement_snapshot(db,row)
        elif model is TestPoint:item=service._testpoint_snapshot(db,row)
        else:
            meta=service._point_meta_by_id(db,{row.test_point_id} if row.test_point_id else set()).get(row.test_point_id,{})
            item=service._case_snapshot(row,meta.get('api_spec_id'),meta)
        if baseline.target_type == "mixed":
            item["chain"] = chain
            for field in ("sample_kind", "blind"):
                if field in snapshot:
                    item[field] = snapshot[field]
        fresh.append(item)
    if invalid:raise HTTPException(409,'部分原目标已删除、失效、改变项目或类型，已阻止整批复测。请处理后重试或明确新建范围：'+ '、'.join(invalid[:10]))
    config=deepcopy(baseline.config_snapshot or {})
    old_context=config.pop('source_context',None)
    config.update(judge={'enabled':False},baseline_run_id=baseline.id,sample_limit=len(fresh))
    new=EvaluationRun(project_id=baseline.project_id,name=f'当前版本复测 · 原报告 {baseline.id}',target_type=baseline.target_type,source_type='recheck',source_ref=f'run:{baseline.id}',dataset_id=baseline.dataset_id,dataset_version=baseline.dataset_version,status='pending',config_snapshot=config,target_snapshot=fresh,total_samples=len(fresh),scope_total=len(fresh),scope_truncated=False,calibration_eligible=False)
    freeze_context(db,new)
    if old_context and baseline.dataset_id:
        # 复测沿用同一参考答案，避免基准同时变化带来虚假改善。
        context=deepcopy(new.config_snapshot['source_context'])
        context['references']=deepcopy(old_context.get('references') or {})
        context.pop('hash',None)
        context['hash']=sha256(json.dumps(context,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
        new.config_snapshot={**new.config_snapshot,'source_context':context}
    fingerprint=sha256(json.dumps({'targets':fresh,'config':new.config_snapshot},ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
    if expected_fingerprint and fingerprint!=expected_fingerprint:
        raise HTTPException(409,'产出或检查依据在预览后发生变化，请重新预览复测范围')
    if dry_run:
        note = "按原指标检查当前内容，不调用大模型，不覆盖历史报告。"
        if baseline.dataset_id:
            note = "沿用原报告中的参考答案。" + note
        if (baseline.config_snapshot or {}).get("evaluator_version") != new.config_snapshot.get("evaluator_version"):
            note = "检查规则版本已变化，新旧报告不能直接比较。" + note
        elif baseline.status != "completed":
            note = "原任务未完整执行，新旧报告不能直接比较。" + note
        return {
            "baseline_run_id": baseline.id, "target_count": len(fresh),
            "changed_count": sum(_content_changed(a, b) for a, b in zip(original, fresh)),
            "fingerprint": fingerprint, "judge_enabled": False, "note": note,
        }
    db.add(new);db.commit();db.refresh(new)
    return new


def previous_fields(db, run, sample):
    """仅在复测详情中展示同一项目、同一对象的变化，接口只返回有差异的字段。"""
    baseline_id = (run.config_snapshot or {}).get("baseline_run_id")
    if run.source_type != "recheck" or not baseline_id or not sample.target_ref:
        return None
    baseline = db.get(EvaluationRun, baseline_id)
    if not baseline or baseline.project_id != run.project_id or baseline.target_type != run.target_type:
        return None
    matches = db.query(EvaluationSampleResult.target_snapshot).filter_by(
        run_id=baseline_id, target_ref=sample.target_ref
    ).limit(2).all()
    if len(matches) != 1:
        return None
    return _changed_fields(run.target_type, matches[0][0] or {}, sample.target_snapshot or {})


def _changed_fields(target_type, before, after):
    fields = {key: before.get(key) for key in (
        "name", "title", "preconditions", "steps", "expected_result", "description", "expected_behavior"
    ) if before.get(key) != after.get(key)}
    if target_type == "api_testcase":
        changes = api_changes(before, after)
        if changes:
            fields["api_changes"] = changes
    return fields


def comparison(db, run, rows):
    from app.evaluation.service import actionable_issue_codes, blind_pending
    baseline_id=(run.config_snapshot or {}).get('baseline_run_id')
    if not baseline_id:return None
    baseline=db.get(EvaluationRun,baseline_id)
    result={'baseline_run_id':baseline_id,'comparable':False,'note':'','items':[],'improved':0,'regressed':0,'unchanged':0,'mixed':0}
    if not baseline or baseline.project_id!=run.project_id or baseline.target_type!=run.target_type:
        result['note']='原报告不可用或项目/对象类型不同，不能比较';return result
    if error := frozen_reference_error(baseline) or frozen_reference_error(run):
        result["note"] = error
        return result
    old=db.query(EvaluationSampleResult).filter_by(run_id=baseline.id).all()
    if any(blind_pending(row) for row in old + rows):
        result["note"] = "原报告或复测仍有未复核的原文抽检。两份报告都保存复核后，才显示逐条变化。"
        return result
    old_map={r.target_ref:r for r in old};new_map={r.target_ref:r for r in rows}
    if run.status!='completed' or baseline.status!='completed' or len(old)!=baseline.total_samples or len(rows)!=run.total_samples:
        result['note']='需要两次评测均完整完成后才能比较；失败或未完成不代表改善';return result
    if not old_map or old_map.keys()!=new_map.keys() or len(old_map)!=len(old) or len(new_map)!=len(rows):
        result['note']='两次样本集合不一致，不能比较';return result
    before_config=baseline.config_snapshot or {};after_config=run.config_snapshot or {}
    if before_config.get('metrics')!=after_config.get('metrics') or before_config.get('evaluator_version')!=after_config.get('evaluator_version'):
        result['note']='检查指标或评测依据版本不同，不能直接比较';return result
    result['comparable']=True
    result['context_changed']=(before_config.get('source_context') or {}).get('hash')!=(after_config.get('source_context') or {}).get('hash')
    result["note"] = "逐条列出内容修改和规则结果变化。点击样本标题核对修改前后的值。业务效果仍需验证。"
    for ref,current in new_map.items():
        previous=old_map[ref]
        previous_issues=set(actionable_issue_codes(previous));current_issues=set(actionable_issue_codes(current))
        resolved=previous_issues-current_issues;added=current_issues-previous_issues
        skipped=lambda row:{k for k,v in (row.rule_results or {}).items() if isinstance(v,dict) and v.get('status') in ('skipped','not_applicable','error')}
        applicable=previous.overall_status!='skipped' and current.overall_status!='skipped' and skipped(previous)==skipped(current)
        kind='not_comparable' if not applicable else 'mixed' if resolved and added else 'improved' if resolved else 'regressed' if added else 'unchanged'
        result[kind]=result.get(kind,0)+1
        result["items"].append({
            "target_ref": ref, "sample_id": current.id,
            "title": (current.target_snapshot or {}).get("name") or (current.target_snapshot or {}).get("title") or ref,
            "before": previous.overall_status, "after": current.overall_status, "change": kind,
            "content_changed": bool(_changed_fields(run.target_type, previous.target_snapshot or {}, current.target_snapshot or {})),
            "resolved_issues": sorted(resolved) if applicable else [],
            "new_issues": sorted(added) if applicable else [],
        })
    return result
